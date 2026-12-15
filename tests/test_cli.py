import json
import os
import re
import socket
import subprocess
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path

import pytest

from memloft import __version__, cli
from memloft.cli import REASONS, main
from memloft.consolidate import Done
from memloft.projects import Reason, folder_name, full_folder_name
from memloft.proposals import Proposals, Task


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty home folder, with none of this machine's own memloft settings."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("MEMLOFT_REPO_URL", raising=False)
    monkeypatch.delenv("MEMLOFT_MACHINE_NAME", raising=False)
    monkeypatch.delenv("MEMLOFT_CHECKOUTS_FOLDERS", raising=False)
    monkeypatch.delenv("MEMLOFT_SETTINGS_NEVER_SYNC", raising=False)
    return tmp_path


def write_config(home: Path, text: str) -> Path:
    path = home / ".memloft" / "config.toml"
    path.parent.mkdir()
    path.write_text(text, encoding="utf-8")
    return path


def test_the_version_is_the_installed_packages() -> None:
    assert __version__ == version("memloft")


def test_version_prints_the_name_and_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out == f"memloft {__version__}\n"


def test_help_says_what_memloft_is(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: memloft")
    assert "Claude Code" in out


def test_no_arguments_prints_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert capsys.readouterr().out.startswith("usage: memloft")


def test_an_unknown_option_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--no-such-option"])
    assert stop.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_config_shows_each_value_and_where_it_came_from(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_config(home, '[checkouts]\nfolders = ["~/git", "~/work"]\n')
    monkeypatch.setenv("MEMLOFT_REPO_URL", "git@example.com:you/memories.git")
    monkeypatch.setenv("MEMLOFT_MACHINE_NAME", "laptop-7")
    monkeypatch.setenv("MEMLOFT_SYNC_CLAUDE_MD", "false")
    assert main(["config"]) == 0
    assert capsys.readouterr().out == (
        f"Settings file: {path}\n"
        "\n"
        "repo.url             git@example.com:you/memories.git  MEMLOFT_REPO_URL\n"
        "machine.name         laptop-7                          MEMLOFT_MACHINE_NAME\n"
        "sync.claude_md       false                             MEMLOFT_SYNC_CLAUDE_MD\n"
        "checkouts.folders    ~/git, ~/work                     file\n"
        "settings.never_sync  (none)                            default\n"
    )


def test_config_without_a_settings_file_says_where_it_looked(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config"]) == 0
    out = capsys.readouterr().out
    assert f"Settings file: none ({home / '.memloft' / 'config.toml'} doesn't exist)" in out
    assert re.search(r"^repo.url +\(none\) +default$", out, re.MULTILINE)


def test_config_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_config(home, '[checkouts]\nfolders = ["~/café"]\n')
    assert main(["config", "--json"]) == 0
    out = capsys.readouterr().out
    assert out.isascii()  # so it is UTF-8 whatever encoding the terminal or pipe uses
    assert json.loads(out) == {
        "file": str(path),
        "settings": [
            {"key": "repo.url", "value": None, "source": "default"},
            {"key": "machine.name", "value": socket.gethostname(), "source": "default"},
            {"key": "sync.claude_md", "value": True, "source": "default"},
            {"key": "checkouts.folders", "value": ["~/café"], "source": "file"},
            {"key": "settings.never_sync", "value": [], "source": "default"},
        ],
    }


def test_the_config_option_works_before_and_after_the_command(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = home / "other.toml"
    other.write_text("", encoding="utf-8")
    for argv in (["--config", str(other), "config", "--json"], ["config", "--json", "--config", str(other)]):
        assert main(argv) == 0
        assert json.loads(capsys.readouterr().out)["file"] == str(other)


def test_an_error_goes_to_stderr_and_exits_with_1(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_config(home, "[repo]\nurl = 1\n")
    assert main(["config", "--json"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"memloft: error: {path}: repo.url must be text, in quotes\n"


def test_a_warning_goes_to_stderr_and_memloft_carries_on(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_config(home, '[repo]\nulr = "x"\n')
    assert main(["config", "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["file"] == str(path)
    assert err == f"memloft: warning: {path}: repo.ulr isn't a setting memloft knows\n"


def claude_folder(home: Path, path: Path) -> str:
    """A folder for path, as Claude Code makes it, with a transcript."""
    folder = home / ".claude" / "projects" / folder_name(str(path))
    folder.mkdir(parents=True)
    (folder / "session.jsonl").write_text(json.dumps({"cwd": str(path)}) + "\n", encoding="utf-8")
    return folder.name


def test_status_lists_each_folder_with_its_project_or_the_reason(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    checkout = home / "app"
    for arguments in (["init", str(checkout)], ["-C", str(checkout), "remote", "add", "origin", "git@host.com:me/app"]):
        subprocess.run(["git", *arguments], check=True, capture_output=True)
    app, gone = claude_folder(home, checkout), claude_folder(home, home / "gone")
    assert main(["status"]) == 0
    assert capsys.readouterr().out == (
        "Projects on this machine:\n"
        f"  host.com/me/app  {app}\n"
        "\n"
        "Not synced:\n"
        f"  {gone}  its checkout was deleted or moved\n"
    )


def test_status_lists_checkouts_claude_code_has_not_opened(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git, missing = (home / "git").resolve(), home / "missing"
    for arguments in (
        ["init", str(git / "app")],
        ["-C", str(git / "app"), "remote", "add", "origin", "host.com:me/app"],
    ):
        subprocess.run(["git", *arguments], check=True, capture_output=True)
    monkeypatch.setenv("MEMLOFT_CHECKOUTS_FOLDERS", os.pathsep.join([str(git), str(missing)]))
    assert main(["status"]) == 0
    out, err = capsys.readouterr()
    assert out == f"Projects on this machine:\n  host.com/me/app  {full_folder_name(str(git / 'app'))}\n"
    assert err == f"memloft: warning: checkouts.folders has {missing}, which isn't a folder\n"
    assert not (home / ".claude").exists()


def test_status_without_claude_code(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status"]) == 0
    assert capsys.readouterr().out == "Projects on this machine: none\n"


def test_status_without_git_is_an_error(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    claude_folder(home, home)
    monkeypatch.setenv("PATH", str(home))  # a folder without git in it
    assert main(["status"]) == 1
    assert capsys.readouterr() == ("", "memloft: error: git isn't installed, or isn't on the PATH\n")


def test_every_reason_has_words() -> None:
    assert set(REASONS) == set(Reason)


URL = "https://example.com/you/memories.git"


@pytest.fixture
def memory_repo(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty memory repo on this disk, which git reaches at URL and memloft takes for a private one."""
    bare = home / "remote.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(bare)], check=True)
    (home / "gitconfig").write_text(f'[url "{bare.as_posix()}"]\n\tinsteadOf = {URL}\n')
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    monkeypatch.setattr(cli, "why_not_private", lambda url: None)
    return bare


def add_checkout(home: Path, name: str, notes: dict[str, str]) -> None:
    """A checkout of github.com/you/app, and the folder Claude Code keeps for it."""
    checkout = home / name
    subprocess.run(["git", "init", "--quiet", str(checkout)], check=True)
    subprocess.run(["git", "-C", str(checkout), "remote", "add", "origin", "git@github.com:you/app.git"], check=True)
    folder = home / ".claude" / "projects" / folder_name(str(checkout))
    (folder / "memory").mkdir(parents=True)
    (folder / "session.jsonl").write_text(json.dumps({"cwd": str(checkout)}), encoding="utf-8")
    for note, text in notes.items():
        (folder / "memory" / note).write_text(text, encoding="utf-8")


def test_init_sends_this_machines_notes_and_join_gets_them(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "how to build", "MEMORY.md": "index"})
    assert main(["init", URL]) == 0
    assert capsys.readouterr().out == f"Set up the memory repo {URL} with 1 notes from 1 projects.\n"

    second = home / "second"
    second.mkdir()
    monkeypatch.setenv("HOME", str(second))
    monkeypatch.setenv("USERPROFILE", str(second))
    config = second / "new.toml"
    assert main(["join", URL, "--config", str(config)]) == 0
    assert config.read_text() == f'[repo]\nurl = "{URL}"\n'
    memory = second / ".memloft/repo/claude-code/repos/github.com/you/app/memory"
    assert [(note.name, note.read_text()) for note in memory.iterdir()] == [("build.md", "how to build")]


@pytest.mark.parametrize("synced", [True, False])
def test_init_sends_claude_md_unless_a_setting_says_no(
    home: Path, memory_repo: Path, synced: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "how to build"})
    (home / ".claude" / "CLAUDE.md").write_bytes(b"my rules\r\n")
    (home / ".claude" / ".credentials.json").write_text("{}")
    if not synced:
        monkeypatch.setenv("MEMLOFT_SYNC_CLAUDE_MD", "false")
    assert main(["init", URL]) == 0
    said = " and your CLAUDE.md" if synced else ""
    assert capsys.readouterr().out == f"Set up the memory repo {URL} with 1 notes from 1 projects{said}.\n"
    sent = home / ".memloft" / "repo" / "claude-code" / "home"
    assert {file.name: file.read_bytes() for file in sent.glob("*")} == (
        {"CLAUDE.md": b"my rules\r\n"} if synced else {}
    )


def test_init_sends_notes_of_a_checkout_only_the_search_finds(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "how to build"})
    for transcript in (home / ".claude" / "projects").glob("*/*.jsonl"):
        transcript.unlink()  # as Claude Code does after 30 days
    monkeypatch.setenv("MEMLOFT_CHECKOUTS_FOLDERS", str(home))
    assert main(["init", URL]) == 0
    assert "with 1 notes from 1 projects" in capsys.readouterr().out


def test_init_exits_with_3_when_two_checkouts_notes_differ(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    add_checkout(home, "app2", {"build.md": "two"})
    assert main(["init", URL]) == 3
    assert "conflict: claude-code/repos/github.com/you/app/memory/build.md" in capsys.readouterr().err


def test_init_names_the_notes_it_leaves_out(home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    memory = next(home.glob(".claude/projects/*/memory"))
    (memory / "odd.md").mkdir()
    assert main(["init", URL]) == 0
    assert "app/memory/odd.md stays on this machine: not a regular file" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["init", "join"])
def test_setting_up_with_a_public_repo_is_an_error(
    home: Path, memory_repo: Path, command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "why_not_private", lambda url: "it is public")
    assert main([command, URL]) == 1
    assert capsys.readouterr() == ("", "memloft: error: it is public\n")
    assert not (home / ".memloft").exists()


def test_init_refuses_a_url_the_environment_overrules(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMLOFT_REPO_URL", "https://example.com/you/other.git")
    assert main(["init", URL]) == 1
    assert "another memory repo, https://example.com/you/other.git" in capsys.readouterr().err


def consolidate_gives(monkeypatch: pytest.MonkeyPatch, done: Done) -> None:
    def run(*_: object, starting: Callable[[list[Task]], None], **__: object) -> Done:
        if done.tasks:
            starting([Task("github.com/you/app"), Task("")])
        return done

    monkeypatch.setattr("memloft.consolidate.run", run)


@pytest.mark.parametrize(
    ("done", "says"),
    [
        (Done("https://example.com/pull/1", 2, Proposals()), "Opened https://example.com/pull/1\n"),
        (Done(None, 2, Proposals()), "Claude Code had no changes to propose."),
        (Done(None, 0, Proposals()), "Nothing to consolidate"),
    ],
)
def test_consolidate_says_what_came_of_it(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], done: Done, says: str
) -> None:
    consolidate_gives(monkeypatch, done)
    assert main(["consolidate"]) == 0
    out = capsys.readouterr().out
    assert says in out
    assert ("Asking Claude Code about github.com/you/app, your CLAUDE.md." in out) == bool(done.tasks)


def test_consolidate_names_a_project_it_got_no_answer_for(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    consolidate_gives(monkeypatch, Done("link", 2, Proposals(failed={"github.com/you/app": "too long"})))
    assert main(["consolidate"]) == 0
    assert capsys.readouterr().err == "memloft: warning: nothing proposed for github.com/you/app: too long\n"


def test_consolidate_needs_a_machine_that_is_set_up(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["consolidate"]) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and "memloft: error: this machine isn't set up yet" in captured.err

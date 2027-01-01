import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path
from typing import Any

import pytest
from conftest import Terminal
from test_claude_code import fake
from test_cloud_memory import put_record

from memloft import __version__, cli, hook_state, lock, machine_sync
from memloft.cli import main
from memloft.consolidate import Done
from memloft.git import GitError
from memloft.home import Home
from memloft.log import HOOK, KEEP, KEEP_HOOKS
from memloft.machine_sync import STARTED_OVER
from memloft.projects import Reason, folder_name, full_folder_name
from memloft.proposals import CLAUDE_MD, Proposals, Task
from memloft.report import REASONS
from memloft.settings import PREFIX
from memloft.skills import MORE_FILES


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty home folder, with none of this machine's own memloft settings."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    for name in [name for name in os.environ if name.startswith(PREFIX)]:
        monkeypatch.delenv(name)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.setattr(cli, "which", lambda command: command)  # memloft is on the PATH
    return tmp_path


def write_config(home: Path, text: str) -> Path:
    path = home / ".memloft" / "config.toml"
    path.parent.mkdir(exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def logs(home: Path, command: str = "*") -> list[Path]:
    return sorted(Home(home).logs.glob(f"{'?' * 15}-{command}-*.log"))


def log_text(home: Path, command: str = "*") -> str:
    return "".join(path.read_text(encoding="utf-8") for path in logs(home, command))


def error(home: Path, text: str) -> str:
    """What the only command so far says as it fails."""
    (path,) = logs(home)
    return f"memloft: error: {text}\nmemloft: the log is {path}\n"


def bug(*_: object) -> int:
    raise KeyError("gone")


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


@pytest.mark.parametrize("argv", [["status", "--quie"], ["config", "--js"], ["--conf", "x.toml", "config"]])
def test_a_shortened_option_is_refused(home: Path, argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(argv)
    assert stop.value.code == 2


def test_ctrl_c_stops_without_a_traceback(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def stop(*_: object, **__: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "projects_here", stop)
    assert main(["status"]) == 130
    assert capsys.readouterr() == ("", "memloft: stopped\n")
    monkeypatch.setattr("memloft.hook_events.handle", stop)
    assert run_hook("Stop", monkeypatch, home) == 0


def test_a_claude_folder_memloft_doesnt_look_in_is_a_warning(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    assert main(["config"]) == 0
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / "elsewhere"))
    assert main(["config"]) == 0
    err = capsys.readouterr().err
    assert err.startswith("memloft: warning: CLAUDE_CONFIG_DIR ") and str(home / "elsewhere") in err
    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", "none")
    assert main(["config"]) == 0
    assert "CLAUDE_CONFIG_DIR tells Claude Code" in capsys.readouterr().err  # also while it is off


def test_config_shows_each_value_and_where_it_came_from(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_config(home, '[checkouts]\nfolders = ["~/git", "~/work"]\n')
    monkeypatch.setenv("MEMLOFT_REPO_URL", "git@example.com:you/memories.git")
    monkeypatch.setenv("MEMLOFT_MACHINE_NAME", "laptop-7")
    monkeypatch.setenv("MEMLOFT_SYNC_INSTRUCTIONS", "false")
    assert main(["config"]) == 0
    assert capsys.readouterr().out == (
        f"Settings file: {path}\n"
        "\n"
        "repo.url            git@example.com:you/memories.git  MEMLOFT_REPO_URL\n"
        "machine.name        laptop-7                          MEMLOFT_MACHINE_NAME\n"
        "sync.agents         claude-code                       default\n"
        "sync.instructions   false                             MEMLOFT_SYNC_INSTRUCTIONS\n"
        "sync.across_agents  (none)                            default\n"
        "consolidate.agent   (none)                            default\n"
        "checkouts.folders   ~/git, ~/work                     file\n"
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
            {"key": "sync.agents", "value": ["claude-code"], "source": "default"},
            {"key": "sync.instructions", "value": True, "source": "default"},
            {"key": "sync.across_agents", "value": [], "source": "default"},
            {"key": "consolidate.agent", "value": None, "source": "default"},
            {"key": "checkouts.folders", "value": ["~/café"], "source": "file"},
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
    assert err == error(home, f"{path}: repo.url must be text, in quotes")


def test_a_warning_goes_to_stderr_and_memloft_carries_on(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_config(home, '[repo]\nulr = "x"\n')
    assert main(["config", "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["file"] == str(path)
    assert err == f"memloft: warning: {path}: repo.ulr isn't a setting memloft knows\n"


NOT_SET_UP = "Memory repo: none. Set this machine up with memloft init or memloft join."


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
        f"{NOT_SET_UP}\n"
        "\n"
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
    assert (
        out == f"{NOT_SET_UP}\n\nProjects on this machine:\n  host.com/me/app  {full_folder_name(str(git / 'app'))}\n"
    )
    assert err == f"memloft: warning: checkouts.folders has {missing}, which isn't a folder\n"
    assert not (home / ".claude").exists()


def test_status_without_claude_code(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status"]) == 0
    assert capsys.readouterr().out == f"{NOT_SET_UP}\n\nProjects on this machine: none\n"


def test_status_without_git_is_an_error(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    claude_folder(home, home)
    monkeypatch.setenv("PATH", str(home))  # a folder without git in it
    assert main(["status"]) == 1
    assert capsys.readouterr() == ("", error(home, "git isn't installed, or isn't on the PATH"))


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
    folder = Home(home).claude_projects / folder_name(str(checkout))
    (folder / "memory").mkdir(parents=True)
    (folder / "session.jsonl").write_text(json.dumps({"cwd": str(checkout)}), encoding="utf-8")
    for note, text in notes.items():
        (folder / "memory" / note).write_text(text, encoding="utf-8")


def use_home(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Become another machine, whose user's home folder this is."""
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    return home


def memory(home: Path, checkout: str) -> Path:
    return Home(home).claude_projects / folder_name(str(home / checkout)) / "memory"


def test_init_sends_this_machines_notes_and_join_gets_them(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "how to build", "MEMORY.md": "index"})
    assert main(["init", URL, "--no-hooks"]) == 0
    assert capsys.readouterr().out == f"Set up the memory repo {URL} with 1 notes from 1 projects.\n"

    second = use_home(home / "second", monkeypatch)
    add_checkout(second, "app", {"test.md": "how to test"})
    config = second / "new.toml"
    assert main(["join", URL, "--no-hooks", "--config", str(config)]) == 0
    # Saved with the URL, so that a later version with other defaults doesn't change what this machine syncs
    assert config.read_text() == f'[repo]\nurl = "{URL}"\n\n[sync]\nacross_agents = []\nagents = ["claude-code"]\n'
    assert capsys.readouterr().out == (
        f"This machine now uses the memory repo {URL}.\n"
        "To this machine:\n"
        "  added  github.com/you/app  memory/build.md\n"
        "\n"
        f"To {URL}:\n"
        "  added  github.com/you/app  memory/test.md\n"
    )
    assert (memory(second, "app") / "build.md").read_text() == "how to build"
    assert "(build.md)" in (memory(second, "app") / "MEMORY.md").read_text()


@pytest.mark.parametrize("synced", [True, False])
def test_init_sends_claude_md_unless_a_setting_says_no(
    home: Path, memory_repo: Path, synced: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "how to build"})
    (home / ".claude" / "CLAUDE.md").write_bytes(b"my rules\r\n")
    (home / ".claude" / ".credentials.json").write_text("{}")
    (home / ".claude" / "settings.json").write_text('{"env": {"KEY": "secret"}}')
    if not synced:
        monkeypatch.setenv("MEMLOFT_SYNC_INSTRUCTIONS", "false")
    assert main(["init", URL, "--no-hooks"]) == 0
    said = " and your CLAUDE.md" if synced else ""
    assert capsys.readouterr().out == f"Set up the memory repo {URL} with 1 notes from 1 projects{said}.\n"
    sent = home / ".memloft" / "repo" / "claude-code" / "home"
    assert {file.name: file.read_bytes() for file in sent.glob("*")} == ({"CLAUDE.md": b"my rules\n"} if synced else {})


def test_init_sends_notes_of_a_checkout_only_the_search_finds(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "how to build"})
    for transcript in (home / ".claude" / "projects").glob("*/*.jsonl"):
        transcript.unlink()  # as Claude Code does after 30 days
    monkeypatch.setenv("MEMLOFT_CHECKOUTS_FOLDERS", str(home))
    assert main(["init", URL]) == 0
    assert "with 1 notes from 1 projects" in capsys.readouterr().out


def test_notes_reach_a_checkout_claude_code_has_never_opened(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    add_checkout(home, "app", {"build.md": "---\nname: Build\ndescription: how to build\n---\n"})
    main(["init", URL])

    second = use_home(home / "second", monkeypatch)
    add_checkout(second, "git/my_app", {})
    shutil.rmtree(Home(second).claude)  # only the checkout is left
    monkeypatch.setenv("MEMLOFT_CHECKOUTS_FOLDERS", str(second / "git"))
    assert main(["join", URL]) == 0
    folder = memory(second, "git/my_app")
    assert {file.name for file in folder.iterdir()} == {"build.md", "MEMORY.md"}
    assert (folder / "MEMORY.md").read_text(encoding="utf-8") == "- [Build](build.md) — how to build\n"

    use_home(home, monkeypatch)
    (memory(home, "app") / "test.md").write_text("how to test")
    assert main(["sync"]) == 0
    use_home(second, monkeypatch)
    assert main(["sync"]) == 0
    assert (folder / "test.md").read_text() == "how to test"
    assert (folder / "MEMORY.md").read_text(encoding="utf-8") == (
        "- [Build](build.md) — how to build\n- [test](test.md)\n"
    )


def test_init_exits_with_3_when_two_checkouts_notes_differ(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    add_checkout(home, "app2", {"build.md": "two"})
    assert main(["init", URL]) == 3
    assert capsys.readouterr().err == (
        "memloft: conflict: github.com/you/app: memory/build.md waits for consolidation\n"
    )
    for checkout in ("app", "app2"):
        notes = [note.read_text() for note in memory(home, checkout).glob("build*.md")]
        assert sorted(notes) == ["one", "two"]


def test_a_session_in_either_checkout_doesnt_move_a_shared_folder_to_the_other_project(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = home / "git" / "my-app", home / "git" / "my_app"
    for checkout, remote in ((first, "git@github.com:you/my-app.git"), (second, "git@github.com:you/my_app.git")):
        subprocess.run(["git", "init", "--quiet", str(checkout)], check=True)
        subprocess.run(["git", "-C", str(checkout), "remote", "add", "origin", remote], check=True)
    folder = Home(home).claude_projects / folder_name(str(first))
    (folder / "memory").mkdir(parents=True)
    (folder / "memory" / "deploy.md").write_text("how to deploy", encoding="utf-8")
    transcript = folder / "first.jsonl"
    transcript.write_text(json.dumps({"cwd": str(first)}) + "\n", encoding="utf-8")
    os.utime(transcript, (1_000_000, 1_000_000))
    assert main(["init", URL, "--no-hooks"]) == 0
    assert "github.com/you/my-app/memory/deploy.md" in git_files(memory_repo)

    transcript = folder / "second.jsonl"
    transcript.write_text(json.dumps({"cwd": str(second)}) + "\n", encoding="utf-8")
    os.utime(transcript, (1_000_010, 1_000_010))
    capsys.readouterr()

    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert f"Not synced:\n  {folder.name}  two projects' checkouts share it\n" in out
    assert main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["skipped"] == [{"folder": folder.name, "reason": "shared"}]
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == "Nothing to sync.\n"
    third = folder / "third.jsonl"
    third.write_text(json.dumps({"cwd": str(first)}) + "\n", encoding="utf-8")
    os.utime(third, (1_000_020, 1_000_020))
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == "Nothing to sync.\n"
    files = git_files(memory_repo)
    assert "github.com/you/my-app/memory/deploy.md" in files
    assert "github.com/you/my_app/memory/deploy.md" not in files
    assert (folder / "memory" / "deploy.md").read_text(encoding="utf-8") == "how to deploy"


def test_a_note_changed_between_init_and_the_first_sync_is_no_conflict(home: Path, memory_repo: Path) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    assert main(["init", URL]) == 0
    (memory(home, "app") / "build.md").write_text("two")
    assert main(["sync"]) == 0


def test_when_only_the_first_sync_fails_sync_finishes(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object, **__: object) -> None:
        raise GitError("the network dropped")

    add_checkout(home, "app", {"build.md": "one"})
    with monkeypatch.context() as broken:
        broken.setattr(machine_sync, "sync", fail)
        assert main(["init", URL]) == 1
    assert "this machine is set up, but its first sync failed: the network dropped. Run memloft sync" in (
        capsys.readouterr().err
    )
    assert main(["sync"]) == 0


def test_init_names_the_notes_it_leaves_out(home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    memory = next(home.glob(".claude/projects/*/memory"))
    (memory / "odd.md").mkdir()
    assert main(["init", URL]) == 0
    assert "app: memory/odd.md isn't synced: not a regular file" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["init", "join"])
def test_setting_up_with_a_public_repo_is_an_error(
    home: Path, memory_repo: Path, command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "why_not_private", lambda url: "it is public")
    assert main([command, URL]) == 1
    assert capsys.readouterr() == ("", error(home, "it is public"))
    assert [path.name for path in (home / ".memloft").iterdir()] == ["logs"]


def test_init_refuses_a_url_the_environment_overrules(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMLOFT_REPO_URL", "https://example.com/you/other.git")
    assert main(["init", URL]) == 1
    assert "another memory repo, https://example.com/you/other.git" in capsys.readouterr().err


@pytest.fixture
def slow(monkeypatch: pytest.MonkeyPatch) -> None:
    """As if every command took long enough to show what it is doing."""
    monkeypatch.setattr("memloft.progress.DELAY_SECONDS", 0)


def steps(command: list[str], code: int, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """What a command that ends with this code shows in a terminal, one after another. All of it has to be gone in the
    end."""
    terminal = Terminal()
    with monkeypatch.context() as patch:
        patch.setattr("sys.stderr", terminal)
        assert main(command) == code
    assert terminal.screen() == ""
    return terminal.steps()


def test_a_terminal_shows_what_every_slow_command_is_doing(
    home: Path, memory_repo: Path, slow: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "use make"})
    privacy, clone = "checking that the memory repo is private", "cloning the memory repo"
    fetch, push = "fetching the memory repo", "pushing to the memory repo"
    assert steps(["init", URL], 0, monkeypatch) == [
        *("finding projects", privacy, "reading this machine's notes", clone, push),
        *(fetch, "merging"),
    ]
    (memory(home, "app") / "build.md").write_text("use ninja")
    assert steps(["status"], 0, monkeypatch) == ["finding projects", "comparing files"]
    assert steps(["diff"], 0, monkeypatch) == ["finding projects", fetch, "comparing files"]
    assert steps(["sync"], 0, monkeypatch) == ["finding projects", fetch, "merging", push]

    second = use_home(home / "second", monkeypatch)
    add_checkout(second, "app", {"build.md": "use make"})
    capsys.readouterr()
    terminal = Terminal()
    with monkeypatch.context() as patch:
        patch.setattr("sys.stderr", terminal)
        assert main(["join", URL]) == 3
    assert terminal.steps() == ["finding projects", privacy, clone, fetch, "merging", push]
    assert terminal.screen() == "memloft: conflict: github.com/you/app: memory/build.md waits for consolidation"

    monkeypatch.setattr("memloft.claude_code.find", lambda: "claude")
    monkeypatch.setattr("memloft.claude_code.ask", lambda *_: {"changes": []})
    monkeypatch.setattr("memloft.github.open_pull_requests", lambda _: {})
    assert steps(["consolidate"], 0, monkeypatch) == [
        *(privacy, clone, "looking for an earlier consolidation", "looking for conflicts and duplicates"),
        "waiting for Claude Code: github.com/you/app (1 of 1)",
    ]


@pytest.mark.parametrize(
    ("command", "terminal"),
    [(["sync"], False), (["sync", "--quiet"], True), (["status"], False), (["status", "--json"], True)],
)
def test_scripts_and_quiet_get_no_progress(
    home: Path, memory_repo: Path, slow: None, command: list[str], terminal: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert main(["init", URL]) == 0
    stderr = Terminal() if terminal else io.StringIO()
    monkeypatch.setattr("sys.stderr", stderr)
    assert main(command) == 0
    assert stderr.getvalue() == ""


def test_the_hooks_show_no_progress(
    home: Path, memory_repo: Path, slow: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {})
    assert main(["init", URL]) == 0
    capsys.readouterr()
    terminal = Terminal()
    monkeypatch.setattr("sys.stderr", terminal)
    assert run_hook("SessionStart", monkeypatch, home) == 0
    assert (capsys.readouterr().out, terminal.getvalue()) == ("", "")


def test_a_sync_that_waits_for_another_says_so_on_a_line_of_its_own(
    home: Path, memory_repo: Path, slow: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def give_up(_: float) -> None:
        raise GitError("still waiting")

    assert main(["init", URL]) == 0
    terminal = Terminal()
    monkeypatch.setattr("sys.stderr", terminal)
    with lock.hold(Home(home).lock):
        monkeypatch.setattr("memloft.lock.time.sleep", give_up)
        assert main(["sync"]) == 1
    assert terminal.steps()[-1] == "waiting for another memloft"
    assert terminal.screen() == (
        "memloft: waiting for another memloft on this machine to finish\nmemloft: error: still waiting\n"
        f"memloft: the log is {logs(home, 'sync')[0]}"
    )


@pytest.mark.parametrize("command", ["sync", "diff", "consolidate"])
def test_these_commands_need_a_machine_that_is_set_up(
    home: Path, command: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main([command]) == 1
    out, err = capsys.readouterr()
    assert out == "" and "isn't set up yet. Run memloft init <repo-url>" in err
    assert [path.name for path in home.rglob("*") if path.is_dir()] == [".memloft", "logs"]
    assert [path for path in home.rglob("*") if path.is_file()] == logs(home, command)


def test_sync_status_and_diff(home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_checkout(home, "app", {"build.md": "---\nname: Build\n---\nuse make\n"})
    main(["init", URL])
    (memory(home, "app") / "build.md").write_bytes(b"---\nname: Build\n---\nuse ninja\n")
    (memory(home, "app") / "test.md").write_bytes(b"use pytest\n")
    capsys.readouterr()

    assert main(["status", "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", shown["repo"].pop("last_sync"))
    assert shown == {
        "repo": {"url": URL},
        "machine": socket.gethostname(),
        "projects": [{"key": "github.com/you/app", "folders": [folder_name(str(home / "app"))]}],
        "skipped": [],
        "waiting": [
            {"project": "github.com/you/app", "file": "memory/build.md", "change": "changed", "from": "machine"},
            {"project": "github.com/you/app", "file": "memory/test.md", "change": "added", "from": "machine"},
        ],
        "conflicts": [],
        "left_out": [],
    }

    assert main(["diff"]) == 0
    assert capsys.readouterr().out == (
        "In the memory repo:\n"
        "\n"
        "changed: github.com/you/app  memory/build.md\n"
        "  @@ -1,4 +1,4 @@\n"
        "   ---\n"
        "   name: Build\n"
        "   ---\n"
        "  -use make\n"
        "  +use ninja\n"
        "\n"
        "added: github.com/you/app  memory/test.md\n"
        "  @@ -0,0 +1 @@\n"
        "  +use pytest\n"
        "\n"
        "On this machine:\n"
        "\n"
        "changed: github.com/you/app  memory/MEMORY.md\n"
        "  @@ -1 +1,2 @@\n"
        "   - [Build](build.md)\n"
        "  +- [test](test.md)\n"
    )

    assert main(["sync"]) == 0
    assert capsys.readouterr().out == (
        f"To {URL}:\n  changed  github.com/you/app  memory/build.md\n  added    github.com/you/app  memory/test.md\n"
    )
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == "Nothing to sync.\n"
    assert main(["diff"]) == 0
    assert capsys.readouterr().out == "A sync would change nothing.\n"


def test_sessions_in_worktrees_add_few_git_calls_to_a_sync(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Starting git is slow on Windows, and a checkout can have had sessions in dozens of worktrees."""
    add_checkout(home, "app", {"build.md": "use make"})
    monkeypatch.setenv("MEMLOFT_CHECKOUTS_FOLDERS", str(home / "app"))
    main(["init", URL])
    calls: list[object] = []
    run, start = subprocess.run, subprocess.Popen

    def counted(command: list[str], **options: Any) -> Any:
        calls.append(command)
        return start(command, **options)

    def git_calls_of_a_sync() -> int:
        calls.clear()
        with monkeypatch.context() as patch:
            patch.setattr(subprocess, "Popen", counted)
            assert main(["sync"]) == 0
        return len(calls)

    before = git_calls_of_a_sync()
    git = ["git", "-C", str(home / "app")]
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    run([*git, *identity, "commit", "--quiet", "--allow-empty", "-m", "start"], check=True)
    for number in range(4):
        run([*git, "worktree", "add", "--quiet", "--detach", str(home / f"worktree{number}")], check=True)
        claude_folder(home, home / f"worktree{number}")
        claude_folder(home, home / "app" / f"deleted{number}")
    # One for each worktree, to ask whose it is. The remote is known, and so is the folder around the deleted ones.
    assert git_calls_of_a_sync() == before + 4


def test_status_for_people(home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    add_checkout(home, "app2", {"build.md": "two"})
    main(["init", URL])
    (memory(home, "app") / "test.md").write_text("use pytest")
    capsys.readouterr()
    assert main(["status"]) == 3
    out = capsys.readouterr().out
    assert out.startswith(f"Memory repo: {URL}\nMachine: {socket.gethostname()}\nLast sync: 2")
    assert out.endswith(
        "Waiting to go to the memory repo:\n"
        "  added  github.com/you/app  memory/test.md\n"
        "\n"
        "Waiting to come to this machine: none\n"
        "\n"
        "Conflicts waiting for consolidation:\n"
        "  github.com/you/app  memory/build.md\n"
    )


def test_status_names_the_files_that_arent_synced(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "make"})
    main(["init", URL, "--no-hooks"])
    (memory(home, "app") / "shared.md").mkdir()
    skill = home / ".claude" / "skills" / "deploy"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("run it")
    (skill / "run.sh").write_text("run")
    capsys.readouterr()

    assert main(["status"]) == 0
    assert capsys.readouterr().out.endswith(
        "Files that aren't synced:\n"
        f"  ~/.claude           skills/deploy     {MORE_FILES}\n"
        "  github.com/you/app  memory/shared.md  not a regular file\n"
    )
    assert main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["left_out"] == [
        {"project": None, "file": "~/.claude/skills/deploy", "reason": MORE_FILES},
        {"project": "github.com/you/app", "file": "memory/shared.md", "reason": "not a regular file"},
    ]
    assert main(["status", "--quiet"]) == 0
    assert "memory/shared.md" in capsys.readouterr().err


def test_skills_are_shared_if_the_setting_says_so_and_status_warns_where_it_doesnt(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    skill = home / ".claude" / "skills" / "release" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("tag it", encoding="utf-8")
    monkeypatch.setenv("MEMLOFT_SYNC_ACROSS_AGENTS", "skills")
    assert main(["init", URL, "--no-hooks"]) == 0
    assert (home / ".agents" / "skills" / "release" / "SKILL.md").read_text(encoding="utf-8") == "tag it"
    capsys.readouterr()
    assert main(["status"]) == 0
    assert capsys.readouterr().err == ""
    monkeypatch.delenv("MEMLOFT_SYNC_ACROSS_AGENTS")
    # Not about itself: it stops sharing at its next sync
    assert main(["status", "--json"]) == 0
    assert capsys.readouterr().err == ""
    # As another machine would see it
    monkeypatch.setenv("MEMLOFT_MACHINE_NAME", "other")
    assert main(["status", "--json"]) == 0
    assert "another machine shares its skills between agents, and this one doesn't" in capsys.readouterr().err


def test_a_conflict_makes_every_command_exit_with_3_and_quiet_prints_only_that(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    add_checkout(home, "app2", {"build.md": "two"})
    conflict = "memloft: conflict: github.com/you/app: memory/build.md waits for consolidation\n"
    for argv in (["--quiet", "init", URL], ["sync", "--quiet"], ["--quiet", "status"], ["diff", "--quiet"]):
        assert main(argv) == 3
        assert capsys.readouterr() == ("", conflict)
    # JSON isn't hidden, and is all there is
    assert main(["status", "--json", "--quiet"]) == 3
    out, err = capsys.readouterr()
    assert json.loads(out)["conflicts"] == [{"project": "github.com/you/app", "file": "memory/build.md"}]
    assert err == ""


def test_status_json_before_this_machine_is_set_up(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["status", "--json"]) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown.pop("machine") == socket.gethostname()
    assert shown == {"repo": None} | {key: [] for key in ("projects", "skipped", "waiting", "conflicts", "left_out")}


def test_quiet_hides_the_settings_but_not_their_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config", "--quiet"]) == 0
    assert capsys.readouterr() == ("", "")
    assert main(["config", "--quiet", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["file"] is None


def test_a_damaged_manifest_is_an_error(home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    main(["init", URL])
    (home / ".memloft" / "manifest.json").write_text("{")
    for command in ("sync", "status", "diff"):
        capsys.readouterr()
        assert main([command]) == 1
        assert "Delete it and sync again" in capsys.readouterr().err


def test_claude_md_is_in_status_diff_and_sync_unless_the_setting_is_off(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["init", URL, "--no-hooks"])
    (home / ".claude").mkdir()
    (home / ".claude" / "CLAUDE.md").write_bytes(b"be brief\n")
    monkeypatch.setenv("MEMLOFT_SYNC_INSTRUCTIONS", "false")
    capsys.readouterr()
    assert main(["status", "--json"]) == main(["diff"]) == main(["sync"]) == 0
    out = capsys.readouterr().out
    assert '"waiting": []' in out and out.endswith("A sync would change nothing.\nNothing to sync.\n")

    monkeypatch.delenv("MEMLOFT_SYNC_INSTRUCTIONS")
    assert main(["status", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["waiting"] == [
        {"project": None, "file": "~/.claude/CLAUDE.md", "change": "added", "from": "machine"}
    ]
    assert main(["diff"]) == 0
    assert capsys.readouterr().out == (
        "In the memory repo:\n\nadded: ~/.claude  CLAUDE.md\n  @@ -0,0 +1 @@\n  +be brief\n"
    )
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == f"To {URL}:\n  added  ~/.claude  CLAUDE.md\n"


def test_skills_and_rules_are_synced_unless_the_setting_is_off(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    release = home / ".claude" / "skills" / "release" / "SKILL.md"
    release.parent.mkdir(parents=True)
    release.write_bytes(b"tag it\n")
    monkeypatch.setenv("MEMLOFT_SYNC_INSTRUCTIONS", "false")
    assert main(["init", URL, "--no-hooks"]) == 0
    assert "skills" not in capsys.readouterr().out
    monkeypatch.delenv("MEMLOFT_SYNC_INSTRUCTIONS")
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == f"To {URL}:\n  added  ~/.claude  skills/release/SKILL.md\n"
    style = home / ".claude" / "rules" / "style.md"
    style.parent.mkdir()
    style.write_bytes(b"be brief\n")
    monkeypatch.setenv("MEMLOFT_SYNC_INSTRUCTIONS", "false")
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == "Nothing to sync.\n"
    monkeypatch.delenv("MEMLOFT_SYNC_INSTRUCTIONS")
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == f"To {URL}:\n  added  ~/.claude  rules/style.md\n"
    (release.parent / "run.sh").write_bytes(b"make\n")
    assert main(["sync"]) == 0
    assert "warning: ~/.claude/skills/release isn't synced: it has more files than" in capsys.readouterr().err


def run_hook(event: str, monkeypatch: pytest.MonkeyPatch, home: Path, *options: str) -> int:
    """memloft hooks run, as Claude Code calls it for a session in the app checkout."""
    data = {"hook_event_name": event, "session_id": "one", "cwd": str(home / "app")}
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(json.dumps(data).encode())))
    return main(["hooks", "run", *options])


def test_hooks_install_status_and_remove(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    file = home / ".claude" / "settings.json"
    events = ["SessionStart", "Stop"]

    def status() -> object:
        assert main(["hooks", "status", "--json"]) == 0
        return json.loads(capsys.readouterr().out)

    def shown(there: bool) -> object:
        hooks = [{"event": event, "installed": there} for event in events]
        none = [{"event": event, "installed": False} for event in events]
        other = str(home / ".copilot" / "hooks" / "memloft.json")
        return {
            "agents": [
                {"agent": "claude-code", "file": str(file), "installed": there, "hooks": hooks},
                {"agent": "copilot-cli", "file": other, "installed": False, "hooks": none},
            ]
        }

    assert status() == shown(False)
    assert main(["hooks", "install"]) == 0
    assert capsys.readouterr() == (f"Automatic sync is now on: the hooks are in {file}.\n", "")
    assert status() == shown(True)
    assert main(["hooks", "install"]) == 0
    assert "already on" in capsys.readouterr().out
    assert main(["hooks", "status"]) == 0
    assert capsys.readouterr().out == f"Automatic sync is on: memloft's hooks are in {file}.\n"

    settings = json.loads(file.read_text())
    del settings["hooks"]["Stop"]
    file.write_text(json.dumps(settings))
    assert main(["hooks", "status"]) == 0
    assert "only partly on" in (out := capsys.readouterr().out) and "for Stop." in out

    assert main(["hooks", "remove"]) == 0
    assert "now off" in capsys.readouterr().out
    assert main(["hooks", "remove", "--quiet"]) == 0
    assert capsys.readouterr() == ("", "")
    assert json.loads(file.read_text()) == {}
    assert main(["hooks", "status"]) == 0
    assert "is off" in capsys.readouterr().out


def test_copilot_clis_hooks_are_installed_if_it_is_on_and_used_here(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    claude, copilot = home / ".claude" / "settings.json", home / ".copilot" / "hooks" / "memloft.json"
    (home / ".copilot").mkdir()
    assert main(["hooks", "install"]) == 0
    assert claude.exists() and not copilot.exists()
    assert str(copilot) not in capsys.readouterr().out

    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", f"claude-code{os.pathsep}copilot-cli")
    (home / ".copilot").rmdir()
    assert main(["hooks", "install"]) == 0
    assert "added no hooks for Copilot CLI, since ~/.copilot isn't there" in capsys.readouterr().err
    assert not (home / ".copilot").exists()

    (home / ".copilot").mkdir()
    assert main(["hooks", "install"]) == 0
    out = capsys.readouterr().out
    assert f"already on: the hooks are in {claude}" in out and f"now on: the hooks are in {copilot}" in out
    assert main(["hooks", "status"]) == 0
    assert capsys.readouterr().out.count("Automatic sync is on") == 2

    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", "claude-code")
    assert main(["hooks", "status"]) == 0
    assert "doesn't name copilot-cli. memloft's hooks are still in" in capsys.readouterr().out
    assert main(["hooks", "remove"]) == 0
    assert "now off" in capsys.readouterr().out
    assert not copilot.exists()


def test_copilot_clis_hooks_sync_and_tell_it_what_arrived(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", "copilot-cli")
    first, second = home / "first", home / "second"
    for machine, command in ((first, "init"), (second, "join")):
        use_home(machine, monkeypatch)
        (machine / ".copilot").mkdir()
        assert main([command, URL]) == 0
        assert (machine / ".copilot" / "hooks" / "memloft.json").exists()
        assert not (machine / ".claude" / "settings.json").exists()
    options = ("--agent", "copilot-cli")
    use_home(first, monkeypatch)
    (first / ".copilot" / "copilot-instructions.md").write_bytes(b"be brief\n")
    capsys.readouterr()
    assert run_hook("Stop", monkeypatch, first) == 0  # Claude Code's, which is off
    assert "copilot-cli" not in git_files(memory_repo)
    assert run_hook("Stop", monkeypatch, first, *options) == 0
    assert "copilot-cli/home/copilot-instructions.md" in git_files(memory_repo)
    assert capsys.readouterr() == ("", "")

    use_home(second, monkeypatch)
    assert run_hook("SessionStart", monkeypatch, second, *options) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer.keys() == {"additionalContext"}
    assert f"new: {second / '.copilot' / 'copilot-instructions.md'}." in answer["additionalContext"]
    assert (second / ".copilot" / "copilot-instructions.md").read_bytes() == b"be brief\n"


def test_a_sync_shows_what_a_hook_couldnt_and_then_it_is_said(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", URL]) == 0
    hook_state.update(Home(home), lambda state: (replace(state, started_over=True), None))
    capsys.readouterr()
    assert main(["sync"]) == 0
    assert STARTED_OVER in capsys.readouterr().err
    assert main(["sync"]) == 0
    assert capsys.readouterr().err == ""


HOLD_OPEN = """\
import pathlib, sys, time
with pathlib.Path(sys.argv[1]).open("rb"):
    print("open", flush=True)
    sys.stdin.readline()
    time.sleep(0.2)
"""


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
@pytest.mark.parametrize("action", ["hook", "sync"])
def test_a_hook_or_a_sync_finishes_when_hooks_json_is_open_elsewhere(
    home: Path,
    memory_repo: Path,
    action: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    add_checkout(home, "app", {"build.md": "use make"})
    assert main(["init", URL, "--no-hooks"]) == 0
    state_path = Home(home).hook_state
    if action == "hook":
        hook_state.update(Home(home), lambda state: (replace(state, checked="earlier"), None))
    else:
        hook_state.update(Home(home), lambda state: (replace(state, failure="earlier"), None))
    (memory(home, "app") / "new.md").write_text("use pytest")
    capsys.readouterr()

    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD_OPEN, str(state_path)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    attempts = 0
    real_replace = os.replace

    def replace_while_held(temporary: Path, target: Path) -> None:
        nonlocal attempts
        if target == state_path:
            attempts += 1
            if attempts == 1:
                try:
                    real_replace(temporary, target)
                except PermissionError:
                    assert holder.stdin
                    holder.stdin.write("done\n")
                    holder.stdin.flush()
                    raise
                pytest.fail("Windows replaced a file that another process had open")
        real_replace(temporary, target)

    monkeypatch.setattr("memloft.files.os.replace", replace_while_held)
    try:
        assert holder.stdout and holder.stdout.readline() == "open\n"
        if action == "hook":
            assert run_hook("Stop", monkeypatch, home) == 0
            assert capsys.readouterr() == ("", "")
        else:
            assert main(["sync"]) == 0
            out, err = capsys.readouterr()
            assert out.startswith(f"To {URL}:\n") and "  added  github.com/you/app  memory/new.md" in out
            assert err == ""
    finally:
        if holder.stdin:
            holder.stdin.close()
        assert holder.wait(10) == 0
    assert attempts > 1
    state = hook_state.load(state_path)
    assert (state.checked != "earlier") if action == "hook" else (state.failure is None)


def test_a_later_memlofts_hook_for_another_agent_does_nothing(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_hook("SessionStart", monkeypatch, home, "--agent", "later") == 0
    assert capsys.readouterr() == ("", "")


def git_files(repo: Path) -> str:
    command = ["git", "-C", str(repo), "ls-tree", "-r", "--name-only", "HEAD"]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def test_hooks_alone_prints_its_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["hooks"]) == 0
    assert capsys.readouterr().out.startswith("usage: memloft hooks")


def test_installing_hooks_that_wont_find_memloft_is_a_warning(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "which", lambda command: None)
    assert main(["hooks", "install"]) == 0
    assert "isn't on the PATH" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["init", "join"])
def test_setting_up_turns_automatic_sync_on_unless_told_not_to(
    home: Path, memory_repo: Path, command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if command == "join":
        use_home(home / "first", monkeypatch)
        assert main(["init", URL, "--no-hooks"]) == 0
    for name, options, there in (("with", ["--config", "my.toml"], True), ("without", ["--no-hooks"], False)):
        if command == "init":
            subprocess.run(["git", "-C", str(memory_repo), "update-ref", "-d", "refs/heads/main"], check=True)
            subprocess.run(["git", "-C", str(memory_repo), "update-ref", "-d", "refs/heads/master"], check=True)
        user = use_home(home / name, monkeypatch)
        monkeypatch.chdir(user)
        assert main([command, URL, *options]) == 0
        file = user / ".claude" / "settings.json"
        assert file.exists() is there
        if there:
            assert (user / "my.toml").as_posix() in file.read_text()


def test_init_with_settings_it_cant_read_still_syncs(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    (home / ".claude" / "settings.json").write_text("{")
    assert main(["init", URL]) == 1
    err = capsys.readouterr().err
    assert "automatic sync isn't on" in err and "run memloft hooks install" in err
    assert (home / ".claude" / "settings.json").read_text() == "{"
    assert main(["status"]) == 0
    assert "Last sync: 2" in capsys.readouterr().out


def test_a_note_from_one_machine_is_news_to_a_session_that_starts_on_another(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = home / "first", home / "second"
    for machine, command in ((first, "init"), (second, "join")):
        use_home(machine, monkeypatch)
        add_checkout(machine, "app", {})
        assert main([command, URL]) == 0
        capsys.readouterr()
        assert run_hook("SessionStart", monkeypatch, machine) == 0
        assert capsys.readouterr() == ("", "")

    use_home(first, monkeypatch)
    (memory(first, "app") / "build.md").write_text("use make")
    assert run_hook("Stop", monkeypatch, first) == 0
    assert capsys.readouterr() == ("", "")

    use_home(second, monkeypatch)
    assert run_hook("SessionStart", monkeypatch, second) == 0
    answer = json.loads(capsys.readouterr().out)
    assert answer.keys() == {"hookSpecificOutput"}
    assert answer["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "new: build.md." in answer["hookSpecificOutput"]["additionalContext"]
    assert (memory(second, "app") / "build.md").read_text() == "use make"


@pytest.mark.parametrize("settings", ["", "[repo"])
def test_an_older_memlofts_hook_on_every_message_does_nothing(
    home: Path, settings: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_config(home, settings)
    assert run_hook("UserPromptSubmit", monkeypatch, home) == 0
    assert capsys.readouterr() == ("", "")
    assert [path.name for path in (home / ".memloft").iterdir()] == ["config.toml"]


def test_a_turn_that_changed_nothing_uses_no_network(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "one"})
    main(["init", URL])
    memory_repo.rename(home / "unreachable.git")
    capsys.readouterr()
    assert run_hook("Stop", monkeypatch, home) == 0
    assert capsys.readouterr() == ("", "")
    (memory(home, "app") / "build.md").write_text("another")
    assert run_hook("Stop", monkeypatch, home) == 0
    assert "memloft: the sync failed" in json.loads(capsys.readouterr().out)["systemMessage"]


def test_the_hooks_dont_repeat_a_conflict_a_sync_by_hand_named(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "use make"})
    assert main(["init", URL, "--no-hooks"]) == 0
    add_checkout(home, "app2", {"build.md": "use ninja"})
    assert main(["sync"]) == 3
    assert "conflict: " in capsys.readouterr().err
    assert run_hook("SessionStart", monkeypatch, home) == 0
    assert "conflict: " not in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["hooks", "run"],
        ["hooks", "run", "--no-such-option", "word"],
        ["hooks", "run", "--config"],
        ["--quiet", "--config", "missing.toml", "hooks", "run"],
        ["hooks", "run", "--config", "missing.toml"],
        ["hooks", "run", "--help"],
        ["hooks", "run", "--config", "--help"],
        ["--conf", "missing.toml", "hooks", "run"],
        ["--a-later-option", "its-value", "hooks", "run"],
        ["hooks", "--quiet", "run"],
    ],
)
@pytest.mark.parametrize("data", [b"", b"nonsense", b'{"hook_event_name": "Stop", "session_id": "1", "cwd": "."}'])
def test_hooks_run_always_exits_with_0(
    home: Path, argv: list[str], data: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data)))
    assert main(argv) == 0


def test_hooks_run_reports_what_nobody_expected(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def fail(*_: object, **__: object) -> None:
        raise RuntimeError("a bug")

    monkeypatch.setattr("memloft.hook_events.handle", fail)
    assert run_hook("Stop", monkeypatch, home) == 0
    assert json.loads(capsys.readouterr().out) == {"systemMessage": "memloft: a bug"}


def test_hooks_run_by_hand_doesnt_wait_for_an_event(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("sys.stdin", Terminal())
    assert main(["hooks", "run"]) == 0
    assert "run memloft sync" in capsys.readouterr().out


def test_with_claude_code_off_every_command_leaves_its_files_alone(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "make"})
    (home / ".claude" / "CLAUDE.md").write_bytes(b"be brief\n")
    off = write_config(home, "[sync]\nagents = []\n")
    assert main(["init", URL]) == 0
    out, err = capsys.readouterr()
    assert out == f"Set up the memory repo {URL} with 0 notes from 0 projects.\n"
    assert "added no hooks, since sync.agents doesn't name claude-code" in err
    assert not (home / ".claude" / "settings.json").exists()
    assert main(["sync"]) == main(["diff"]) == main(["consolidate"]) == 0
    assert capsys.readouterr() == (
        "Nothing to sync.\n"
        "A sync would change nothing.\n"
        "Nothing to consolidate: sync.agents names no agent, so every one is off.\n",
        "",
    )
    assert main(["status"]) == 0
    assert "Off, since sync.agents doesn't name it: claude-code." in capsys.readouterr().out
    files = subprocess.run(["git", "-C", str(memory_repo), "ls-tree", "-r", "--name-only", "HEAD"], capture_output=True)
    assert files.stdout.split() == [b"claude-code/.gitattributes", b"memloft.json"]

    off.write_text(off.read_text().replace("[]", '["claude-code", "codex"]'))
    assert main(["sync"]) == 0
    out, err = capsys.readouterr()
    assert "added  ~/.claude           CLAUDE.md" in out and "added  github.com/you/app  memory/build.md" in out
    assert "sync.agents has 'codex', which isn't an agent memloft knows" in err


def answer(monkeypatch: pytest.MonkeyPatch, *lines: str) -> None:
    """Somebody sits at the terminal, and types these lines."""
    monkeypatch.setattr(cli, "can_ask", lambda: True)
    monkeypatch.setattr("sys.stdin", io.StringIO("".join(f"{line}\n" for line in lines)))


def settings_file(home: Path) -> str:
    return (home / ".memloft" / "config.toml").read_text(encoding="utf-8")


QUESTION = "Sync Copilot CLI"


@pytest.mark.parametrize("command", ["init", "join"])
def test_setup_asks_about_an_agent_it_finds_and_saves_a_yes(
    home: Path, memory_repo: Path, command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if command == "join":
        use_home(home / "first", monkeypatch)
        assert main(["init", URL]) == 0
        use_home(home, monkeypatch)
    (home / ".claude").mkdir()
    (home / ".copilot").mkdir()
    (home / ".copilot" / "copilot-instructions.md").write_bytes(b"be brief\n")
    answer(monkeypatch, "what?", "Y", "n")
    assert main([command, URL]) == 0
    err = capsys.readouterr().err
    assert err.count("Sync Copilot CLI too? [y/N] ") == 2 and "look for secrets in them first" in err
    assert 'agents = ["claude-code", "copilot-cli"]' in settings_file(home)
    assert "copilot-cli/home/copilot-instructions.md" in git_files(memory_repo)
    assert (home / ".copilot" / "hooks" / "memloft.json").exists() and (home / ".claude" / "settings.json").exists()


def test_without_claude_code_a_yes_turns_on_only_the_other_agent(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".copilot").mkdir()
    (home / ".copilot" / "copilot-instructions.md").write_bytes(b"be brief\n")
    answer(monkeypatch, "y", "y")
    assert main(["init", URL]) == 0
    err = capsys.readouterr().err
    assert "You use Copilot CLI on this machine. " in err and "Sync Copilot CLI? [y/N] " in err
    assert SHARE not in err  # with only one agent there is nothing to share
    assert 'agents = ["copilot-cli"]' in settings_file(home)
    assert "copilot-cli/home/copilot-instructions.md" in git_files(memory_repo)
    assert (home / ".copilot" / "hooks" / "memloft.json").exists() and not (home / ".claude").exists()


@pytest.mark.parametrize("lines", [("n",), ("",), ()])
def test_anything_but_a_yes_leaves_an_agent_off(
    home: Path,
    memory_repo: Path,
    lines: tuple[str, ...],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (home / ".copilot").mkdir()
    (home / ".copilot" / "copilot-instructions.md").write_bytes(b"be brief\n")
    answer(monkeypatch, *lines)
    assert main(["init", URL]) == 0
    assert QUESTION in capsys.readouterr().err
    assert 'agents = ["claude-code"]' in settings_file(home)
    assert "copilot" not in git_files(memory_repo) and not (home / ".copilot" / "hooks").exists()


@pytest.mark.parametrize("why", ["no terminal", "not used here", "quiet", "chosen", "instructions off"])
def test_setup_doesnt_ask_without_a_reason_to(
    home: Path, memory_repo: Path, why: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    if why != "no terminal":  # pytest has none
        answer(monkeypatch, "y")
    if why != "not used here":
        (home / ".copilot").mkdir()
    if why == "chosen":
        write_config(home, '[sync]\nagents = ["claude-code"]\n')
    if why == "instructions off":
        write_config(home, "[sync]\ninstructions = false\n")
    assert main(["init", URL, *(["--quiet"] if why == "quiet" else [])]) == 0
    assert QUESTION not in capsys.readouterr().err
    assert settings_file(home).count('agents = ["claude-code"]') == 1
    assert not (home / ".copilot" / "hooks").exists()


def test_a_machine_that_is_set_up_already_isnt_asked(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", URL]) == 0
    (home / ".copilot").mkdir()
    answer(monkeypatch, "y")
    assert main(["init", URL]) == 1
    err = capsys.readouterr().err
    assert "already set up" in err and QUESTION not in err


def test_the_agents_can_be_named_instead_of_asked_about(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".copilot").mkdir()
    (home / ".claude").mkdir()
    (home / ".claude" / "CLAUDE.md").write_bytes(b"be kind\n")
    answer(monkeypatch)
    monkeypatch.setenv("COPILOT_HOME", str(home / "elsewhere"))
    assert main(["init", URL, "--agents", "copilot-cli"]) == 0
    err = capsys.readouterr().err
    assert QUESTION not in err and "COPILOT_HOME tells Copilot CLI" in err  # it counts once Copilot CLI is on
    assert 'agents = ["copilot-cli"]' in settings_file(home)
    assert "CLAUDE.md" not in git_files(memory_repo)


@pytest.mark.parametrize("names", ["codex", "claude-code,codex", ""])
def test_naming_an_agent_memloft_doesnt_know_is_an_error(
    home: Path, names: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["init", URL, "--agents", names])
    assert stopped.value.code == 2
    assert "memloft knows claude-code, copilot-cli" in capsys.readouterr().err


def test_naming_other_agents_than_the_settings_changes_nothing(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", "claude-code")
    assert main(["init", URL, "--agents", "claude-code, copilot-cli"]) == 1
    assert "MEMLOFT_SYNC_AGENTS names other agents than --agents" in capsys.readouterr().err
    monkeypatch.delenv("MEMLOFT_SYNC_AGENTS")
    write_config(home, '[sync]\nagents = ["claude-code"]\n')
    assert main(["init", URL, "--agents", "copilot-cli"]) == 1
    assert "names other agents: change sync.agents there" in capsys.readouterr().err
    assert not (home / ".memloft" / "repo").exists()


SHARE = "Share your skills between them? [y/N] "


@pytest.mark.parametrize(("line", "saved"), [("y", 'across_agents = ["skills"]'), ("", "across_agents = []")])
def test_setup_asks_whether_two_agents_share_skills_and_saves_the_answer(
    home: Path,
    memory_repo: Path,
    line: str,
    saved: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (home / ".copilot").mkdir()
    skill = home / ".claude" / "skills" / "release" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"tag it\n")
    answer(monkeypatch, "y", line)
    assert main(["init", URL]) == 0
    err = capsys.readouterr().err
    assert err.index(QUESTION) < err.index("the same for Claude Code and Copilot CLI") < err.index(SHARE)
    assert "Other tools put skills in ~/.agents/skills too" in err and "look through that folder first" in err
    assert saved in settings_file(home)
    assert (home / ".agents" / "skills" / "release" / "SKILL.md").exists() == (line == "y")


@pytest.mark.parametrize("why", ["one agent", "only copilot", "not used here", "chosen", "instructions off", "quiet"])
def test_setup_doesnt_ask_about_sharing_without_a_reason_to(
    home: Path, memory_repo: Path, why: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    answer(monkeypatch, "y")
    if why != "not used here":
        (home / ".copilot").mkdir()
    if why == "chosen":
        write_config(home, "[sync]\nacross_agents = []\n")
    if why == "instructions off":
        write_config(home, "[sync]\ninstructions = false\n")
    names = {"one agent": "claude-code", "only copilot": "copilot-cli"}.get(why, "claude-code,copilot-cli")
    assert main(["init", URL, "--agents", names, *(["--quiet"] if why == "quiet" else [])]) == 0
    assert SHARE not in capsys.readouterr().err
    assert settings_file(home).count("across_agents = []") == 1


JOIN_SHARE = "Share your skills on this machine too? [y/N] "


def set_up_first(home: Path, monkeypatch: pytest.MonkeyPatch, *options: str) -> Path:
    """The first machine, with a skill of Claude Code's, set up with these options. Returns the second one's home."""
    first = use_home(home / "first", monkeypatch)
    skill = first / ".claude" / "skills" / "release" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_bytes(b"tag it\n")
    monkeypatch.setenv("MEMLOFT_MACHINE_NAME", "first")
    assert main(["init", URL, "--no-hooks", *options]) == 0
    second = use_home(home / "second", monkeypatch)
    (second / ".claude").mkdir()
    monkeypatch.setenv("MEMLOFT_MACHINE_NAME", "second")
    return second


@pytest.mark.parametrize(("line", "shared"), [("y", True), ("", False)])
def test_join_asks_to_share_where_other_machines_do(
    home: Path,
    memory_repo: Path,
    line: str,
    shared: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    second = set_up_first(home, monkeypatch, "--across-agents", "skills")
    capsys.readouterr()
    answer(monkeypatch, line)
    assert main(["join", URL, "--no-hooks"]) == 0  # with Claude Code alone
    err = capsys.readouterr().err
    assert "Your other machines keep your skills the same" in err and JOIN_SHARE in err
    assert ('across_agents = ["skills"]' if shared else "across_agents = []") in settings_file(second)
    assert (second / ".claude" / "skills" / "release" / "SKILL.md").exists() == shared
    assert (second / ".agents" / "skills" / "release" / "SKILL.md").exists() == shared


@pytest.mark.parametrize("why", ["nobody shares", "named", "quiet"])
def test_join_doesnt_ask_to_share_without_a_reason_to(
    home: Path, memory_repo: Path, why: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    second = set_up_first(home, monkeypatch, *([] if why == "nobody shares" else ["--across-agents", "skills"]))
    answer(monkeypatch, "y")
    options = {"named": ["--across-agents", "none"], "quiet": ["--quiet"]}.get(why, [])
    assert main(["join", URL, "--no-hooks", *options]) == 0
    assert JOIN_SHARE not in capsys.readouterr().err
    assert "across_agents = []" in settings_file(second)


def test_stopping_at_the_question_changes_nothing(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    second = set_up_first(home, monkeypatch, "--across-agents", "skills")
    answer(monkeypatch)
    monkeypatch.setattr(cli, "says_yes", lambda question: (_ for _ in ()).throw(KeyboardInterrupt))
    assert main(["join", URL, "--no-hooks"]) == cli.STOPPED
    assert [path.name for path in (second / ".memloft").iterdir()] == ["logs"]


def test_sharing_can_be_chosen_without_a_question_and_with_one_agent(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    put_skill = home / ".agents" / "skills" / "release" / "SKILL.md"
    put_skill.parent.mkdir(parents=True)
    put_skill.write_bytes(b"tag it\n")
    answer(monkeypatch)
    assert main(["init", URL, "--across-agents", "skills"]) == 0
    assert SHARE not in capsys.readouterr().err
    assert 'across_agents = ["skills"]' in settings_file(home)
    assert (home / ".claude" / "skills" / "release" / "SKILL.md").read_bytes() == b"tag it\n"


def test_a_setting_that_says_otherwise_about_sharing_changes_nothing(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMLOFT_SYNC_ACROSS_AGENTS", "rules")
    assert main(["init", URL, "--across-agents", "skills"]) == 1
    assert "MEMLOFT_SYNC_ACROSS_AGENTS says otherwise than --across-agents" in capsys.readouterr().err
    monkeypatch.setenv("MEMLOFT_SYNC_ACROSS_AGENTS", "skills")
    assert main(["init", URL, "--across-agents", "none"]) == 1
    assert "says otherwise than --across-agents" in capsys.readouterr().err
    monkeypatch.delenv("MEMLOFT_SYNC_ACROSS_AGENTS")
    write_config(home, "[sync]\nacross_agents = []\n")
    (home / ".copilot").mkdir()
    answer(monkeypatch, "y")
    assert main(["init", URL, "--across-agents", "skills"]) == 1
    err = capsys.readouterr().err
    # Before any question: the answer would be for nothing
    assert "change sync.across_agents there" in err and QUESTION not in err
    assert not (home / ".memloft" / "repo").exists()


def test_sharing_can_be_turned_down_without_a_question(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (home / ".copilot").mkdir()
    answer(monkeypatch)
    assert main(["init", URL, "--agents", "claude-code,copilot-cli", "--across-agents", "none"]) == 0
    assert SHARE not in capsys.readouterr().err
    assert "across_agents = []" in settings_file(home)


@pytest.mark.parametrize("what", ["rules", "", "Skills"])
def test_across_agents_takes_skills_or_none(home: Path, what: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["init", URL, "--across-agents", what])
    assert stopped.value.code == 2
    assert "memloft can share skills: write skills, or none" in capsys.readouterr().err


def test_the_agents_named_in_the_file_are_checked_before_any_question(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_config(home, '[sync]\nagents = ["claude-code"]\n')
    (home / ".copilot").mkdir()
    answer(monkeypatch, "y")
    assert main(["init", URL, "--agents", "copilot-cli"]) == 1
    err = capsys.readouterr().err
    assert "names other agents: change sync.agents there" in err and SHARE not in err


def test_hooks_run_lists_its_agent_option(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["hooks", "run", "--help"]) == 0  # an agent can take any other code as an order to block
    assert "--agent NAME" in capsys.readouterr().out


def test_status_says_whether_copilot_cli_is_synced(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def said() -> list[str]:
        assert main(["status"]) == 0
        return [line for line in capsys.readouterr().out.splitlines() if "copilot" in line]

    assert said() == []  # it isn't used here, so there is nothing to say
    (home / ".copilot").mkdir()
    assert said() == ["Off, since sync.agents doesn't name it: copilot-cli. memloft leaves its files alone."]
    write_config(home, '[sync]\nagents = ["claude-code", "copilot-cli"]\n')
    assert said() == []
    (home / ".copilot").rmdir()
    assert said() == ["On, but not used on this machine: copilot-cli. Its files sync once ~/.copilot is there."]


def test_a_moved_copilot_folder_is_a_warning_once_it_is_on(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("COPILOT_HOME", str(home / "elsewhere"))
    assert main(["status"]) == 0
    assert capsys.readouterr().err == ""
    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", "copilot-cli")
    assert main(["status"]) == 0
    assert "COPILOT_HOME tells Copilot CLI to keep its files in" in capsys.readouterr().err
    monkeypatch.setenv("COPILOT_HOME", str(home / ".copilot"))
    assert main(["status"]) == 0
    assert capsys.readouterr().err == ""


def test_copilot_clis_files_sync_from_claude_codes_hooks_without_telling_claude(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_config(home, '[sync]\nagents = ["claude-code", "copilot-cli"]\n')
    (home / ".copilot").mkdir()
    assert main(["init", URL]) == 0
    assert run_hook("Stop", monkeypatch, home) == 0
    (home / ".copilot" / "copilot-instructions.md").write_bytes(b"be brief\n")
    assert run_hook("Stop", monkeypatch, home) == 0
    show = ["git", "-C", str(memory_repo), "show", "HEAD:copilot-cli/home/copilot-instructions.md"]
    assert subprocess.run(show, capture_output=True).stdout == b"be brief\n"
    (home / ".copilot" / "copilot-instructions.md").unlink()
    (home / ".copilot" / ".memloft-synced").unlink()
    capsys.readouterr()
    assert run_hook("SessionStart", monkeypatch, home) == 0
    assert (home / ".copilot" / "copilot-instructions.md").read_bytes() == b"be brief\n"
    assert capsys.readouterr() == ("", "")


def test_the_hooks_of_an_agent_that_is_off_do_nothing_and_miss_nothing(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def in_repo() -> bytes:
        show = ["git", "-C", str(memory_repo), "grep", "-h", "use", "HEAD"]
        return subprocess.run(show, capture_output=True).stdout.strip()

    add_checkout(home, "app", {"build.md": "use make"})
    assert main(["init", URL]) == 0
    assert run_hook("Stop", monkeypatch, home) == 0
    (memory(home, "app") / "build.md").write_text("use ninja")
    capsys.readouterr()
    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", "none")
    for event in ("SessionStart", "Stop"):
        assert run_hook(event, monkeypatch, home) == 0
        assert capsys.readouterr() == ("", "")
    assert in_repo() == b"use make"
    assert main(["hooks", "status"]) == 0
    assert "Automatic sync is off" in (out := capsys.readouterr().out) and "hooks are still in" in out
    assert main(["hooks", "status", "--json"]) == 0
    assert [agent["installed"] for agent in json.loads(capsys.readouterr().out)["agents"]] == [True, False]

    monkeypatch.delenv("MEMLOFT_SYNC_AGENTS")
    assert run_hook("Stop", monkeypatch, home) == 0
    assert in_repo() == b"use ninja"

    monkeypatch.setenv("MEMLOFT_SYNC_AGENTS", "none")
    assert main(["hooks", "remove"]) == 0
    assert "memloft" not in (home / ".claude" / "settings.json").read_text()
    capsys.readouterr()
    assert main(["hooks", "status"]) == 0
    assert capsys.readouterr().out == "Automatic sync is off: sync.agents doesn't name claude-code.\n"


def consolidate_gives(monkeypatch: pytest.MonkeyPatch, done: Done) -> None:
    def run(
        *_: object,
        starting: Callable[[list[Task]], None],
        keeping: Callable[[list[str]], None],
        **__: object,
    ) -> Done:
        if done.tasks:
            starting([Task("github.com/you/app"), Task("")])
            keeping(["claude-code/home/CLAUDE.md"])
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
    home: Path,
    memory_repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    done: Done,
    says: str,
) -> None:
    main(["init", URL])
    capsys.readouterr()
    consolidate_gives(monkeypatch, done)
    assert main(["consolidate"]) == 0
    out = capsys.readouterr().out
    assert says in out
    assert ("Asking Claude Code about github.com/you/app, your CLAUDE.md and rules." in out) == bool(done.tasks)
    assert ("left claude-code/home/CLAUDE.md as it is, so it stays" in out) == bool(done.tasks)
    assert main(["consolidate", "--quiet"]) == 0
    assert capsys.readouterr() == ("", "")


# Both are on after a yes to the question of init and join, also for somebody who doesn't have Claude Code
@pytest.mark.parametrize("on", ["copilot-cli", "claude-code,copilot-cli"])
def test_consolidate_asks_copilot_cli_if_claude_code_isnt_there_or_it_is_named(
    home: Path, memory_repo: Path, on: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("memloft.this_machine.which", lambda command: command if command == "copilot" else None)
    for machine in ("first", "second"):
        use_home(home / machine, monkeypatch)
        (home / machine / ".copilot").mkdir(parents=True)
        (home / machine / ".copilot" / "copilot-instructions.md").write_text(f"Use {machine}.", encoding="utf-8")
        command = "init" if machine == "first" else "join"
        assert main([command, URL, "--no-hooks", "--agents", on]) == (0 if command == "init" else 3)
    asked: list[str] = []

    def answers(name: str) -> Callable[..., object]:
        def ask(*_: object) -> object:
            asked.append(name)
            return {"changes": []}

        return ask

    for module in ("claude_code", "copilot_cli"):
        monkeypatch.setattr(f"memloft.{module}.find", lambda: "command")
        monkeypatch.setattr(f"memloft.{module}.ask", answers(module))
    monkeypatch.setattr("memloft.github.open_pull_requests", lambda _: {})
    capsys.readouterr()
    assert main(["consolidate"]) == 0
    out = capsys.readouterr().out
    assert "Asking Copilot CLI about your instructions for Copilot CLI." in out
    assert "Copilot CLI had no changes to propose." in out
    monkeypatch.setenv("MEMLOFT_CONSOLIDATE_AGENT", "claude-code")
    assert main(["consolidate"]) == 0
    assert "Asking Claude Code about" in capsys.readouterr().out
    assert asked == ["copilot_cli", "claude_code"]
    monkeypatch.setenv("MEMLOFT_CONSOLIDATE_AGENT", "codex")
    assert main(["consolidate"]) == 1
    assert "consolidate.agent names 'codex'" in capsys.readouterr().err


def test_consolidate_names_a_project_it_got_no_answer_for(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main(["init", URL])
    capsys.readouterr()
    consolidate_gives(monkeypatch, Done("link", 2, Proposals(failed={"github.com/you/app": "too long"})))
    assert main(["consolidate"]) == 0
    assert capsys.readouterr().err == "memloft: warning: nothing proposed for github.com/you/app: too long\n"


def test_a_conflict_is_consolidated_merged_and_gone_from_the_machine(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "use make"})
    add_checkout(home, "app2", {"build.md": "use ninja"})
    assert main(["init", URL]) == 3
    (second,) = memory(home, "app").glob("build.conflict-*.md")
    folder = "claude-code/repos/github.com/you/app/memory"
    changes = [
        {"path": f"{folder}/build.md", "content": "use ninja, not make", "reason": "Ninja is newer."},
        {"path": f"{folder}/{second.name}", "content": None, "reason": "Merged."},
        {"path": CLAUDE_MD, "content": "Be brief.", "reason": "It holds everywhere."},
    ]
    pushed: list[str] = []

    def create(_: str, branch: str, *__: str) -> str:
        pushed.append(branch)
        return "https://example.com/pull/1"

    monkeypatch.setattr("memloft.claude_code.find", lambda: "claude")
    monkeypatch.setattr("memloft.claude_code.ask", lambda *_: {"changes": changes})
    monkeypatch.setattr("memloft.github.open_pull_requests", lambda _: {})
    monkeypatch.setattr("memloft.github.create", create)
    assert main(["consolidate"]) == 0
    assert main(["sync"]) == 3  # until the user merges it, nothing changes
    (branch,) = pushed
    main_branch = ["git", f"--git-dir={memory_repo}", "symbolic-ref", "HEAD"]
    head = subprocess.run(main_branch, check=True, capture_output=True, text=True).stdout.strip()
    subprocess.run(["git", f"--git-dir={memory_repo}", "update-ref", head, f"refs/heads/{branch}"], check=True)
    assert main(["sync"]) == 0
    for checkout in ("app", "app2"):
        assert (memory(home, checkout) / "build.md").read_bytes() == b"use ninja, not make\n"
        assert not (memory(home, checkout) / second.name).exists()
    assert (home / ".claude" / "CLAUDE.md").read_bytes() == b"Be brief.\n"


def test_notes_in_the_cloud_are_left_alone_with_a_warning_until_they_are_back(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    first, second = home / "first", home / "second"
    for machine, command in ((first, "init"), (second, "join")):
        use_home(machine, monkeypatch)
        add_checkout(machine, "app", {"build.md": "old", "gone.md": "old"} if machine == first else {})
        assert main([command, URL, "--no-hooks"]) == 0

    # Claude Code moves the first machine's notes to the account, and the second machine changes one
    use_home(first, monkeypatch)
    folder, aside = memory(first, "app").parent.name, first / "aside"
    put_record(first / ".claude", folder, 1, "moved")
    memory(first, "app").rename(aside)
    use_home(second, monkeypatch)
    (memory(second, "app") / "test.md").write_text("new")
    assert main(["sync"]) == 0

    use_home(first, monkeypatch)
    (first / "app" / "CLAUDE.local.md").write_text("mine")
    capsys.readouterr()
    for arguments in (["diff"], ["sync"], ["sync", "--quiet"], ["status"], ["status", "--quiet"]):
        assert main(arguments) == 0
        out, err = capsys.readouterr()
        assert "memory/" not in out
        assert err.startswith("memloft: warning: notes not synced: ") and err.count("\n") == 1
        assert "github.com/you/app" in err and "/memory" in err
    assert not memory(first, "app").exists()
    assert main(["status", "--json"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert (status["projects"], status["waiting"]) == ([], [])
    assert status["skipped"] == [{"folder": folder, "reason": "cloud-memory"}]
    assert run_hook("SessionStart", monkeypatch, first) == 0
    assert "memloft: notes not synced: " in json.loads(capsys.readouterr().out)["systemMessage"]
    assert run_hook("Stop", monkeypatch, first) == 0
    assert capsys.readouterr() == ("", "")

    # The rest of the project synced, and the second machine still has every note
    use_home(second, monkeypatch)
    assert main(["sync"]) == 0
    assert (second / "app" / "CLAUDE.local.md").read_text() == "mine"
    assert {path.name for path in memory(second, "app").glob("*.md")} == {"build.md", "gone.md", "test.md", "MEMORY.md"}

    # Back, with what changed in the account
    use_home(first, monkeypatch)
    aside.rename(memory(first, "app"))
    (memory(first, "app") / "build.md").write_text("from the account")
    (memory(first, "app") / "gone.md").unlink()
    put_record(first / ".claude", folder, 2, "restored")
    capsys.readouterr()
    assert main(["sync"]) == 0
    assert capsys.readouterr().err == ""
    use_home(second, monkeypatch)
    assert main(["sync"]) == 0
    for machine in (first, second):
        notes = {path.name: path.read_text() for path in memory(machine, "app").glob("*.md")}
        del notes["MEMORY.md"]
        assert notes == {"build.md": "from the account", "test.md": "new"}


def test_a_command_that_passes_leaves_a_log_of_what_it_did(
    home: Path, memory_repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", URL, "--no-hooks"]) == 0
    assert capsys.readouterr().err == ""  # only a command that failed names its log
    (path,) = logs(home, "init")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert f" INFO memloft {__version__}, Python 3." in lines[0] and lines[0].endswith(
        f": memloft init {URL} --no-hooks"
    )
    assert any(
        " DEBUG ran git -C " in line and " push --quiet " in line and ": exit 0 after " in line for line in lines
    )
    assert any(line.endswith(f" INFO Set up the memory repo {URL} with 0 notes from 0 projects.") for line in lines)
    assert lines[-1].endswith(" INFO exit 0")
    if os.name != "nt":
        assert (Home(home).root.stat().st_mode & 0o777, path.parent.stat().st_mode & 0o777) == (0o700, 0o700)


def test_a_command_that_fails_says_where_its_log_is(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    write_config(home, "[repo")
    assert main(["status", "--quiet"]) == 1
    (path,) = logs(home)
    error, where = capsys.readouterr().err.splitlines()
    assert error.startswith("memloft: error: ") and where == f"memloft: the log is {path}"
    assert f" INFO {error}\n" in path.read_text(encoding="utf-8")


def test_an_error_nobody_expected_leaves_its_traceback_in_the_log(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "run", bug)
    assert main(["config"]) == 1
    assert capsys.readouterr().err == error(home, "KeyError: 'gone'")
    assert "Traceback (most recent call last)" in log_text(home) and "KeyError: 'gone'" in log_text(home)


def test_memloft_works_without_a_log_when_it_cant_be_written(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    write_config(home, "")
    Home(home).logs.write_text("a file, not a folder")
    assert main(["config"]) == 0
    assert capsys.readouterr().err.startswith("memloft: warning: can't write a log to ")
    assert run_hook("Stop", monkeypatch, home) == 0
    assert capsys.readouterr() == ("", "")
    monkeypatch.setattr(cli, "run", bug)
    assert main(["config"]) == 1
    err = capsys.readouterr().err  # nowhere else for the traceback
    assert "Traceback (most recent call last)" in err and "the log is" not in err


@pytest.mark.parametrize(("command", "keep"), [("status", KEEP), (HOOK, KEEP_HOOKS)])
def test_only_the_newest_logs_of_each_command_are_kept(
    home: Path, command: str, keep: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = Home(home).logs
    folder.mkdir(parents=True)
    old = [folder / f"20260101-{number:06}-{command}-1.log" for number in range(keep + 5)]
    others = [
        folder / name for name in ("20250101-000000-hooks-status-1.log", "20250101-000000-sync-1.log", "mine.log")
    ]
    for path in (*old, *others):
        path.touch()
    if command == HOOK:
        run_hook("Stop", monkeypatch, home)
    else:
        main([command])
    kept = logs(home, command)
    assert len(kept) == keep and kept[:-1] == old[-(keep - 1) :]
    assert all(path.exists() for path in others)


def test_a_log_isnt_deleted_when_the_clock_went_back(home: Path) -> None:
    folder = Home(home).logs
    folder.mkdir(parents=True)
    for number in range(KEEP):
        (folder / f"20990101-{number:06}-config-1.log").touch()
    assert main(["config"]) == 0
    assert len(logs(home)) == KEEP and logs(home)[0].read_text(encoding="utf-8").endswith(" INFO exit 0\n")


def test_the_trace_is_the_logs_lines_on_standard_error(
    home: Path, memory_repo: Path, slow: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["init", URL]) == 0
    capsys.readouterr()
    for command in (["--verbose", "sync"], ["sync", "--verbose"]):
        assert main(command) == 0
        out, err = capsys.readouterr()
        assert out == "Nothing to sync.\n" and "Nothing to sync." not in err  # it is on the screen already
        assert " DEBUG ran git " in err and err.endswith(" INFO exit 0\n")
    monkeypatch.setenv("MEMLOFT_DEBUG", "1")
    assert main(["status", "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out) and " INFO exit 0" in err and "MEMLOFT_DEBUG" not in err
    assert run_hook("SessionStart", monkeypatch, home) == 0
    out, err = capsys.readouterr()
    assert out == "" and " INFO SessionStart, from Claude Code\n" in err and " fetch --quiet " in err
    terminal = Terminal()
    with monkeypatch.context() as patch:
        patch.setattr("sys.stderr", terminal)
        assert main(["sync"]) == 0
    assert terminal.steps() == []  # the line that shows progress would mix with it
    monkeypatch.setenv("MEMLOFT_DEBUG", "0")
    assert main(["sync"]) == 0
    assert capsys.readouterr().err == ""


def test_a_hook_that_fails_leaves_a_log_and_prints_nothing_new(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    add_checkout(home, "app", {"build.md": "use make"})
    assert main(["init", URL]) == 0
    memory_repo.rename(home / "away.git")
    (memory(home, "app") / "build.md").write_text("use ninja")
    capsys.readouterr()
    assert run_hook("Stop", monkeypatch, home) == 0
    out, err = capsys.readouterr()
    assert "the sync failed" in json.loads(out)["systemMessage"] and err == ""
    assert run_hook("Stop", monkeypatch, home) == 0
    assert capsys.readouterr() == ("", "")  # said already, and logged again
    text = log_text(home, HOOK)
    assert text.count(" WARNING the sync failed: git fetch failed: ") == 2
    assert " fetch --quiet --prune origin: exit 128 after " in text and text.endswith(" INFO exit 0\n")


@pytest.mark.parametrize("data", [b"nonsense", b'{"hook_event_name": "Stop", "cwd": "."}'])
def test_a_hook_that_nobody_expected_to_fail_leaves_its_traceback(
    home: Path, data: bytes, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("memloft.hook_events.handle", bug)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(data)))
    assert main(["hooks", "run"]) == 0
    assert capsys.readouterr().err == ""
    assert " ERROR the hook failed\nTraceback" in log_text(home, HOOK) and "nonsense" not in log_text(home)


def says_nothing(*_: object) -> int:
    raise TimeoutError


def test_a_hook_names_an_error_that_has_no_text(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("memloft.hook_events.handle", says_nothing)
    assert run_hook("Stop", monkeypatch, home) == 0
    assert json.loads(capsys.readouterr().out) == {"systemMessage": "memloft: TimeoutError"}


def test_a_command_names_an_error_that_has_no_text(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "run", says_nothing)
    assert main(["config"]) == 1
    assert capsys.readouterr().err == error(home, "TimeoutError")


def test_hooks_at_the_same_time_each_leave_a_whole_log(home: Path, memory_repo: Path) -> None:
    add_checkout(home, "app", {"build.md": "use make"})
    assert main(["init", URL]) == 0
    event = json.dumps({"hook_event_name": "SessionStart", "session_id": "one", "cwd": str(home / "app")}).encode()
    # Its sync fails, since this memloft does look whether the repo is private. That is after it merged
    hooks = [
        subprocess.Popen(
            [sys.executable, "-m", "memloft", "hooks", "run"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
        )
        for _ in range(3)
    ]
    for hook in hooks:
        assert hook.stdin
        hook.stdin.write(event)
        hook.stdin.close()
    for hook in hooks:
        assert hook.stdout
        hook.stdout.read()
        hook.stdout.close()
        assert hook.wait() == 0
    found = logs(home, HOOK)
    assert len(found) == 3
    for path in found:
        lines = path.read_text(encoding="utf-8").splitlines()
        assert lines[0].endswith(": memloft hooks run") and lines[-1].endswith(" INFO exit 0")
        assert sum(": memloft hooks run" in line for line in lines) == 1
        assert any(" fetch --quiet --prune origin: exit 0 after " in line for line in lines)


SECRET = "made-up-5ecret"


@pytest.mark.parametrize(
    "url",
    [
        f"https://{SECRET}@example.com/m.git",
        f"https://you:{SECRET}@example.com/m.git",
        f"https://example.com/m.git?token={SECRET}",
        f"http://example.com/it's/{SECRET}",
        f"you:{SECRET}@example.com:you/m.git",
        f"[you:{SECRET}@example.com:22]:you/m.git",
    ],
)
def test_a_url_that_is_refused_isnt_in_the_log(
    home: Path, url: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEMLOFT_DEBUG", "1")
    assert main(["init", url]) == 1
    assert ": memloft init '***'\n" in log_text(home)
    assert SECRET not in log_text(home) + "".join(capsys.readouterr())


def test_what_is_in_the_environment_isnt_in_the_log(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MADE_UP", SECRET)
    monkeypatch.setenv("MEMLOFT_MACHINE_NAME", SECRET)
    assert main(["init", URL]) == 0
    assert run_hook("SessionStart", monkeypatch, home) == 0
    for command in (["config"], ["config", "--json"]):
        capsys.readouterr()
        assert main(command) == 0
        assert SECRET in capsys.readouterr().out
    assert SECRET not in log_text(home)


def test_a_notes_text_is_never_in_the_log(
    home: Path, memory_repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Through a sync, a conflict, a diff, the hooks and a consolidation, one that works and three that don't."""
    monkeypatch.setenv("MEMLOFT_DEBUG", "1")
    mine, theirs = "The red key\nopens the build.", "The blue key\nopens the build."
    for folder, note, command, code in (("first", mine, "init", 0), ("second", theirs, "join", 3)):
        machine = use_home(home / folder, monkeypatch)
        add_checkout(machine, "app", {"build.md": note})
        (machine / ".claude" / "CLAUDE.md").write_text(f"{note} Always.")
        assert main([command, URL]) == code
    second = home / "second"
    (memory(second, "app") / "door.md").write_text("The red key opens the door.")
    capsys.readouterr()
    assert main(["diff"]) == 3
    out, traced = capsys.readouterr()
    assert "red key" in out
    assert run_hook("Stop", monkeypatch, second) == 0
    assert run_hook("SessionStart", monkeypatch, second) == 0
    assert main(["status"]) == 3

    folder = "claude-code/repos/github.com/you/app/memory"
    change = {"path": f"{folder}/door.md", "content": "The red key opens every door.", "reason": "The red key does."}
    monkeypatch.setattr("memloft.github.open_pull_requests", lambda _: {})
    monkeypatch.setattr("memloft.github.create", lambda *_: "https://example.com/pull/1")
    failed = {"is_error": False, "result": f"I think that {mine}"}
    works = {"is_error": False, "structured_output": {"changes": [change]}}
    refused = {"is_error": False, "structured_output": {"changes": [change | {"path": "elsewhere.md"}]}}
    for number, (answer, code) in enumerate(((failed, 1), ("The red key", 1), (refused, 1), (works, 0))):
        (home / str(number)).mkdir()
        command = fake(home / str(number), json.dumps(answer))
        monkeypatch.setattr("memloft.claude_code.find", lambda command=command: command)
        assert main(["consolidate"]) == code
    traced += capsys.readouterr().err
    text = log_text(home / "first") + log_text(second)
    assert "memory/door.md" in text and "Claude Code failed: ***" in text
    for word in ("red key", "blue key"):
        assert word not in text

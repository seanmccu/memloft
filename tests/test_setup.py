"""init and join with real git: each machine is a home folder, and the memory repo a bare repo on this disk."""

import json
import subprocess
from pathlib import Path

import pytest

from memloft import setup, working_copy
from memloft.git import GitError
from memloft.home import Home
from memloft.notes import Notes
from memloft.settings import SettingsError
from memloft.setup import SetupError

URL = "https://example.com/you/memories.git"
NOTE = "claude-code/repos/github.com/you/app/memory/build.md"
NOTES = Notes({NOTE: b"line\r\nline\n\xff"}, ())


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty memory repo. git reaches it at URL, with settings a user could have that would get in memloft's way: no
    name or email, line endings changed, every note ignored, commits signed. And it runs as if from a git hook."""
    bare = tmp_path / "remote.git"
    ignore = tmp_path / "ignore"
    ignore.write_text("*.md\n")
    config = tmp_path / "gitconfig"
    config.write_text(
        f'[url "{bare.as_posix()}"]\n\tinsteadOf = {URL}\n'
        f"[core]\n\tautocrlf = true\n\texcludesFile = {ignore.as_posix()}\n"
        "[commit]\n\tgpgSign = true\n[gpg]\n\tprogram = no-such-program\n[user]\n\tuseConfigOnly = true\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=trunk", str(bare)], check=True)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "elsewhere" / "index"))
    return bare


def machine(tmp_path: Path, name: str) -> Home:
    (tmp_path / name).mkdir(exist_ok=True)
    return Home(tmp_path / name)


def private(_: str) -> str | None:
    return None


def public(_: str) -> str | None:
    return "it is public"


def init(home: Home, notes: Notes = NOTES, check: setup.PrivacyCheck = private) -> Notes:
    return setup.init(home, URL, home.config, machine="laptop-7", why_not_private=check, gather=lambda: notes)


def join(home: Home, check: setup.PrivacyCheck = private) -> None:
    setup.join(home, URL, home.config, why_not_private=check)


def in_remote(remote: Path, *arguments: str) -> bytes:
    return subprocess.run(["git", f"--git-dir={remote}", *arguments], check=True, capture_output=True).stdout


def commits(remote: Path) -> int:
    return len(in_remote(remote, "log", "--all", "--format=%h").split())


def seed(tmp_path: Path, files: dict[str, bytes]) -> None:
    """Put files in the memory repo without memloft's layout."""
    other = working_copy.WorkingCopy(tmp_path / "seed")
    other.clone(URL)
    other.commit(files, "Seed", "someone")
    other.push(private)


def test_init_then_join_leave_both_machines_with_the_same_repo(remote: Path, tmp_path: Path) -> None:
    first, second = machine(tmp_path, "first"), machine(tmp_path, "second")
    assert init(first) == NOTES
    join(second)
    for home in (first, second):
        assert (home.repo / NOTE).read_bytes() == NOTES.files[NOTE]
        assert json.loads((home.repo / "memloft.json").read_bytes()) == {"layout": 1}
        assert home.config.read_text() == f'[repo]\nurl = "{URL}"\n'
        assert sorted(path.name for path in home.root.iterdir()) == ["config.toml", "repo"]
        assert working_copy.git(home.repo, "status", "--porcelain") == ""
    assert in_remote(remote, "show", f"trunk:{NOTE}") == NOTES.files[NOTE]
    assert in_remote(remote, "log", "--format=%an <%ae>").strip() == b"laptop-7 <memloft@localhost>"


def test_setting_up_forgets_the_last_sync_of_an_earlier_setup(remote: Path, tmp_path: Path) -> None:
    init(machine(tmp_path, "laptop"))
    desktop = machine(tmp_path, "desktop")
    desktop.root.mkdir()
    desktop.manifest.write_text("{}")
    join(desktop)
    assert not desktop.manifest.exists()


def test_init_with_no_notes_still_sets_up_the_repo(remote: Path, tmp_path: Path) -> None:
    init(machine(tmp_path, "first"), Notes({}, ()))
    join(machine(tmp_path, "second"))


def test_init_keeps_what_the_repo_already_holds(remote: Path, tmp_path: Path) -> None:
    seed(tmp_path, {"README.md": b"mine\r\n"})
    init(machine(tmp_path, "first"))
    assert in_remote(remote, "show", "trunk:README.md").startswith(b"mine")
    assert commits(remote) == 2


@pytest.mark.parametrize("command", [init, join])
def test_a_public_repo_is_refused_before_anything_changes(remote: Path, tmp_path: Path, command: object) -> None:
    home = machine(tmp_path, "first")
    with pytest.raises(SetupError, match="it is public"):
        init(home, check=public) if command is init else join(home, check=public)
    assert list(home.user.iterdir()) == []
    assert commits(remote) == 0


def test_the_push_checks_again_and_asks_about_the_url_git_uses(remote: Path, tmp_path: Path) -> None:
    home = machine(tmp_path, "first")
    asked: list[str] = []

    def made_public_meanwhile(url: str) -> str | None:
        asked.append(url)
        return "it is public" if len(asked) > 1 else None

    with pytest.raises(GitError, match="it is public"):
        init(home, check=made_public_meanwhile)
    assert asked == [remote.as_posix()] * 2
    assert commits(remote) == 0
    assert not home.repo.exists() and not home.config.exists()


def test_every_url_a_push_goes_to_is_checked(remote: Path, tmp_path: Path) -> None:
    init(machine(tmp_path, "first"))
    copy = working_copy.WorkingCopy(machine(tmp_path, "first").repo)
    for url in ("https://one.example/m", "https://two.example/m"):
        working_copy.git(copy.path, "remote", "set-url", "--push", "--add", "origin", url)
    with pytest.raises(GitError, match="two is public"):
        copy.push(lambda url: "two is public" if "two" in url else None)


def test_a_machine_is_set_up_only_once(remote: Path, tmp_path: Path) -> None:
    home = machine(tmp_path, "first")
    init(home)
    for again in (init, join):
        with pytest.raises(SetupError, match="already set up, with https://example.com"):
            again(home)


def test_init_refuses_a_repo_another_machine_set_up(remote: Path, tmp_path: Path) -> None:
    init(machine(tmp_path, "first"))
    second = machine(tmp_path, "second")
    with pytest.raises(SetupError, match="memloft join"):
        init(second)
    assert list(second.root.iterdir()) == []
    join(second)


def test_join_refuses_a_repo_that_isnt_set_up(remote: Path, tmp_path: Path) -> None:
    home = machine(tmp_path, "first")
    with pytest.raises(SetupError, match="memloft init"):
        join(home)
    assert list(home.root.iterdir()) == []
    init(home)


@pytest.mark.parametrize(
    ("files", "problem"),
    [
        ({"memloft.json": b'{"layout": 2}'}, "update memloft"),
        ({"memloft.json": b"[]"}, "isn't one memloft wrote"),
        ({"claude-code/mine.md": b"mine"}, "memloft didn't make it"),
    ],
)
def test_a_layout_memloft_doesnt_know_is_refused(
    remote: Path, tmp_path: Path, files: dict[str, bytes], problem: str
) -> None:
    seed(tmp_path, files)
    for command in (init, join):
        with pytest.raises(GitError, match=problem):
            command(machine(tmp_path, "first"))
        assert list(machine(tmp_path, "first").root.iterdir()) == []
    assert commits(remote) == 1


def test_running_init_again_after_a_failed_push_finishes_the_job(
    remote: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = machine(tmp_path, "first")
    with monkeypatch.context() as broken:
        broken.setattr(working_copy.WorkingCopy, "push", fail)
        with pytest.raises(GitError, match="network"):
            init(home)
    init(home, Notes({**NOTES.files, f"{NOTE}x.md": b"written since"}, ()))
    assert commits(remote) == 1
    assert (home.repo / f"{NOTE}x.md").read_bytes() == b"written since"


def test_running_init_again_after_the_push_finishes_the_job(
    remote: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = machine(tmp_path, "first")
    with monkeypatch.context() as broken:
        broken.setattr(setup, "_finish", fail)
        with pytest.raises(GitError, match="network"):
            init(home)
    init(home)
    assert commits(remote) == 1
    assert home.repo.exists() and not home.repo_draft.exists()


def fail(*_: object) -> None:
    raise GitError("the network dropped")


def test_settings_that_name_another_repo_stop_it_first(remote: Path, tmp_path: Path) -> None:
    home = machine(tmp_path, "first")
    home.root.mkdir()
    home.config.write_text('[repo]\nurl = "git@example.com:you/other.git"\n')
    with pytest.raises(SettingsError, match="another memory repo"):
        init(home)
    assert commits(remote) == 0


def test_a_clone_that_fails_says_why(remote: Path, tmp_path: Path) -> None:
    home = machine(tmp_path, "first")
    remote.rename(tmp_path / "gone")
    with pytest.raises(GitError, match="git clone failed: .*remote.git"):
        join(home)
    assert not home.repo.exists()

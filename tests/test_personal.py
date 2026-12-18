"""Syncing a checkout's CLAUDE.local.md, with real git checkouts. How it merges is covered in test_sync.py."""

import itertools
import subprocess
from pathlib import Path

import pytest

from memloft import files
from memloft.manifest import Manifest, Pair
from memloft.personal import COMMITTED, LOCAL, Result, sync_checkouts
from memloft.versions import conflict_name

PROJECT = "github.com/you/app"
SETTINGS = ".claude/settings.local.json"


def git(folder: Path, *arguments: str) -> str:
    return subprocess.run(["git", "-C", str(folder), *arguments], check=True, capture_output=True, text=True).stdout


@pytest.fixture(autouse=True)
def only_the_tests_git_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))


class Machine:
    """One or more checkouts of a project, which sync with a working copy of the memory repo."""

    def __init__(self, root: Path, *names: str) -> None:
        self.repo = root.parent / "repo"
        self.checkouts = [root / name for name in names or ("app",)]
        self.manifest = Manifest("url")
        for checkout in self.checkouts:
            make_checkout(checkout)

    @property
    def app(self) -> Path:
        return self.checkouts[0]

    @property
    def stored(self) -> Path:
        return self.repo / "claude-code" / "repos" / PROJECT

    def sync(self) -> Result:
        paths = [str(checkout) for checkout in self.checkouts]
        self.manifest, result = sync_checkouts(self.repo, PROJECT, paths, self.manifest)
        return result


def make_checkout(path: Path) -> None:
    path.mkdir(parents=True)
    git(path, "init")


@pytest.fixture
def one(tmp_path: Path) -> Machine:
    return Machine(tmp_path / "one")


@pytest.fixture
def two(tmp_path: Path) -> Machine:
    return Machine(tmp_path / "two")


def put(checkout: Path, name: str, text: str) -> None:
    (checkout / name).parent.mkdir(exist_ok=True)
    (checkout / name).write_text(text, encoding="utf-8", newline="")


def personal(checkout: Path) -> dict[str, str]:
    files = [*checkout.glob("*.md"), *checkout.glob(".claude/*")]
    return {file.relative_to(checkout).as_posix(): file.read_text(encoding="utf-8") for file in files}


def test_a_projects_claude_local_md_reaches_its_checkout_on_another_machine(one: Machine, two: Machine) -> None:
    put(one.app, LOCAL, "mine")
    put(one.app, "README.md", "the project's")
    assert [(write.side, write.name) for write in one.sync().writes] == [("repo", LOCAL)]
    assert [path.name for path in one.stored.iterdir()] == [LOCAL]
    assert [(write.side, write.name) for write in two.sync().writes] == [("machine", LOCAL)]
    assert personal(two.app) == {LOCAL: "mine"}

    put(two.app, LOCAL, "changed")
    two.sync()
    one.sync()
    assert (one.app / LOCAL).read_text() == "changed"
    assert one.sync().writes == two.sync().writes == []


def test_settings_files_in_a_checkout_are_left_alone(one: Machine, two: Machine) -> None:
    for name in (SETTINGS, ".claude/settings.json"):
        put(one.app, name, '{"model": "opus"}')
    put(one.app, LOCAL, "mine")
    one.sync()
    assert [path.name for path in one.stored.iterdir()] == [LOCAL]
    # An earlier version of memloft sent it
    (one.stored / "settings.local.json").write_text('{"theme": "dark"}')
    for machine in (two, one):
        machine.sync()
    assert personal(two.app) == {LOCAL: "mine"}
    assert (one.app / SETTINGS).read_text() == '{"model": "opus"}'
    assert (one.stored / "settings.local.json").read_text() == '{"theme": "dark"}'


def test_a_conflict_keeps_both_versions_until_one_is_deleted(one: Machine, two: Machine) -> None:
    put(one.app, LOCAL, "one")
    put(two.app, LOCAL, "two")
    one.sync()
    both = {LOCAL: "one", conflict_name(LOCAL, b"two"): "two"}
    for machine in (two, one):
        assert machine.sync().conflicts == {LOCAL}
        assert personal(machine.app) == both
    (one.app / conflict_name(LOCAL, b"two")).unlink()
    for machine in (one, two):
        assert machine.sync().conflicts == set()
        assert personal(machine.app) == {LOCAL: "one"}


def test_checkouts_on_one_machine_share_their_files_in_one_sync(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "one", "app", "app2", "app3")
    put(machine.checkouts[2], LOCAL, "mine")
    machine.sync()
    for checkout in machine.checkouts:
        assert (checkout / LOCAL).read_text() == "mine"
    assert machine.sync().writes == []


@pytest.mark.parametrize("gone", ["git clean", "a new clone in its place"])
def test_a_file_that_git_clean_or_a_new_clone_took_away_comes_back(
    one: Machine, two: Machine, gone: str, tmp_path: Path
) -> None:
    put(one.app, LOCAL, "mine")
    one.sync()
    two.sync()
    if gone == "git clean":
        git(two.app, "clean", "-fdx")
    else:
        two.app.rename(tmp_path / "old")
        make_checkout(two.app)
    assert personal(two.app) == {}
    two.sync()
    one.sync()
    for machine in (one, two):
        assert (machine.app / LOCAL).read_text() == "mine"


def test_a_file_the_project_commits_is_left_alone(one: Machine, two: Machine) -> None:
    put(one.app, LOCAL, "the team's")
    git(one.app, "add", LOCAL)
    assert one.sync().left_out == {LOCAL: COMMITTED}
    assert not one.stored.exists()
    put(two.app, LOCAL, "mine")
    two.sync()
    one.sync()
    assert (one.app / LOCAL).read_text() == "the team's"
    assert (two.app / LOCAL).read_text() == "mine"


def test_files_memloft_makes_in_a_checkout_are_hidden_from_git(one: Machine, two: Machine) -> None:
    put(one.app, LOCAL, "one")
    one.sync()
    two.sync()
    assert personal(two.app) == {LOCAL: "one"}
    put(one.app, LOCAL, "one again")
    put(two.app, LOCAL, "two")
    one.sync()
    assert two.sync().conflicts == {LOCAL}
    assert git(two.app, "status", "--porcelain", "--untracked-files=all") == ""
    exclude = (two.app / ".git" / "info" / "exclude").read_text().splitlines()
    assert [line for line in exclude if not line.startswith("#")] == [
        f"/{LOCAL}",
        "/CLAUDE.local.conflict-*.md",
    ]


def test_a_link_is_left_out(one: Machine, tmp_path: Path) -> None:
    (tmp_path / "private").write_text("private")
    try:
        (one.app / LOCAL).symlink_to(tmp_path / "private")
    except OSError:
        pytest.skip("this user can't make symbolic links")
    assert set(one.sync().left_out) == {LOCAL}
    assert not one.stored.exists()


def test_a_checkout_that_is_gone_or_bare_is_passed_over(one: Machine, two: Machine, tmp_path: Path) -> None:
    put(one.app, LOCAL, "mine")
    one.sync()
    git(tmp_path, "init", "--bare", "bare.git")
    two.checkouts = [tmp_path / "gone", tmp_path / "bare.git"]
    assert two.sync() == Result()
    assert not (tmp_path / "gone").exists() and not (tmp_path / "bare.git" / LOCAL).exists()


def test_a_project_without_claude_local_md_costs_no_git_and_leaves_no_trace(
    one: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    put(one.app, SETTINGS, "{}")
    monkeypatch.setenv("PATH", "")
    assert one.sync() == Result()
    assert one.manifest == Manifest("url")
    assert not one.repo.exists()


def test_files_gone_from_both_sides_are_forgotten(one: Machine) -> None:
    put(one.app, LOCAL, "mine")
    one.sync()
    for path in (one.app / LOCAL, one.stored / LOCAL):
        path.unlink()
    one.sync()
    # Written again just as they were: new files, not ones the repo deleted
    put(one.app, LOCAL, "mine")
    one.sync()
    assert (one.app / LOCAL).read_text() == (one.stored / LOCAL).read_text() == "mine"


def test_one_checkout_named_two_ways_is_one(one: Machine) -> None:
    put(one.app, LOCAL, "mine")
    one.checkouts.append(one.app / ".." / "app")
    one.sync()
    assert list(one.manifest.folders) == [Pair(str(one.app.resolve()), f"claude-code/repos/{PROJECT}")]


# git's list of ignored files three times, then the marker, the second version and CLAUDE.local.md
@pytest.mark.parametrize("crash_at", range(1, 7))
def test_both_versions_come_back_to_a_new_clone_though_the_first_try_was_cut_short(
    one: Machine, monkeypatch: pytest.MonkeyPatch, crash_at: int
) -> None:
    both = {LOCAL: "mine", conflict_name(LOCAL, b"other"): "other"}
    for name, text in both.items():
        put(one.app, name, text)
    one.sync()
    one.app.rename(one.app.with_name("old"))
    make_checkout(one.app)
    real, calls = files.replace, itertools.count(1)

    def failing(path: Path, content: bytes) -> None:
        if next(calls) == crash_at:
            raise OSError("the disk is full")
        real(path, content)

    with monkeypatch.context() as m:
        m.setattr(files, "replace", failing)
        with pytest.raises(OSError, match="the disk is full"):
            one.sync()
    assert git(one.app, "status", "--porcelain", "--untracked-files=all") == ""
    one.sync()
    assert personal(one.app) == both
    assert sorted(path.name for path in one.stored.iterdir()) == sorted(both)
    assert not list(one.app.glob(".memloft-*"))

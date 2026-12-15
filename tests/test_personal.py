"""Syncing a checkout's CLAUDE.local.md and .claude/settings.local.json, with real git checkouts. How each file merges
is covered in test_sync.py and test_claude_settings.py."""

import itertools
import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from memloft import files
from memloft.manifest import Manifest, Pair
from memloft.personal import COMMITTED, LOCAL, SETTINGS, Result, sync_checkouts
from memloft.versions import conflict_name

PROJECT = "github.com/you/app"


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

    def sync(self, *never_sync: str) -> Result:
        paths = [str(checkout) for checkout in self.checkouts]
        self.manifest, result = sync_checkouts(self.repo, PROJECT, paths, self.manifest, never_sync)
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


def settings(checkout: Path) -> Any:
    return json.loads((checkout / SETTINGS).read_bytes())


def personal(checkout: Path) -> dict[str, str]:
    files = [*checkout.glob("*.md"), *checkout.glob(".claude/*")]
    return {file.relative_to(checkout).as_posix(): file.read_text(encoding="utf-8") for file in files}


def test_a_projects_personal_files_reach_its_checkout_on_another_machine(one: Machine, two: Machine) -> None:
    put(one.app, LOCAL, "mine")
    put(one.app, SETTINGS, '{"model": "opus"}')
    put(one.app, "README.md", "the project's")
    put(one.app, ".claude/settings.json", "{}")
    sent = one.sync()
    assert {(write.side, write.name) for write in sent.writes} == {("repo", LOCAL), ("repo", SETTINGS)}
    assert sorted(path.name for path in one.stored.iterdir()) == [LOCAL, "settings.local.json"]
    got = two.sync()
    assert {(write.side, write.name) for write in got.writes} == {("machine", LOCAL), ("machine", SETTINGS)}
    assert set(personal(two.app)) == {LOCAL, SETTINGS}
    assert (two.app / LOCAL).read_text() == "mine"
    assert settings(two.app) == {"model": "opus"}

    put(two.app, LOCAL, "changed")
    two.sync()
    one.sync()
    assert (one.app / LOCAL).read_text() == "changed"
    assert one.sync().writes == two.sync().writes == []


def test_settings_merge_key_by_key_and_secrets_stay(one: Machine, two: Machine) -> None:
    put(one.app, SETTINGS, '{"permissions": {"allow": ["Bash(make)"]}, "env": {"KEY": "private"}, "model": "opus"}')
    put(two.app, SETTINGS, '{"permissions": {"allow": ["Bash(ls)"]}, "model": "haiku", "theme": "dark"}')
    assert one.sync("theme").held_back == {"env"}
    assert "private" not in (one.stored / "settings.local.json").read_text()
    assert two.sync("theme").own_values == {"model"}
    one.sync("theme")
    assert settings(one.app) == {
        "permissions": {"allow": ["Bash(make)", "Bash(ls)"]},
        "env": {"KEY": "private"},
        "model": "opus",
    }
    assert sorted(settings(two.app)["permissions"]["allow"]) == ["Bash(ls)", "Bash(make)"]
    assert (settings(two.app)["model"], settings(two.app)["theme"]) == ("haiku", "dark")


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
    put(machine.checkouts[1], SETTINGS, '{"model": "opus"}')
    put(machine.checkouts[2], LOCAL, "mine")
    machine.sync()
    for checkout in machine.checkouts:
        assert (checkout / LOCAL).read_text() == "mine"
        assert settings(checkout) == {"model": "opus"}
    assert machine.sync().writes == []


@pytest.mark.parametrize("gone", ["git clean", "a new clone in its place"])
def test_files_that_git_clean_or_a_new_clone_took_away_come_back(
    one: Machine, two: Machine, gone: str, tmp_path: Path
) -> None:
    put(one.app, LOCAL, "mine")
    put(one.app, SETTINGS, '{"model": "opus"}')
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
        assert settings(machine.app) == {"model": "opus"}


@pytest.mark.parametrize(
    ("name", "teams", "mine", "other"),
    [(LOCAL, "the team's", "mine", SETTINGS), (SETTINGS, '{"model": "opus"}', '{"theme": "dark"}', LOCAL)],
)
def test_a_file_the_project_commits_is_left_alone(
    one: Machine, two: Machine, name: str, teams: str, mine: str, other: str
) -> None:
    put(one.app, name, teams)
    put(one.app, other, '{"a": 1}')
    git(one.app, "add", name)
    assert one.sync().left_out == {name: COMMITTED}
    assert [path.name for path in one.stored.iterdir()] == [Path(other).name]
    put(two.app, name, mine)
    two.sync()
    one.sync()
    assert (one.app / name).read_text() == teams
    assert (two.app / name).read_text() == mine


def test_files_memloft_makes_in_a_checkout_are_hidden_from_git(one: Machine, two: Machine) -> None:
    put(one.app, LOCAL, "one")
    put(one.app, SETTINGS, '{"model": "opus"}')
    one.sync()
    two.sync()
    assert set(personal(two.app)) == {LOCAL, SETTINGS}
    put(one.app, LOCAL, "one again")
    put(two.app, LOCAL, "two")
    one.sync()
    assert two.sync().conflicts == {LOCAL}
    assert git(two.app, "status", "--porcelain", "--untracked-files=all") == ""
    exclude = (two.app / ".git" / "info" / "exclude").read_text().splitlines()
    assert [line for line in exclude if not line.startswith("#")] == [
        f"/{LOCAL}",
        f"/{SETTINGS}",
        "/CLAUDE.local.conflict-*.md",
    ]


def test_a_settings_file_that_isnt_json_is_left_out(one: Machine, two: Machine) -> None:
    put(one.app, SETTINGS, "{")
    put(one.app, LOCAL, "mine")
    result = one.sync()
    assert list(result.left_out) == [SETTINGS]
    assert [write.name for write in result.writes] == [LOCAL]


def test_links_are_left_out(one: Machine, tmp_path: Path) -> None:
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "settings.local.json").write_text('{"model": "private"}')
    (tmp_path / "private" / "text").write_text("private")
    try:
        (one.app / ".claude").symlink_to(tmp_path / "private", target_is_directory=True)
        (one.app / LOCAL).symlink_to(tmp_path / "private" / "text")
    except OSError:
        pytest.skip("this user can't make symbolic links")
    assert set(one.sync().left_out) == {LOCAL, SETTINGS}
    assert not one.stored.exists()


def test_a_checkout_that_is_gone_or_bare_is_passed_over(one: Machine, two: Machine, tmp_path: Path) -> None:
    put(one.app, LOCAL, "mine")
    one.sync()
    git(tmp_path, "init", "--bare", "bare.git")
    two.checkouts = [tmp_path / "gone", tmp_path / "bare.git"]
    assert two.sync() == Result()
    assert not (tmp_path / "gone").exists() and not (tmp_path / "bare.git" / LOCAL).exists()


def test_a_project_without_personal_files_costs_no_git_and_leaves_no_trace(
    one: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", "")
    assert one.sync() == Result()
    assert one.manifest == Manifest("url")
    assert not one.repo.exists() and not (one.app / ".claude").exists()


def test_files_gone_from_both_sides_are_forgotten(one: Machine) -> None:
    put(one.app, LOCAL, "mine")
    put(one.app, SETTINGS, '{"model": "opus"}')
    one.sync()
    for path in (one.app / LOCAL, one.app / SETTINGS, one.stored / LOCAL, one.stored / "settings.local.json"):
        path.unlink()
    one.sync()
    # Written again just as they were: new files, not ones the repo deleted
    put(one.app, LOCAL, "mine")
    put(one.app, SETTINGS, '{"model": "opus"}')
    one.sync()
    assert (one.app / LOCAL).read_text() == (one.stored / LOCAL).read_text() == "mine"
    assert settings(one.app) == {"model": "opus"}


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

"""Syncing ~/.claude/CLAUDE.md. The cases themselves are sync.plan's, which test_sync.py covers for notes."""

from pathlib import Path

import pytest

from memloft.manifest import Entry, Manifest, Pair
from memloft.sync import Result, sync_claude_md, sync_files, sync_projects
from memloft.versions import conflict_name, original_name

PROJECT = "github.com/you/app"


class Machine:
    """A user's ~/.claude, with one checkout's notes, that syncs with a working copy of the memory repo."""

    def __init__(self, root: Path, repo: Path) -> None:
        self.claude, self.repo = root / ".claude", repo
        self.claude.mkdir(parents=True)
        self.manifest = Manifest("url")

    @property
    def file(self) -> Path:
        return self.claude / "CLAUDE.md"

    @property
    def memory(self) -> Path:
        return self.claude / "projects" / "app" / "memory"

    def sync(self) -> Result:
        manifest, result = sync_claude_md(self.claude, self.repo, self.manifest)
        self.manifest, _ = sync_projects(self.claude / "projects", self.repo, {PROJECT: ["app"]}, manifest)
        return result

    def files(self) -> dict[str, bytes]:
        return contents(self.claude)


def contents(folder: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in folder.glob("*") if p.is_file()}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return tmp_path / "repo"


@pytest.fixture
def one(tmp_path: Path, repo: Path) -> Machine:
    return Machine(tmp_path / "one", repo)


@pytest.fixture
def two(tmp_path: Path, repo: Path) -> Machine:
    return Machine(tmp_path / "two", repo)


def in_step(one: Machine, two: Machine, text: bytes = b"first") -> None:
    one.file.write_bytes(text)
    one.sync()
    two.sync()


def test_an_edit_on_one_machine_reaches_the_other(one: Machine, two: Machine, repo: Path) -> None:
    in_step(one, two)
    assert two.files() == {"CLAUDE.md": b"first"}
    one.file.write_bytes(b"second")
    one.sync()
    assert contents(repo / "claude-code" / "home") == {"CLAUDE.md": b"second"}
    result = two.sync()
    assert two.files() == {"CLAUDE.md": b"second"}
    assert result.conflicts == ()


def test_a_conflict_keeps_both_versions_everywhere_until_one_is_deleted(one: Machine, two: Machine) -> None:
    in_step(one, two)
    one.file.write_bytes(b"from one")
    two.file.write_bytes(b"from two")
    one.sync()
    second = conflict_name("CLAUDE.md", b"from two")
    both = {"CLAUDE.md": b"from one", second: b"from two"}
    for machine in (two, one):
        assert machine.sync().conflicts == ("CLAUDE.md",)
        assert machine.files() == both

    (one.claude / second).unlink()
    for machine in (one, two):
        assert machine.sync().conflicts == ()
        assert machine.files() == {"CLAUDE.md": b"from one"}


def test_two_machines_that_already_had_one_keep_both(one: Machine, two: Machine) -> None:
    one.file.write_bytes(b"from one")
    two.file.write_bytes(b"from two")
    one.sync()
    assert two.sync().conflicts == ("CLAUDE.md",)
    assert sorted(two.files().values()) == [b"from one", b"from two"]


def test_deleting_it_deletes_it_on_the_other_machine(one: Machine, two: Machine) -> None:
    in_step(one, two)
    one.file.unlink()
    one.sync()
    two.sync()
    assert (one.files(), two.files()) == ({}, {})


def test_deleting_only_it_counts_even_when_notes_are_synced_too(one: Machine, two: Machine) -> None:
    one.memory.mkdir(parents=True)
    (one.memory / "build.md").write_bytes(b"build")
    in_step(one, two)
    one.file.unlink()
    one.sync()
    two.sync()
    assert (one.files(), two.files()) == ({}, {})


@pytest.mark.parametrize("made_again", [True, False])
def test_it_comes_back_when_the_whole_folder_was_deleted(one: Machine, made_again: bool) -> None:
    one.memory.mkdir(parents=True)
    note = one.memory / "build.md"
    note.write_bytes(b"build")
    one.file.write_bytes(b"rules")
    one.sync()
    one.claude.rename(one.claude.with_name("old"))
    if made_again:  # as Claude Code does when a session starts
        one.memory.mkdir(parents=True)
    one.sync()
    assert (one.files(), note.read_bytes()) == ({"CLAUDE.md": b"rules"}, b"build")


def test_it_comes_back_when_the_folder_is_gone_though_no_notes_were_synced(one: Machine) -> None:
    one.file.write_bytes(b"rules")
    one.sync()
    one.claude.rename(one.claude.with_name("old"))
    one.sync()
    assert one.files() == {"CLAUDE.md": b"rules"}


def test_nothing_else_in_either_folder_is_touched(one: Machine, two: Machine, repo: Path) -> None:
    (one.claude / ".credentials.json").write_bytes(b"secret")
    (one.claude / "mine.md").write_bytes(b"mine")
    in_step(one, two)
    (repo / "claude-code" / "home" / "settings.json").write_bytes(b"{}")
    two.sync()
    assert two.files() == {"CLAUDE.md": b"first"}
    assert contents(repo / "claude-code" / "home") == {"CLAUDE.md": b"first", "settings.json": b"{}"}


def test_files_anywhere_can_sync_the_same_way(tmp_path: Path, repo: Path) -> None:
    folder, pair = tmp_path / "app", Pair("checkout", "claude-code/repos/host/app")
    stored = repo / pair.repo
    for place, text in ((folder, b"ours"), (stored, b"theirs")):
        place.mkdir(parents=True)
        (place / "CLAUDE.local.md").write_bytes(text)
        (place / "README.md").write_bytes(text)

    def permits(name: str) -> bool:
        return original_name(name) == "CLAUDE.local.md"

    manifest, result = sync_files(folder, repo, pair, Manifest("url"), permits=permits)
    copy = conflict_name("CLAUDE.local.md", b"ours")
    assert copy.startswith("CLAUDE.local.conflict-")
    assert contents(folder) == {"CLAUDE.local.md": b"theirs", copy: b"ours", "README.md": b"ours"}
    assert contents(stored) == {"CLAUDE.local.md": b"theirs", copy: b"ours", "README.md": b"theirs"}
    assert result.conflicts == ("CLAUDE.local.md",)
    assert set(manifest.entries(pair)) == {"CLAUDE.local.md", copy}


def test_deleting_it_counts_when_only_checkouts_were_synced_beside_it(one: Machine, two: Machine) -> None:
    in_step(one, two)
    one.manifest = one.manifest.updated(Pair(str(one.claude.parent / "app"), "x"), {"CLAUDE.local.md": Entry("abc")})
    one.file.unlink()
    one.sync()
    assert one.files() == {}

import itertools
import os
import random
import shutil
from pathlib import Path

import pytest
from conftest import crash_on_write, link

from memloft import files
from memloft.manifest import Entry, Manifest, Pair
from memloft.notes import IN_A_FILE, IN_A_LINK, LINK, NOT_MD, read, repo_folder
from memloft.sync import OWN_TEXT, Result, Side, apply, plan, sync_project
from memloft.versions import conflict_name, digest

PROJECT = "github.com/you/app"
Notes = dict[str, bytes]


class Machine:
    """A user's ~/.claude and the memory repo's working copy, with one or more checkouts of one project."""

    def __init__(self, root: Path, repo: Path, *folders: str) -> None:
        self.claude, self.repo, self.folders = root / ".claude", repo, folders or ("app",)
        self.manifest = Manifest("url")
        for folder in self.folders:
            self.memory(folder).mkdir(parents=True)
            (self.memory(folder) / "MEMORY.md").write_bytes(b"# Index\n")

    def memory(self, folder: str = "app") -> Path:
        return self.claude / "projects" / folder / "memory"

    @property
    def stored(self) -> Path:
        return self.repo / "claude-code" / "repos" / PROJECT / "memory"

    def sync(self, save: bool = True) -> Result:
        manifest, result = sync_project(self.claude / "projects", self.repo, PROJECT, self.folders, self.manifest)
        if save:
            self.manifest = manifest
        return result

    def notes(self, folder: str = "app") -> Notes:
        return notes(self.memory(folder))


def notes(folder: Path) -> Notes:
    return {p.name: p.read_bytes() for p in folder.glob("*") if p.name != "MEMORY.md"}


def put(folder: Path, name: str, content: bytes | None) -> None:
    if content is None:
        (folder / name).unlink(missing_ok=True)
    else:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path / "home", tmp_path / "repo")


def after(machine: Machine, last: bytes | None, ours: bytes | None, theirs: bytes | None) -> Result:
    """Sync build.md at last, change it to ours on the machine and theirs in the repo, and sync again."""
    put(machine.memory(), "build.md", last)
    machine.sync()
    put(machine.memory(), "build.md", ours)
    put(machine.stored, "build.md", theirs)
    return machine.sync()


OURS_KEPT_TOO = {"build.md": b"theirs", conflict_name("build.md", b"ours"): b"ours"}


@pytest.mark.parametrize(
    ("last", "ours", "theirs", "expected", "conflict"),
    [
        pytest.param(None, b"ours", None, {"build.md": b"ours"}, False, id="added here"),
        pytest.param(None, None, b"theirs", {"build.md": b"theirs"}, False, id="added there"),
        pytest.param(None, b"same", b"same", {"build.md": b"same"}, False, id="added the same on both"),
        pytest.param(None, b"ours", b"theirs", OURS_KEPT_TOO, True, id="added differently on both"),
        pytest.param(b"last", b"last", b"last", {"build.md": b"last"}, False, id="not changed"),
        pytest.param(b"last", b"ours", b"last", {"build.md": b"ours"}, False, id="changed here"),
        pytest.param(b"last", b"last", b"theirs", {"build.md": b"theirs"}, False, id="changed there"),
        pytest.param(b"last", b"same", b"same", {"build.md": b"same"}, False, id="changed the same on both"),
        pytest.param(b"last", b"ours", b"theirs", OURS_KEPT_TOO, True, id="changed differently on both"),
        pytest.param(b"last", None, b"last", {}, False, id="deleted here"),
        pytest.param(b"last", b"last", None, {}, False, id="deleted there"),
        pytest.param(b"last", None, None, {}, False, id="deleted on both"),
        pytest.param(b"last", None, b"theirs", {"build.md": b"theirs"}, True, id="deleted here, changed there"),
        pytest.param(b"last", b"ours", None, {"build.md": b"ours"}, True, id="changed here, deleted there"),
    ],
)
def test_each_case(
    machine: Machine, last: bytes | None, ours: bytes | None, theirs: bytes | None, expected: Notes, conflict: bool
) -> None:
    result = after(machine, last, ours, theirs)
    assert machine.notes() == notes(machine.stored) == expected
    assert result.conflicts == (("build.md",) if conflict else ())
    # It settles: another sync has nothing to do, and still says which conflicts wait
    again = machine.sync()
    assert again.writes == () and again.conflicts == result.conflicts


@pytest.mark.parametrize("theirs", [b"one\ntwo\n", b"one\r\ntwo\r\n", b"one\r\ntwo\n"], ids=["lf", "crlf", "mixed"])
@pytest.mark.parametrize("last", [None, b"one\ntwo\n", b"old\n"], ids=["added", "synced", "changed"])
def test_other_line_endings_are_no_change_and_the_repo_gets_linux_ones(
    machine: Machine, last: bytes | None, theirs: bytes
) -> None:
    ours = b"one\r\ntwo\r\n"
    result = after(machine, last, ours, theirs)
    assert result.conflicts == ()
    assert machine.notes() == {"build.md": ours}  # the same text, so the user's file isn't touched
    assert notes(machine.stored) == {"build.md": b"one\ntwo\n"}
    assert machine.sync().writes == ()


@pytest.mark.parametrize(
    ("last", "ours", "theirs"),
    [
        pytest.param(None, b"ours\r\n", None, id="added here"),
        pytest.param(None, None, b"theirs\r\n", id="added there"),
        pytest.param(b"last\r\n", b"ours\r\n", b"last\r\n", id="changed here"),
        pytest.param(b"last\r\n", b"last\r\n", b"theirs\r\n", id="changed there"),
        pytest.param(b"last\r\n", b"ours\r\n", b"theirs\r\n", id="changed differently on both"),
        pytest.param(b"last\r\n", None, b"theirs\r\n", id="deleted here, changed there"),
        pytest.param(b"last\r\n", b"ours\r\n", None, id="changed here, deleted there"),
    ],
)
def test_whatever_is_written_has_linux_line_endings(
    machine: Machine, last: bytes | None, ours: bytes | None, theirs: bytes | None
) -> None:
    result = after(machine, last, ours, theirs)
    assert result.writes
    assert all(b"\r" not in (write.after or b"") for write in result.writes)
    assert all(b"\r" not in text for text in notes(machine.stored).values())
    assert machine.notes().keys() == notes(machine.stored).keys()
    assert machine.sync().writes == ()


def test_a_conflict_is_over_when_its_second_version_is_deleted(machine: Machine) -> None:
    after(machine, b"last", b"ours", b"theirs")
    put(machine.stored, "build.md", b"merged")
    put(machine.stored, conflict_name("build.md", b"ours"), None)
    assert machine.sync().conflicts == ()
    assert machine.notes() == {"build.md": b"merged"}


def test_the_same_second_version_again_is_kept_again(machine: Machine) -> None:
    after(machine, b"last", b"ours", b"theirs")
    put(machine.stored, conflict_name("build.md", b"ours"), None)
    put(machine.stored, "build.md", b"merged")
    put(machine.memory(), "build.md", b"ours")
    assert machine.sync().conflicts == ("build.md",)
    assert sorted(machine.notes().values()) == [b"merged", b"ours"]
    assert machine.sync().writes == ()
    assert machine.notes() == notes(machine.stored) and len(machine.notes()) == 2


@pytest.mark.parametrize("in_the_way", ["an edited version", "a folder"])
def test_a_second_version_gets_a_longer_name_if_its_own_is_taken(machine: Machine, in_the_way: str) -> None:
    after(machine, b"last", b"ours", b"theirs")
    copy = conflict_name("build.md", b"ours")
    put(machine.memory(), copy, None if in_the_way == "a folder" else b"edited")
    if in_the_way == "a folder":
        (machine.memory() / copy).mkdir()
    put(machine.memory(), "build.md", b"ours")
    put(machine.stored, "build.md", b"theirs again")
    assert machine.sync().busy == ()
    assert (machine.memory() / conflict_name("build.md", b"ours", 13)).read_bytes() == b"ours"
    assert (machine.memory() / "build.md").read_bytes() == b"theirs again"


@pytest.mark.parametrize("settled", [b"changed", None])
def test_a_note_kept_after_a_deletion_is_settled_by_touching_it(machine: Machine, settled: bytes | None) -> None:
    assert after(machine, b"last", None, b"theirs").conflicts == ("build.md",)
    put(machine.memory(), "build.md", settled)
    assert machine.sync().conflicts == ()
    assert notes(machine.stored) == ({} if settled is None else {"build.md": settled})


def test_claude_codes_bookkeeping_is_not_a_change(machine: Machine) -> None:
    note = b"---\nname: build\nmetadata:\n  modified: 1\n---\nRun make.\n"
    result = after(machine, note, note.replace(b"1", b"2"), note.replace(b"1", b"3"))
    assert result.writes == () and result.conflicts == ()


def test_a_field_dropped_from_a_note_isnt_put_back(machine: Machine) -> None:
    before = b"---\nname: build\nmetadata:\n  machine: pc\n---\nText\n"
    dropped = before.replace(b"  machine: pc\n", b"")
    after(machine, before, dropped, before)
    assert machine.notes() == notes(machine.stored) == {"build.md": dropped}


def test_the_index_lists_the_notes_after_a_sync(machine: Machine) -> None:
    after(machine, b"last", b"ours", b"theirs")
    index = (machine.memory() / "MEMORY.md").read_text(encoding="utf-8")
    assert "(build.md)" in index and f"({conflict_name('build.md', b'ours')})" in index
    assert not (machine.stored / "MEMORY.md").exists()


def test_only_notes_are_read(machine: Machine) -> None:
    for name in ("secrets.json", "MEMORY.md", "half-written.md.tmp"):
        put(machine.memory(), name, b"private")
    for name in (".DS_Store", "desktop.ini", ".memloft-a.tmp"):
        put(machine.memory(), name, b"")
    put(machine.memory() / "deeper", "note.md", b"private")
    result = machine.sync()
    assert result.writes
    assert (machine.stored / "deeper/note.md").read_bytes() == b"private"
    assert result.left_out == {
        "secrets.json": NOT_MD,
        "half-written.md.tmp": NOT_MD,
        "MEMORY.md": OWN_TEXT,
    }


def test_what_isnt_synced_in_a_folder_is_named_by_its_path(machine: Machine) -> None:
    put(machine.memory() / "deeper", "note.md", b"note")
    put(machine.memory() / "deeper", "data.json", b"{}")
    put(machine.memory() / "deeper", ".DS_Store", b"")
    result = machine.sync()
    assert result.left_out == {"deeper/data.json": NOT_MD}
    assert (machine.stored / "deeper/note.md").read_bytes() == b"note"


def test_a_conflict_in_a_folder_keeps_both_versions_in_that_folder(machine: Machine) -> None:
    put(machine.memory(), "deeper/build.md", b"last")
    machine.sync()
    put(machine.memory(), "deeper/build.md", b"ours")
    put(machine.stored, "deeper/build.md", b"theirs")
    result = machine.sync()
    copy = conflict_name("deeper/build.md", b"ours")
    assert result.conflicts == ("deeper/build.md",)
    assert (machine.memory() / "deeper/build.md").read_bytes() == b"theirs"
    assert (machine.stored / "deeper/build.md").read_bytes() == b"theirs"
    assert (machine.memory() / copy).read_bytes() == b"ours"
    assert (machine.stored / copy).read_bytes() == b"ours"
    assert machine.sync().writes == ()


def test_a_link_folder_where_notes_are_leaves_both_sides_alone(machine: Machine, tmp_path: Path) -> None:
    put(machine.memory(), "deeper/note.md", b"note")
    machine.sync()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    shutil.rmtree(machine.memory() / "deeper")
    link(machine.memory() / "deeper", elsewhere)
    result = machine.sync()
    assert result.left_out == {"deeper": LINK, "deeper/note.md": IN_A_LINK}
    assert (machine.stored / "deeper/note.md").read_bytes() == b"note"
    assert not list(elsewhere.iterdir())


def test_a_git_link_folder_leaves_the_machine_and_the_other_folder_alone(machine: Machine, tmp_path: Path) -> None:
    put(machine.memory(), "deeper/note.md", b"one")
    machine.sync()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    shutil.rmtree(machine.stored / "deeper")
    link(machine.stored / "deeper", elsewhere)
    put(machine.memory(), "deeper/note.md", b"two")
    links = {f"{repo_folder(PROJECT)}/deeper"}
    manifest, result = sync_project(
        machine.claude / "projects", machine.repo, PROJECT, machine.folders, machine.manifest, links
    )
    assert result.writes == ()
    assert result.left_out == {"deeper": LINK, "deeper/note.md": IN_A_LINK}
    assert (machine.memory() / "deeper/note.md").read_bytes() == b"two"
    assert not list(elsewhere.iterdir())
    assert manifest == machine.manifest


def test_a_git_link_folder_only_in_the_records_leaves_the_machine_alone(machine: Machine) -> None:
    put(machine.memory(), "deeper/note.md", b"one")
    machine.sync()
    put(machine.memory(), "deeper/note.md", b"two")
    links = {f"{repo_folder(PROJECT)}/deeper"}
    manifest, result = sync_project(
        machine.claude / "projects", machine.repo, PROJECT, machine.folders, machine.manifest, links
    )
    assert result.writes == ()
    assert result.left_out == {"deeper": LINK, "deeper/note.md": IN_A_LINK}
    assert (machine.memory() / "deeper/note.md").read_bytes() == b"two"
    assert (machine.stored / "deeper/note.md").read_bytes() == b"one"
    assert manifest == machine.manifest


def test_a_file_where_a_folder_is_needed_leaves_both_sides_alone(machine: Machine) -> None:
    put(machine.memory(), "deeper/note.md", b"note")
    machine.sync()
    shutil.rmtree(machine.memory() / "deeper")
    put(machine.memory(), "deeper", b"plain")
    result = machine.sync()
    assert result.left_out == {"deeper": NOT_MD, "deeper/note.md": IN_A_FILE}
    assert (machine.stored / "deeper/note.md").read_bytes() == b"note"
    assert (machine.memory() / "deeper").read_bytes() == b"plain"


def test_a_file_in_the_repo_where_a_folder_is_needed_leaves_the_machine_note_alone(machine: Machine) -> None:
    put(machine.memory(), "deeper/note.md", b"mine")
    put(machine.stored, "deeper", b"plain")
    result = machine.sync()
    assert result.left_out == {"deeper": NOT_MD, "deeper/note.md": IN_A_FILE}
    assert (machine.memory() / "deeper/note.md").read_bytes() == b"mine"
    assert (machine.stored / "deeper").read_bytes() == b"plain"


def test_a_folder_named_like_a_note_leaves_both_sides_alone(machine: Machine) -> None:
    put(machine.memory(), "build.md", b"note")
    machine.sync()
    (machine.memory() / "build.md").unlink()
    put(machine.memory() / "build.md", "note.md", b"nested")
    result = machine.sync()
    assert result.left_out == {"build.md": "not a regular file", "build.md/note.md": "not a regular file"}
    assert (machine.stored / "build.md").read_bytes() == b"note"
    assert (machine.memory() / "build.md/note.md").read_bytes() == b"nested"


def test_a_memory_folder_that_is_a_link_is_left_alone(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", "app", "app2")
    put(machine.memory("app2"), "build.md", b"make")
    machine.sync()
    elsewhere = tmp_path / "elsewhere"
    machine.memory("app").rename(elsewhere)
    put(elsewhere, "private.md", b"private")
    link(machine.memory("app"), elsewhere)
    put(machine.memory("app2"), "test.md", b"pytest")
    put(machine.stored, "build.md", b"ninja")

    result = machine.sync()
    assert result.left_out == {"": LINK}
    assert notes(elsewhere) == {"build.md": b"make", "private.md": b"private"}
    assert machine.notes("app2") == notes(machine.stored) == {"build.md": b"ninja", "test.md": b"pytest"}

    # A folder of its own again: it goes on from the last sync
    machine.memory("app").unlink()
    elsewhere.rename(machine.memory("app"))
    assert machine.sync().left_out == {}
    everything = {"build.md": b"ninja", "test.md": b"pytest", "private.md": b"private"}
    assert machine.notes("app") == machine.notes("app2") == notes(machine.stored) == everything


def test_a_note_left_out_for_a_while_is_compared_with_its_last_sync_again(machine: Machine) -> None:
    put(machine.memory(), "build.md", b"last")
    machine.sync()
    put(machine.memory(), "build.md", None)
    (machine.memory() / "build.md").mkdir()
    assert machine.sync().left_out == {"build.md": "not a regular file"}
    assert notes(machine.stored) == {"build.md": b"last"}
    (machine.memory() / "build.md").rmdir()
    machine.sync()
    assert notes(machine.stored) == {}  # deleted here, not added there


def test_a_link_is_left_out(machine: Machine, tmp_path: Path) -> None:
    put(machine.memory(), "build.md", b"last")
    machine.sync()
    (tmp_path / "credentials").write_bytes(b"secret")
    put(machine.memory(), "build.md", None)
    try:
        (machine.memory() / "build.md").symlink_to(tmp_path / "credentials")
    except OSError:
        pytest.skip("this user can't make symbolic links")
    result = machine.sync()
    assert result.left_out == {"build.md": "not a regular file"}
    assert notes(machine.stored) == {"build.md": b"last"}


@pytest.mark.skipif(os.name == "nt", reason="Windows can't make these files")
def test_names_windows_cannot_have_are_left_out(machine: Machine) -> None:
    for name in ("con.md", "what?.md", "a:b.md", "console.md"):
        put(machine.memory(), name, b"x")
    assert sorted(machine.sync().left_out) == ["a:b.md", "con.md", "what?.md"]
    assert notes(machine.stored) == {"console.md": b"x"}


def test_a_memory_folder_that_is_gone_or_made_again_gets_its_notes_back(machine: Machine) -> None:
    put(machine.memory(), "build.md", b"last")
    machine.sync()
    for path in machine.memory().iterdir():
        path.unlink()
    machine.sync()
    assert machine.notes() == {"build.md": b"last"}
    for path in machine.memory().iterdir():
        path.unlink()
    machine.memory().rmdir()
    machine.sync()
    assert machine.notes() == notes(machine.stored) == {"build.md": b"last"}


def wipe(folder: Path) -> None:
    for path in folder.iterdir():
        path.unlink()


# The marker, a.md, b.md, c.md and MEMORY.md
@pytest.mark.parametrize("crash_at", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("claude_wrote", [False, True])
def test_a_restore_cut_short_is_finished_by_the_next_sync(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, crash_at: int, claude_wrote: bool
) -> None:
    expected = {"a.md": b"a", "b.md": b"b", "c.md": b"c"}
    for name, note in expected.items():
        put(machine.memory(), name, note)
    machine.sync()
    wipe(machine.memory())
    with monkeypatch.context() as m:
        crash_on_write(m, crash_at)
        with pytest.raises(OSError, match="the disk is full"):
            machine.sync(save=False)
    # Before the marker is there, nothing tells a folder Claude then writes to from one whose notes were deleted
    if claude_wrote and crash_at > 1:
        put(machine.memory(), "new.md", b"new")
        put(machine.memory(), "MEMORY.md", b"index")
        expected["new.md"] = b"new"
    machine.sync()
    assert machine.notes() == notes(machine.stored) == expected  # and no marker

    put(machine.memory(), "b.md", None)
    machine.sync()
    del expected["b.md"]
    assert machine.notes() == notes(machine.stored) == expected


@pytest.mark.parametrize("crash_again_at", [None, 1, 2, 3, 4])
def test_a_new_note_never_replaces_one_of_the_same_name_that_isnt_back_yet(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, crash_again_at: int | None
) -> None:
    for name in ("a.md", "b.md"):
        put(machine.memory(), name, b"last")
    machine.sync()
    wipe(machine.memory())
    with monkeypatch.context() as m:
        crash_on_write(m, 3)  # a.md is back
        with pytest.raises(OSError, match="the disk is full"):
            machine.sync(save=False)
    put(machine.memory(), "b.md", b"new")
    if crash_again_at:
        with monkeypatch.context() as m:
            crash_on_write(m, crash_again_at)
            with pytest.raises(OSError, match="the disk is full"):
                machine.sync(save=False)
    assert machine.sync().conflicts == ("b.md",)
    expected = {"a.md": b"last", "b.md": b"last", conflict_name("b.md", b"new"): b"new"}
    assert machine.notes() == notes(machine.stored) == expected


def test_a_note_claude_writes_during_a_restore_doesnt_replace_the_one_coming_back(
    machine: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.md", "b.md"):
        put(machine.memory(), name, b"last")
    machine.sync()
    wipe(machine.memory())
    real = files.replace

    def claude_writes_too(path: Path, content: bytes) -> None:
        real(path, content)
        if path.name == "a.md":
            put(machine.memory(), "b.md", b"new")

    with monkeypatch.context() as m:
        m.setattr(files, "replace", claude_writes_too)
        assert machine.sync().busy == ("b.md",)
    assert machine.sync().conflicts == ("b.md",)
    expected = {"a.md": b"last", "b.md": b"last", conflict_name("b.md", b"new"): b"new"}
    assert machine.notes() == notes(machine.stored) == expected


def test_a_deletion_after_a_finished_restore_counts_though_the_manifest_wasnt_saved(machine: Machine) -> None:
    for name in ("a.md", "b.md"):
        put(machine.memory(), name, b"last")
    machine.sync()
    wipe(machine.memory())
    machine.sync(save=False)
    put(machine.memory(), "b.md", None)
    machine.sync()
    assert machine.notes() == notes(machine.stored) == {"a.md": b"last"}


def test_a_folder_with_nothing_to_bring_back_is_not_made(machine: Machine) -> None:
    put(machine.memory(), "build.md", b"last")
    machine.sync()
    wipe(machine.memory())
    machine.memory().rmdir()
    put(machine.stored, "build.md", None)
    machine.sync()
    assert not machine.memory().exists()


def test_a_note_renamed_only_in_case(machine: Machine) -> None:
    after(machine, b"last", b"last", None)
    put(machine.memory(), "Build.md", b"last")
    machine.sync()
    put(machine.stored, "Build.md", None)
    put(machine.stored, "build.md", b"last")
    machine.sync()
    assert machine.notes() == notes(machine.stored) == {"build.md": b"last"}
    assert machine.sync().writes == ()


def test_names_that_differ_only_in_case_or_accents_never_overwrite_each_other(machine: Machine) -> None:
    put(machine.memory(), "Build.md", b"ours")
    put(machine.memory(), "cafe\u0301.md", b"ours")
    put(machine.stored, "build.md", b"theirs")
    put(machine.stored, "caf\u00e9.md", b"theirs")
    result = machine.sync()
    assert len(result.left_out) == 4 and result.writes == ()
    assert list(machine.notes().values()) == [b"ours"] * 2
    assert list(notes(machine.stored).values()) == [b"theirs"] * 2


def test_checkouts_of_one_project_share_its_notes_in_one_sync(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", "one", "two")
    put(machine.memory("one"), "a.md", b"a")
    put(machine.memory("two"), "b.md", b"b")
    put(machine.memory("one"), "build.md", b"one")
    put(machine.memory("two"), "build.md", b"two")
    result = machine.sync()
    expected = {"a.md": b"a", "b.md": b"b", "build.md": b"one", conflict_name("build.md", b"two"): b"two"}
    assert machine.notes("one") == machine.notes("two") == notes(machine.stored) == expected
    assert result.conflicts == ("build.md",)
    assert machine.sync().writes == ()


@pytest.mark.parametrize("theirs", [b"theirs", None])
def test_a_note_claude_writes_during_the_sync_is_left_for_the_next(machine: Machine, theirs: bytes | None) -> None:
    put(machine.memory(), "build.md", b"last")
    machine.sync()
    put(machine.stored, "build.md", theirs)
    pair = Pair("projects/app/memory", f"claude-code/repos/{PROJECT}/memory")
    places = {Side.MACHINE: machine.memory(), Side.REPO: machine.stored}
    last = machine.manifest.entries(pair)
    todo = plan(read(machine.memory(), pair.machine), read(machine.stored, pair.machine), last)
    put(machine.memory(), "build.md", b"just written")
    entries, done, busy = apply(todo, places, last)
    assert busy == {"build.md"} and done == ()
    assert entries == {"build.md": Entry(digest(b"last"))}
    assert machine.notes() == {"build.md": b"just written"}
    machine.manifest = machine.manifest.updated(pair, entries)
    machine.sync()
    assert b"just written" in machine.notes().values()
    assert theirs is None or theirs in machine.notes().values()


VERSIONS = (None, b"last", b"ours", b"theirs")


@pytest.mark.parametrize(("last", "ours", "theirs"), list(itertools.product(VERSIONS, repeat=3)))
@pytest.mark.parametrize("crash_at", [1, 2, 3, 4])
def test_a_sync_cut_short_is_finished_by_the_next(
    machine: Machine,
    monkeypatch: pytest.MonkeyPatch,
    last: bytes | None,
    ours: bytes | None,
    theirs: bytes | None,
    crash_at: int,
) -> None:
    put(machine.memory(), "build.md", last)
    machine.sync()
    put(machine.memory(), "build.md", ours)
    put(machine.stored, "build.md", theirs)
    with monkeypatch.context() as m:
        crash_on_write(m, crash_at)
        try:
            machine.sync(save=False)
        except OSError:
            pass
    machine.sync()
    assert machine.notes() == notes(machine.stored)
    assert len(machine.notes()) <= 2  # never a third version
    for version in {ours, theirs} - {None, last}:
        assert version in machine.notes().values()


def test_a_push_that_fails_loses_nothing(machine: Machine) -> None:
    put(machine.memory(), "build.md", b"ours")
    machine.sync(save=False)
    put(machine.stored, "build.md", None)  # the working copy goes back to what the remote has
    machine.sync()
    assert machine.notes() == notes(machine.stored) == {"build.md": b"ours"}


@pytest.mark.parametrize("seed", range(15))
def test_machines_that_sync_at_random_end_up_the_same_and_lose_nothing(tmp_path: Path, seed: int) -> None:
    """Every version ever written is, at the end, still there or was replaced or deleted by someone who had it."""
    rng = random.Random(seed)
    repo = tmp_path / "repo"
    machines = [Machine(tmp_path / str(n), repo) for n in range(3)]
    written: set[bytes] = set()
    replaced: set[bytes] = set()
    for number in range(40):
        machine = rng.choice(machines)
        if rng.random() < 0.4:
            machine.sync()
            continue
        name = rng.choice([*machine.notes(), "a.md", "b.md"])
        if (old := machine.notes().get(name)) is not None:
            replaced.add(old)
        new = None if rng.random() < 0.3 else f"version {number}".encode()
        put(machine.memory(), name, new)
        if new is not None:
            written.add(new)
    for machine in machines * 2:
        machine.sync()
    final = notes(repo / machines[0].stored.relative_to(repo))
    assert all(machine.notes() == final for machine in machines)
    assert written - replaced <= set(final.values())

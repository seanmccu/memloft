"""Whole syncs after ~/.claude was deleted and Claude Code made it again: that deletes nothing anywhere."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import APP, URL, Machine
from test_failed_push import fail, send
from test_machine_sync import add_checkouts
from test_skills import contents, put

from memloft import files, manifest
from memloft.agents import CLAUDE
from memloft.hook_events import fingerprint
from memloft.machine_sync import MARK, Kind
from memloft.versions import conflict_name

NOTES = {f"projects/app/memory/{name}.md": name.encode() for name in ("build", "test")}
OWN = {
    "CLAUDE.md": b"be brief\n",
    "rules/code/style.md": b"use tabs\n",
    "skills/release/SKILL.md": b"tag it\n",
}
NEW = {"projects/app/memory/new.md": b"new"}


def synced(machine: Machine) -> dict[str, bytes]:
    """The files in ~/.claude that memloft syncs."""
    return {
        name: text for name, text in contents(machine.home.claude).items() if not name.endswith(("MEMORY.md", MARK))
    }


def start(*machines: Machine, **scope: bool) -> None:
    """Machines that have synced all of these files."""
    for name, text in (NOTES | OWN).items():
        put(machines[0].home.claude, name, text)
    for machine in machines:
        machine.scope = replace(machine.scope, **scope)  # type: ignore[arg-type]
        machine.sync()


def make_again(machine: Machine, with_files: dict[str, bytes] = NEW) -> None:
    shutil.rmtree(machine.home.claude)
    machine.home.claude.mkdir()
    for name, text in with_files.items():
        put(machine.home.claude, name, text)


def as_0_2_leaves_it(machine: Machine, *, mark: bool = False) -> None:
    """The manifest as memloft 0.2.0 writes it."""
    saved = json.loads(machine.home.manifest.read_bytes())
    del saved["started_over"], saved["marked"]
    machine.home.manifest.write_text(json.dumps(saved), encoding="utf-8")
    if not mark:
        (machine.home.claude / MARK).unlink()


def deletes_nothing(machine: Machine) -> None:
    """Neither what is said before the sync nor the sync deletes a file."""
    assert not [change for change in machine.state().waiting if change.kind is Kind.DELETED]
    assert not [edit for edit in machine.look_ahead().edits if edit.after is None]
    assert not [change for change in machine.sync().changes if change.kind is Kind.DELETED]


@pytest.mark.parametrize("empty", [None, "rules", "skills"])
@pytest.mark.parametrize("push_fails", [False, True])
def test_one_new_note_in_a_folder_made_again_deletes_nothing(
    first: Machine, second: Machine, empty: str | None, push_fails: bool
) -> None:
    start(first, second)
    make_again(first)
    if empty:
        (first.home.claude / empty).mkdir()
    if push_fails:
        fail(first)
    deletes_nothing(first)
    deletes_nothing(second)
    assert synced(first) == synced(second) == NOTES | OWN | NEW


def test_nor_does_it_if_only_notes_are_synced(first: Machine, second: Machine) -> None:
    start(first, second, instructions=False)
    assert synced(second) == NOTES
    make_again(first)
    deletes_nothing(first)
    deletes_nothing(second)
    assert synced(first) == synced(second) == NOTES | NEW


def test_a_file_written_since_keeps_both_versions_and_from_then_on_a_deletion_counts(
    first: Machine, second: Machine
) -> None:
    start(first, second)
    make_again(first, {"projects/app/memory/build.md": b"written since", "CLAUDE.md": b"written since\n"})
    first.sync()
    second.sync()
    both = {
        f"projects/app/memory/{conflict_name('build.md', b'written since')}": b"written since",
        conflict_name("CLAUDE.md", b"written since\n"): b"written since\n",
    }
    assert synced(first) == synced(second) == NOTES | OWN | both
    for name in ("projects/app/memory/test.md", *OWN, *both):
        (first.home.claude / name).unlink()
        first.sync()
        second.sync()
        assert not (second.home.claude / name).exists()
    assert synced(first) == synced(second) == {"projects/app/memory/build.md": b"build"}


def test_the_first_sync_after_an_update_compares_as_before(first: Machine, second: Machine) -> None:
    start(first, second)
    as_0_2_leaves_it(first)
    # Changes wait on both sides
    put(second.home.claude, "CLAUDE.md", b"be kind\n")
    put(second.home.claude, "projects/app/memory/theirs.md", b"theirs")
    (second.home.claude / "rules/code/style.md").unlink()
    second.sync()
    put(first.home.claude, "skills/release/SKILL.md", b"tag it twice\n")
    put(first.home.claude, "projects/app/memory/ours.md", b"ours")
    (first.home.claude / "projects/app/memory/build.md").unlink()

    assert first.look_ahead().conflicts == first.sync().conflicts == ()
    assert second.sync().conflicts == ()
    expected = {
        "CLAUDE.md": b"be kind\n",
        "skills/release/SKILL.md": b"tag it twice\n",
        **{f"projects/app/memory/{name}.md": name.encode() for name in ("ours", "test", "theirs")},
    }
    assert synced(first) == synced(second) == expected
    # And from here on, the folder is known by its mark
    make_again(first)
    deletes_nothing(first)
    assert synced(first) == expected | NEW


@pytest.mark.parametrize("push_fails", [False, True])
def test_the_mark_counts_from_the_sync_that_leaves_it(first: Machine, second: Machine, push_fails: bool) -> None:
    start(first, second)
    as_0_2_leaves_it(first)
    if push_fails:
        put(first.home.claude, "CLAUDE.md", b"so that there is something to push\n")
        fail(first)
    else:
        first.sync()
    make_again(first)
    deletes_nothing(first)
    assert synced(first) == NOTES | OWN | NEW


def test_an_older_memloft_that_ran_in_between_changes_nothing(first: Machine, second: Machine) -> None:
    start(first, second)
    as_0_2_leaves_it(first, mark=True)
    (first.home.claude / "CLAUDE.md").unlink()
    first.sync()
    second.sync()
    assert "CLAUDE.md" not in synced(first) | synced(second)
    expected = synced(first)
    make_again(first)
    deletes_nothing(first)
    assert synced(first) == expected | NEW


def test_where_the_mark_cant_be_left_a_deletion_still_counts(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    start(first, second)
    make_again(first)
    write = files.replace

    def refuse_the_mark(path: Path, content: bytes) -> None:
        if path.name == MARK:
            raise PermissionError("read-only")
        write(path, content)

    monkeypatch.setattr(files, "replace", refuse_the_mark)
    deletes_nothing(first)
    for name in ("projects/app/memory/build.md", "CLAUDE.md"):
        (first.home.claude / name).unlink()
        first.sync()
        second.sync()
        assert name not in synced(first) | synced(second)


@pytest.mark.parametrize("written", range(1, 6))
def test_a_sync_that_is_cut_off_while_the_files_come_back_loses_none(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch, written: int
) -> None:
    start(first, second)
    make_again(first)
    write, left = files.replace, [written]

    def cut_off(path: Path, content: bytes) -> None:
        if first.home.claude in path.parents and path.name != "MEMORY.md":
            left[0] -= 1
            if left[0] == 0:
                raise OSError("the disk is full")
        write(path, content)

    with monkeypatch.context() as patch:
        patch.setattr(files, "replace", cut_off)
        with pytest.raises(OSError, match="the disk is full"):
            first.sync()
    deletes_nothing(first)
    deletes_nothing(second)
    assert synced(first) == synced(second) == NOTES | OWN | NEW


def test_what_isnt_in_the_folder_goes_on_from_the_last_sync(first: Machine, second: Machine) -> None:
    (here,), (there,) = add_checkouts(first, "work"), add_checkouts(second, "work")
    copilots = ".copilot/copilot-instructions.md"
    for machine in (first, second):
        (machine.home.user / ".copilot").mkdir()
        machine.scope = replace(machine.scope, agents=("claude-code", "copilot-cli"))
    put(first.home.user, copilots, b"one\n")
    put(here, "CLAUDE.local.md", b"one\n")
    start(first, second)
    put(second.home.user, copilots, b"two\n")
    put(there, "CLAUDE.local.md", b"two\n")
    second.sync()
    make_again(first)
    assert first.sync().conflicts == ()
    assert (first.home.user / copilots).read_bytes() == (here / "CLAUDE.local.md").read_bytes() == b"two\n"


def test_a_folder_made_again_while_claude_code_is_off_deletes_nothing_once_it_is_on(
    first: Machine, second: Machine
) -> None:
    start(first, second)
    on, first.scope = first.scope, replace(first.scope, agents=())
    first.sync()
    make_again(first)
    first.sync()
    assert synced(first) == NEW and not (first.home.claude / MARK).exists()
    first.scope = on
    deletes_nothing(first)
    deletes_nothing(second)
    assert synced(first) == synced(second) == NOTES | OWN | NEW


def test_shared_skills_come_back_and_one_deleted_in_the_other_folder_goes(first: Machine, second: Machine) -> None:
    put(first.home.claude, "skills/review/SKILL.md", b"read it\n")
    start(first, second, share_skills=True)
    make_again(first)
    shutil.rmtree(first.home.user / ".agents/skills/review")
    first.sync()
    second.sync()
    for machine in (first, second):
        assert synced(machine) == NOTES | OWN | NEW
        assert contents(machine.home.user / ".agents/skills") == {"release/SKILL.md": b"tag it\n"}


def test_the_mark_is_nobodys_file(first: Machine, second: Machine) -> None:
    folders = {CLAUDE: first.home.claude}
    start(first, second)
    mark = first.home.claude / MARK
    assert mark.is_file()
    assert manifest.load(first.home.manifest, URL).marked
    before = fingerprint(folders)
    assert first.state().left_out == first.look_ahead().left_out == first.sync().left_out == {}
    assert not [path for path in first.home.repo.rglob(MARK)]
    mark.unlink()
    assert fingerprint(folders) == before
    assert first.state().waiting == first.sync().changes == ()
    assert mark.is_file()


def test_a_folder_that_nothing_synced_in_gets_no_mark(first: Machine) -> None:
    put(first.home.claude, "settings.json", b"{}")
    first.sync()
    assert contents(first.home.claude) == {"settings.json": b"{}"}
    send(first, "build.md", "make")
    assert (first.home.claude / MARK).is_file()
    assert first.scope.projects.keys() == {APP}

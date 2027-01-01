"""Syncing ~/.claude/rules. The cases themselves are sync.plan's, which test_sync.py covers for notes, and what is the
same for every folder of the user's own files is in test_skills.py."""

import os
import random
import shutil
import sys
from pathlib import Path

import pytest
from conftest import Claude, contents, link, put

from memloft.notes import LINK, LOOK_ALIKE, NOT_UTF8
from memloft.rules import A_FOLDER, IN_A_FILE, IN_A_LINK, RULES
from memloft.sync import Result
from memloft.trees import Tree
from memloft.versions import conflict_name


@pytest.fixture
def tree() -> Tree:
    return RULES


def in_step(one: Claude, two: Claude, *names: str) -> None:
    for name in names:
        one.put(name, b"first")
    one.sync()
    two.sync()


@pytest.mark.parametrize("name", ["style.md", "code/python/style.md", "MEMORY.md", ".hidden/style.md"])
def test_a_rule_written_changed_or_deleted_is_the_same_on_the_other_machine(
    one: Claude, two: Claude, stored: Path, name: str
) -> None:
    for text in (b"first", b"second"):
        one.put(name, text)
        one.sync()
        two.sync()
        assert two.own() == contents(stored) == {name: text}
    (two.folder / name).unlink()
    two.sync()
    one.sync()
    # The folders it was in are gone too, and the one for all rules is what says that the user deleted it
    assert list(one.folder.iterdir()) == list(stored.iterdir()) == []


def test_a_folder_stays_while_there_is_something_in_it(one: Claude, two: Claude) -> None:
    in_step(one, two, "code/python/style.md", "code/git.md")
    two.put("code/python/notes.txt", b"mine")
    shutil.rmtree(one.folder / "code")
    one.sync()
    two.sync()
    assert two.own() == {"code/python/notes.txt": b"mine"}


def test_a_conflict_keeps_both_versions_next_to_each_other_until_one_is_deleted(one: Claude, two: Claude) -> None:
    in_step(one, two, "code/style.md")
    one.put("code/style.md", b"from one")
    two.put("code/style.md", b"from two")
    one.sync()
    second = conflict_name("code/style.md", b"from two")
    assert second.startswith("code/style.conflict-")
    for machine in (two, one, two):
        assert machine.sync().conflicts == ("code/style.md",)
        assert machine.own() == {"code/style.md": b"from one", second: b"from two"}
    (one.folder / second).unlink()
    for machine in (one, two):
        assert machine.sync().conflicts == ()
        assert machine.own() == {"code/style.md": b"from one"}


def test_other_files_are_neither_synced_nor_named(one: Claude, stored: Path) -> None:
    for name in ("notes.txt", "code/.DS_Store", "code/style.md.bak"):
        one.put(name)
    (one.folder / "empty").mkdir()
    assert one.sync() == Result((), (), {}, ())
    assert contents(stored) == {}


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("folder", ["work", "Work"])  # on Windows and macOS, work/style.md is in both
def test_nothing_is_read_or_written_through_a_link(
    one: Claude, two: Claude, tmp_path: Path, known: bool, folder: str
) -> None:
    if known:
        in_step(one, two, "work/style.md")
        shutil.rmtree(two.folder / "work")
    dotfiles = tmp_path / "dotfiles"
    put(dotfiles, "style.md", b"from dotfiles")
    link(two.folder / folder, dotfiles)
    one.put("work/style.md", b"second")
    one.put("work/git.md", b"second")
    one.sync()
    before = contents(one.repo)
    assert two.sync().left_out == {folder: LINK, "work/git.md": IN_A_LINK, "work/style.md": IN_A_LINK}
    assert (contents(dotfiles), contents(one.repo)) == ({"style.md": b"from dotfiles"}, before)
    two.put("git.md", b"mine")  # the others still sync
    two.sync()
    assert contents(one.repo).items() > before.items()


def test_a_link_back_to_the_folder_isnt_followed(one: Claude, stored: Path) -> None:
    one.put("style.md", b"first")
    link(one.folder / "loop", one.folder)
    assert one.sync().left_out == {"loop": LINK}
    assert contents(stored) == {"style.md": b"first"}


def test_a_rule_that_is_a_link_is_left_alone(one: Claude, two: Claude, tmp_path: Path) -> None:
    if sys.platform == "win32":
        pytest.skip("not every user can make links to files")
    in_step(one, two, "style.md")
    target = tmp_path / "style.md"
    target.write_bytes(b"from dotfiles")
    (two.folder / "style.md").unlink()
    (two.folder / "style.md").symlink_to(target)
    one.put("style.md", b"second")
    one.sync()
    assert two.sync().left_out == {"style.md": LINK}
    assert (target.read_bytes(), contents(one.repo)) == (
        b"from dotfiles",
        {"claude-code/home/rules/style.md": b"second"},
    )


@pytest.mark.parametrize("name", ["work", "work.md"])
def test_a_file_and_a_folder_of_the_same_name_are_left_alone(one: Claude, two: Claude, stored: Path, name: str) -> None:
    one.put(f"{name}/style.md", b"one")
    two.put(name, b"two")
    one.sync()
    left_out = {f"{name}/style.md": IN_A_FILE} | ({name: A_FOLDER} if name.endswith(".md") else {})
    assert two.sync().left_out == left_out
    assert (two.own(), contents(stored)) == ({name: b"two"}, {f"{name}/style.md": b"one"})


@pytest.mark.parametrize("name", ["con/style.md", "code./style.md", "code /style.md", "code/a:b.md"])
def test_a_path_windows_cant_have_is_left_out(one: Claude, name: str) -> None:
    if sys.platform == "win32":
        pytest.skip("it can't be made here")
    one.put(name, b"one")
    assert one.sync().left_out == {name: "Windows doesn't allow this name"}


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux can have a file name that isn't UTF-8")
def test_a_rule_whose_name_isnt_utf8_is_left_out(one: Claude, stored: Path) -> None:
    name = os.fsdecode(b"caf\xe9.md")
    one.put(name, b"one")
    assert one.sync().left_out == {name: NOT_UTF8}
    assert contents(one.folder) == {name: b"one"}
    assert contents(stored) == {}


def test_a_folder_renamed_to_other_upper_and_lower_case_reaches_the_other_machine(
    one: Claude, two: Claude, stored: Path
) -> None:
    in_step(one, two, "work/a.md", "work/b.md")
    (one.folder / "work").rename(one.folder / "Work")
    for machine in (one, two, one, two):
        assert machine.sync().left_out == {}
        assert machine.own() == contents(stored) == {"Work/a.md": b"first", "Work/b.md": b"first"}


def test_a_folder_is_renamed_too_if_other_files_in_it_stay(one: Claude, two: Claude, tmp_path: Path) -> None:
    (tmp_path / "Case").mkdir()
    if not (tmp_path / "case").exists():
        pytest.skip("work and Work are two folders here")
    in_step(one, two, "work/code/a.md")
    for machine in (one, two):
        machine.put("work/code/.DS_Store")
    (one.folder / "work").rename(one.folder / "Work")
    (one.folder / "Work" / "code").rename(one.folder / "Work" / "Code")
    for machine in (one, two, one, two):
        machine.sync()
        assert machine.own() == {"Work/Code/a.md": b"first", "Work/Code/.DS_Store": b""}
    assert one.sync().writes == two.sync().writes == ()


def test_two_spellings_of_a_folder_dont_end_up_in_one(one: Claude, two: Claude, stored: Path) -> None:
    one.put("work/a.md", b"one")
    two.put("Work/b.md", b"two")
    one.sync()
    assert two.sync().left_out == {"work/a.md": LOOK_ALIKE, "Work/b.md": LOOK_ALIKE}
    assert (two.own(), contents(stored)) == ({"Work/b.md": b"two"}, {"work/a.md": b"one"})


def test_a_rule_isnt_deleted_for_a_new_spelling_that_is_left_out(one: Claude, two: Claude) -> None:
    in_step(one, two, "work/a.md")
    (one.folder / "work").rename(one.folder / "Work")
    one.sync()
    two.put("work/b.md", b"new")
    assert set(two.sync().left_out.values()) == {LOOK_ALIKE}
    assert two.own() == {"work/a.md": b"first", "work/b.md": b"new"}


def test_the_rules_come_back_when_the_whole_folder_is_gone(one: Claude) -> None:
    in_step(one, one, "style.md", "code/git.md")
    before = one.own()
    shutil.rmtree(one.folder)
    one.sync()
    assert one.own() == before


def test_the_rules_come_back_when_claude_codes_folder_was_started_over(one: Claude) -> None:
    path = one.claude / "projects" / "app" / "memory" / "build.md"
    put(path.parent, path.name, b"build")
    in_step(one, one, "code/style.md")
    shutil.rmtree(one.claude)
    one.folder.mkdir(parents=True)
    one.sync()
    assert one.own() == {"code/style.md": b"first"}


@pytest.mark.parametrize("seed", range(6))
def test_a_preview_says_what_the_sync_then_does(seed: int, one: Claude, two: Claude, stored: Path) -> None:
    pick = random.Random(seed)

    def change_some(machine: Claude) -> None:
        for name in ("a.md", "b.md", "x/a.md", "x/y/a.md", "x/y/b.md", "x/notes.txt", "x.md"):
            if pick.random() < 0.5:
                text = pick.choice([b"1", b"2", b"3", None])
                if text is not None:
                    machine.put(name, text)
                elif (machine.folder / name).exists():
                    (machine.folder / name).unlink()

    for _ in range(3):
        for machine in (one, two):
            change_some(machine)
            here, there = machine.own(), contents(stored)
            seen = RULES.preview(machine.claude, dict(there), machine.manifest)
            assert (machine.own(), contents(stored)) == (here, there)
            result = machine.sync()
            for edits, held, after in (
                (seen.machine["rules"], here, machine.own()),
                (seen.repo, there, contents(stored)),
            ):
                for name, old, new in edits.differences():
                    assert held.get(name) == old
                    held.pop(name, None)
                    if new is not None:
                        held[name] = new
                assert held == after
            assert (seen.conflicts, seen.left_out) == (result.conflicts, result.left_out)
            assert not any(not files and not folders for _, folders, files in os.walk(stored / "x"))

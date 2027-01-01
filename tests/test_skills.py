"""Syncing ~/.claude/skills. The cases themselves are sync.plan's, which test_sync.py covers for notes."""

import itertools
import os
import random
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from memloft import files
from memloft.files import is_a_link
from memloft.manifest import Manifest
from memloft.notes import LINK, NOT_UTF8
from memloft.skills import MORE_FILES, SKILLS
from memloft.sync import Result, sync_project
from memloft.versions import conflict_name

PROJECT = "github.com/you/app"


class Machine:
    """A user's ~/.claude, with one checkout's notes, that syncs with a working copy of the memory repo."""

    def __init__(self, root: Path, repo: Path) -> None:
        self.claude, self.repo = root / ".claude", repo
        self.claude.mkdir(parents=True)
        self.manifest = Manifest("url")

    @property
    def folder(self) -> Path:
        return self.claude / "skills"

    def put(self, name: str, text: bytes = b"") -> None:
        put(self.folder, name, text)

    def sync(self) -> Result:
        manifest, result = SKILLS.sync(self.claude, self.repo, self.manifest)
        self.manifest, _ = sync_project(self.claude / "projects", self.repo, PROJECT, ["app"], manifest)
        return result

    def skills(self) -> dict[str, bytes]:
        return contents(self.folder)


def put(folder: Path, name: str, text: bytes = b"") -> None:
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(text)


def contents(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def link(path: Path, target: Path) -> None:
    """A link to a folder: a junction on Windows, where not every user can make symbolic links."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)], check=True, capture_output=True)
    else:
        path.symlink_to(target)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return tmp_path / "repo"


@pytest.fixture
def stored(repo: Path) -> Path:
    return repo / SKILLS.pair.repo


@pytest.fixture
def one(tmp_path: Path, repo: Path) -> Machine:
    return Machine(tmp_path / "one", repo)


@pytest.fixture
def two(tmp_path: Path, repo: Path) -> Machine:
    return Machine(tmp_path / "two", repo)


def in_step(one: Machine, two: Machine, *skills: str) -> None:
    for skill in skills:
        one.put(f"{skill}/SKILL.md", b"first")
    one.sync()
    two.sync()


def test_a_skill_written_changed_or_deleted_is_the_same_on_the_other_machine(
    one: Machine, two: Machine, stored: Path
) -> None:
    for text in (b"first", b"second"):
        one.put("release/SKILL.md", text)
        one.sync()
        two.sync()
        assert two.skills() == contents(stored) == {"release/SKILL.md": text}
    shutil.rmtree(two.folder / "release")
    two.sync()
    one.sync()
    # The last skill, so the folder they are all in is what says that the user deleted it
    assert list(one.folder.iterdir()) == list(stored.iterdir()) == []


def test_a_conflict_keeps_both_versions_everywhere_until_one_is_deleted(one: Machine, two: Machine) -> None:
    in_step(one, two, "release")
    one.put("release/SKILL.md", b"from one")
    two.put("release/SKILL.md", b"from two")
    one.sync()
    second = conflict_name("release/SKILL.md", b"from two")
    for machine in (two, one, two):
        result = machine.sync()
        assert (result.conflicts, result.left_out) == (("release/SKILL.md",), {})
        assert machine.skills() == {"release/SKILL.md": b"from one", second: b"from two"}
    (one.folder / second).unlink()
    for machine in (one, two):
        assert machine.sync().conflicts == ()
        assert machine.skills() == {"release/SKILL.md": b"from one"}


def test_a_skill_with_more_files_stays_until_they_are_gone(one: Machine, two: Machine, stored: Path) -> None:
    one.put("release/SKILL.md", b"run scripts/run.sh")
    one.put("release/scripts/run.sh", b"make")
    one.put("review/SKILL.md", b"review")
    assert one.sync().left_out == {"release": MORE_FILES}
    assert contents(stored) == {"review/SKILL.md": b"review"}
    shutil.rmtree(one.folder / "release" / "scripts")
    assert one.sync().left_out == {}
    two.sync()
    assert two.skills() == one.skills()


def test_a_synced_skill_that_gets_more_files_is_left_alone_on_both_sides(
    one: Machine, two: Machine, stored: Path
) -> None:
    in_step(one, two, "release")
    two.put("release/run.sh", b"make")
    two.put("release/SKILL.md", b"run run.sh")
    here = two.skills()
    # Others still change it, and even leave a second version, and then delete it
    one.put("release/SKILL.md", b"second")
    one.put(conflict_name("release/SKILL.md", b"third"), b"third")
    one.sync()
    before = contents(stored)
    assert two.sync().left_out == {"release": MORE_FILES}
    assert (two.skills(), contents(stored)) == (here, before)
    shutil.rmtree(one.folder / "release")
    one.sync()
    two.sync()
    assert two.skills() == here
    # With only its SKILL.md again, it is compared with the last time it synced: changed here, deleted there
    (two.folder / "release" / "run.sh").unlink()
    assert two.sync().conflicts == ("release/SKILL.md",)
    assert two.skills() == contents(stored) == {"release/SKILL.md": b"run run.sh"}


def test_a_skill_with_more_files_in_the_memory_repo_is_left_alone(one: Machine, stored: Path) -> None:
    # As a later memloft could store it
    put(stored, "release/SKILL.md", b"run run.sh")
    put(stored, "release/run.sh", b"make")
    assert one.sync().left_out == {"release": MORE_FILES}
    assert one.skills() == {}
    one.put("release/SKILL.md", b"mine")
    one.sync()
    assert contents(stored) == {"release/SKILL.md": b"run run.sh", "release/run.sh": b"make"}


def test_files_nobody_put_in_a_skill_dont_count(one: Machine, two: Machine, stored: Path) -> None:
    one.put("release/SKILL.md", b"release")
    for name in (".DS_Store", "Thumbs.db", "desktop.ini", ".memloft-abc.tmp"):
        one.put(f"release/{name}")
    one.put(".DS_Store")
    assert one.sync().left_out == {}
    assert contents(stored) == {"release/SKILL.md": b"release"}
    # One of them keeps the folder of a deleted skill, which isn't a skill then
    two.sync()
    shutil.rmtree(two.folder / "release")
    two.sync()
    assert one.sync().left_out == {}
    assert "release/SKILL.md" not in one.skills()


def test_what_isnt_a_skill_is_neither_synced_nor_named(one: Machine, stored: Path) -> None:
    one.put("README.md", b"my skills")
    one.put("synced/release/SKILL.md", b"Claude Code's own")
    one.put(".trash/old/SKILL.md", b"Claude Code's own")
    (one.folder / "empty").mkdir()
    assert one.sync() == Result((), (), {}, ())
    assert contents(stored) == {}


@pytest.mark.parametrize("known", [True, False])
def test_a_skill_that_is_a_link_is_left_alone(one: Machine, two: Machine, tmp_path: Path, known: bool) -> None:
    if known:
        in_step(one, two, "release")
        shutil.rmtree(two.folder / "release")
    dotfiles = tmp_path / "dotfiles"
    put(dotfiles, "SKILL.md", b"from dotfiles")
    two.folder.mkdir(exist_ok=True)
    link(two.folder / "release", dotfiles)
    assert is_a_link(two.folder / "release")
    one.put("release/SKILL.md", b"second")
    one.put(conflict_name("release/SKILL.md", b"third"), b"third")
    one.sync()
    before = contents(one.repo)
    assert two.sync().left_out == {"release": LINK}
    assert (contents(dotfiles), contents(one.repo)) == ({"SKILL.md": b"from dotfiles"}, before)


def test_a_skill_md_that_isnt_a_file_is_left_out(one: Machine) -> None:
    (one.folder / "release" / "SKILL.md").mkdir(parents=True)
    assert one.sync().left_out == {"release": "its SKILL.md isn't a regular file"}


def test_a_file_where_the_memory_repo_has_a_skill_is_left_alone(one: Machine, two: Machine) -> None:
    two.put("release", b"notes")
    in_step(one, two, "release")
    assert two.sync().left_out == {"release": "a file has the name of its folder"}
    assert two.skills() == {"release": b"notes"}


@pytest.mark.parametrize("name", ["con", "release.", "release "])
def test_a_folder_windows_cant_have_is_left_out(one: Machine, name: str) -> None:
    if sys.platform == "win32":
        pytest.skip("it can't be made here")
    one.put(f"{name}/SKILL.md", b"release")
    assert one.sync().left_out == {name: "Windows doesn't allow this name"}


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux can have a file name that isn't UTF-8")
def test_a_skill_whose_folder_name_isnt_utf8_is_left_out(one: Machine, stored: Path) -> None:
    name = os.fsdecode(b"caf\xe9")
    one.put(f"{name}/SKILL.md", b"release")
    assert one.sync().left_out == {name: NOT_UTF8}
    assert contents(one.folder) == {f"{name}/SKILL.md": b"release"}
    assert contents(stored) == {}


def note(machine: Machine) -> Path:
    path = machine.claude / "projects" / "app" / "memory" / "build.md"
    put(path.parent, path.name, b"build")
    return path


def test_the_skills_come_back_when_the_whole_folder_is_gone(one: Machine, stored: Path) -> None:
    note(one)
    in_step(one, one, "release", "review")
    put(stored, "script/SKILL.md", b"one that is left out")
    put(stored, "script/run.sh", b"make")
    before = one.skills()
    shutil.rmtree(one.folder)
    one.sync()
    assert one.skills() == before
    assert before.items() < contents(stored).items()


def test_the_skills_come_back_when_claude_codes_folder_was_started_over(one: Machine) -> None:
    build = note(one)
    in_step(one, one, "release")
    shutil.rmtree(one.claude)
    one.folder.mkdir(parents=True)
    one.sync()
    assert (one.skills(), build.read_bytes()) == ({"release/SKILL.md": b"first"}, b"build")


def test_deleting_the_last_skill_counts_while_there_are_notes(one: Machine, stored: Path) -> None:
    note(one)
    in_step(one, one, "release")
    shutil.rmtree(one.folder / "release")
    one.sync()
    assert contents(stored) == {}


@pytest.mark.parametrize("crash_at", [1, 2, 3])  # the marker and the two skills
def test_all_skills_come_back_though_the_first_try_was_cut_short(
    one: Machine, stored: Path, monkeypatch: pytest.MonkeyPatch, crash_at: int
) -> None:
    in_step(one, one, "release", "review")
    before = one.skills()
    shutil.rmtree(one.folder)
    real, calls = files.replace, itertools.count(1)

    def failing(path: Path, content: bytes) -> None:
        if next(calls) == crash_at:
            raise OSError("the disk is full")
        real(path, content)

    with monkeypatch.context() as m:
        m.setattr(files, "replace", failing)
        with pytest.raises(OSError, match="the disk is full"):
            one.sync()
    one.sync()
    assert one.skills() == contents(stored) == before


def test_names_that_differ_only_in_case_dont_overwrite_each_other(one: Machine, two: Machine, stored: Path) -> None:
    one.put("release/SKILL.md", b"one")
    one.sync()
    two.put("Release/SKILL.md", b"two")
    assert two.sync().left_out.keys() == {"release", "Release"}
    assert two.skills() == {"Release/SKILL.md": b"two"}
    assert contents(stored) == {"release/SKILL.md": b"one"}


@pytest.mark.parametrize("seed", range(6))
def test_a_preview_says_what_the_sync_then_does(seed: int, one: Machine, two: Machine, stored: Path) -> None:
    pick = random.Random(seed)

    def change_some(machine: Machine) -> None:
        for skill in "abcd":
            if pick.random() < 0.5:
                what = pick.choice(["1", "2", "3", "script", "gone"])
                if what in ("gone", "script"):
                    shutil.rmtree(machine.folder / skill, ignore_errors=True)
                if what == "script":
                    machine.put(f"{skill}/run.sh", b"make")
                if what != "gone":
                    machine.put(f"{skill}/SKILL.md", what.encode())

    for _ in range(3):
        for machine in (one, two):
            change_some(machine)
            here, there = machine.skills(), contents(stored)
            seen = SKILLS.preview(machine.claude, dict(there), machine.manifest)
            assert (machine.skills(), contents(stored)) == (here, there)
            result = machine.sync()
            for edits, held, after in (
                (seen.machine["skills"], here, machine.skills()),
                (seen.repo, there, contents(stored)),
            ):
                for name, old, new in edits.differences():
                    assert held.get(name) == old
                    held.pop(name, None)
                    if new is not None:
                        held[name] = new
                assert held == after
            assert (seen.conflicts, seen.left_out) == (result.conflicts, result.left_out)
            assert not any(path.is_dir() and not os.listdir(path) for path in machine.folder.glob("*"))

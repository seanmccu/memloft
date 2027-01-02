"""Whole syncs with real git: each machine is a home folder, and the memory repo a bare repo on this disk."""

import json
import os
import random
import re
import shutil
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import APP, LATER, NOW, URL, Machine, contents, link, private, push_link, put
from test_cloud_memory import put_record

from memloft import consolidate, files, machine_sync, setup, sync, versions, working_copy
from memloft.agents import CLAUDE, Folder
from memloft.git import GitError, NoAnswer
from memloft.github import PullRequestError
from memloft.home import Home
from memloft.machine_sync import Change, File, Kind, NotReady, Report, Scope, State
from memloft.notes import LINK, LOOK_ALIKE, NOT_MD, NOT_UTF8, gather, project_folder, repo_folder
from memloft.proposals import CLAUDE_MD
from memloft.rules import IN_A_LINK
from memloft.skills import MORE_FILES
from memloft.sync import OWN_TEXT, Side
from memloft.versions import conflict_name
from memloft.working_copy import WorkingCopy, git


def note(name: str) -> File:
    return File(APP, f"memory/{name}")


def commits(remote: Path) -> int:
    log = ["git", f"--git-dir={remote}", "log", "--all", "--format=%h"]
    return len(subprocess.run(log, check=True, capture_output=True).stdout.split())


def test_a_change_on_one_machine_reaches_the_other(remote: Path, first: Machine, second: Machine) -> None:
    for text, kind in (("make", Kind.ADDED), ("ninja\r\n", Kind.CHANGED), (None, Kind.DELETED)):
        first.put("build.md", text)
        assert first.sync().changes == (Change(note("build.md"), kind, Side.MACHINE),)
        assert second.sync().changes == (Change(note("build.md"), kind, Side.REPO),)
        assert first.notes() == ({} if text is None else {"build.md": text})
        assert second.notes() == {name: kept.replace("\r\n", "\n") for name, kept in first.notes().items()}


def test_a_rename_that_only_changes_upper_and_lower_case_reaches_the_other(
    remote: Path, first: Machine, second: Machine
) -> None:
    # Where the two names are the same file, as on Windows and macOS, git doesn't see the rename by itself
    first.put("build-é.md", "make")
    first.put("test.md", "pytest")
    first.sync()
    second.sync()
    for machine, other, old, new in (
        (first, second, "build-é.md", "Build-é.md"),
        (second, first, "Build-é.md", "Build-É.md"),
        (first, second, "Build-É.md", "BUILD-É.md"),
    ):
        (machine.memory() / old).rename(machine.memory() / new)
        renamed = [(note(new), Kind.ADDED), (note(old), Kind.DELETED)]
        assert sorted((c.file.path, c.kind) for c in machine.sync().changes) == sorted((f.path, k) for f, k in renamed)
        after = commits(remote)
        for each in (other, machine, other):
            each.sync()
            assert each.notes() == {new: "make", "test.md": "pytest"}
            assert each.state().waiting == ()
        assert commits(remote) == after


def test_a_rename_an_older_memloft_missed_still_arrives(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    first.put("build.md", "make")
    first.sync()
    second.sync()
    (first.memory() / "build.md").rename(first.memory() / "Build.md")
    with monkeypatch.context() as m:
        m.setattr(WorkingCopy, "_forget_old_case", lambda *_: None)
        first.sync()
    for machine in (first, second, first):
        machine.sync()
        assert machine.notes() == {"Build.md": "make"}
        assert machine.state().waiting == ()


def test_two_notes_in_the_memory_repo_that_differ_only_in_case_both_stay(remote: Path, first: Machine) -> None:
    first.put("build.md", "make")
    first.sync()
    copy = machine_sync.open_repo(first.home, URL)
    folder = f"claude-code/repos/{APP}/memory"
    blob = git(copy.path, "rev-parse", f"HEAD:{folder}/build.md")
    git(copy.path, "update-index", "--add", "--cacheinfo", f"100644,{blob},{folder}/Build.md")
    identity = ("-c", "user.name=a", "-c", "user.email=a@b", "-c", "commit.gpgSign=false")
    git(copy.path, *identity, "commit", "--quiet", "-m", "As a case-sensitive system can")
    copy.push(private)
    first.put("test.md", "pytest")
    first.sync()
    listed = ["git", f"--git-dir={remote}", "ls-tree", "--name-only", "trunk", f"{folder}/"]
    names = subprocess.run(listed, check=True, capture_output=True, encoding="utf-8").stdout.split()
    assert names == [f"{folder}/{name}" for name in ("Build.md", "build.md", "test.md")]


def test_paths_over_260_characters_sync(first: Machine, second: Machine) -> None:
    # Windows refuses these by default, and Claude Code writes them anyway. Where the limit is turned off, this passes
    # without memloft doing anything for it
    name = f"{'long-' * 40}.md"
    first.put(name, "1")
    first.sync()
    assert note(name) in {edit.file for edit in second.look_ahead().edits}
    second.sync()
    assert second.notes() == {name: "1"}
    second.put(name, None)
    second.sync()
    assert [change.kind for change in first.sync().changes] == [Kind.DELETED]
    assert first.notes() == {}


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux can have a file name that isn't UTF-8")
def test_a_note_whose_name_isnt_utf8_is_left_out_and_stops_no_sync(first: Machine, second: Machine) -> None:
    name = os.fsdecode(b"caf\xe9.md")
    put(first.memory(), name, b"one\n")
    first.put("build.md", "make")
    left_out = {note(name): NOT_UTF8}
    report = first.sync()
    assert (report.changes, report.left_out) == ((Change(note("build.md"), Kind.ADDED, Side.MACHINE),), left_out)
    assert (first.memory() / name).read_bytes() == b"one\n"
    assert not (first.home.repo / f"claude-code/repos/{APP}/memory/{name}").exists()
    # The manifest saves without it, and the next sync takes it for neither a new note nor a deleted one
    assert first.state().left_out == first.look_ahead().left_out == left_out
    assert first.state().waiting == ()
    assert first.sync() == Report((), (), left_out, ())
    assert second.sync().changes == (Change(note("build.md"), Kind.ADDED, Side.REPO),)
    assert second.notes() == {"build.md": "make"}
    assert second.sync() == Report((), (), {}, ())


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux can have a file name that isn't UTF-8")
def test_a_note_in_the_memory_repo_whose_name_isnt_utf8_is_left_out(first: Machine, second: Machine) -> None:
    name = os.fsdecode(b"caf\xe9.md")
    copy = machine_sync.open_repo(first.home, URL)
    folder = f"claude-code/repos/{APP}/memory"
    copy.commit({f"{folder}/{name}": b"old\n", f"{folder}/build.md": b"make"}, "An earlier sync", "pc")
    copy.push(private)
    left_out = {note(name): NOT_UTF8}
    report = first.sync()
    assert (report.changes, report.left_out) == ((Change(note("build.md"), Kind.ADDED, Side.REPO),), left_out)
    assert not (first.memory() / name).exists()
    assert first.notes() == {"build.md": "make"}
    assert (first.home.repo / folder / name).exists()
    assert second.sync().left_out == left_out
    assert first.state().waiting == second.state().waiting == ()
    assert first.sync() == second.sync() == Report((), (), left_out, ())


def test_memory_md_lists_the_notes_after_a_sync(first: Machine, second: Machine) -> None:
    first.put("build.md", "---\nname: Build\ndescription: use make\n---\n")
    first.put("MEMORY.md", "- [old](gone.md) - hook\n")
    first.sync()
    second.sync()
    assert first.files()["MEMORY.md"] == second.files()["MEMORY.md"] == "- [Build](build.md) — use make\n"


def test_a_folder_that_is_new_in_the_memory_repo_keeps_its_line_endings_from_git(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(working_copy, "FOLDERS", (CLAUDE, Folder("other", ".other", ())))
    copy = machine_sync.open_repo(first.home, URL)
    assert not copy.commit_changes("Nothing new", "pc")  # a folder that isn't there is left out
    put(copy.path, "other/home/OTHER.md", b"one\n")
    assert copy.commit_changes("Add a folder", "pc")
    added = git(copy.path, "show", "--name-only", "--format=", "HEAD").split()
    assert added == ["other/.gitattributes", "other/home/OTHER.md"]
    assert (copy.path / "other" / ".gitattributes").read_bytes() == b"* -text\n"
    assert not copy.commit_changes("Nothing new", "pc")


def test_with_nothing_to_sync_there_is_no_commit(remote: Path, first: Machine) -> None:
    first.put("build.md", "make")
    first.sync()
    before = commits(remote)
    assert first.sync() == Report((), (), {}, ())
    assert commits(remote) == before


def test_a_conflict_keeps_both_versions_and_waits_until_one_is_gone(first: Machine, second: Machine) -> None:
    first.put("build.md", "one")
    second.put("build.md", "two")
    first.sync()
    assert second.sync().conflicts == (note("build.md"),)
    other = conflict_name("build.md", b"two")
    assert second.notes() == {"build.md": "one", other: "two"}
    # On every machine, in later syncs, and without a sync
    assert first.sync().conflicts == first.sync().conflicts == first.state().conflicts == (note("build.md"),)
    first.put(other, None)
    assert first.sync().conflicts == second.sync().conflicts == ()


def test_a_note_one_checkout_deleted_and_another_changed_is_a_conflict(
    remote: Path, first: Machine, tmp_path: Path
) -> None:
    pc = Machine(tmp_path / "pc", "app", "app2")
    pc.put("build.md", "make")
    pc.sync()
    pc.put("build.md", "ninja", "app")
    pc.put("build.md", None, "app2")
    assert pc.look_ahead().conflicts == (note("build.md"),)
    assert pc.sync().conflicts == pc.state().conflicts == (note("build.md"),)
    assert pc.notes("app") == pc.notes("app2") == {"build.md": "ninja"}


def test_a_conflict_that_cant_be_synced_any_more_still_waits(first: Machine, second: Machine) -> None:
    first.put("build.md", "make")
    first.sync()
    second.sync()
    second.put("build.md", "ninja")
    second.sync()
    first.put("build.md", None)
    assert first.sync().conflicts == (note("build.md"),)
    first.put("build.md", None)
    (first.memory() / "build.md").mkdir()
    outlook = first.look_ahead()
    assert outlook.left_out == {note("build.md"): "not a regular file"}
    assert outlook.conflicts == first.sync().conflicts == (note("build.md"),)


def test_another_machine_pushing_at_the_same_time_is_merged_too(first: Machine, second: Machine) -> None:
    first.put("a.md", "first")
    second.put("b.md", "second")

    def second_gets_in_first(_: str) -> str | None:
        second.sync()
        return None

    changes = first.sync(second_gets_in_first).changes
    assert changes == (
        Change(note("a.md"), Kind.ADDED, Side.MACHINE),
        Change(note("b.md"), Kind.ADDED, Side.REPO),
    )
    second.sync()
    assert first.notes() == second.notes() == {"a.md": "first", "b.md": "second"}


def test_starting_again_forgets_no_conflict(first: Machine, second: Machine) -> None:
    first.put("build.md", "make")
    first.sync()
    second.sync()
    second.put("build.md", "ninja")
    second.sync()
    first.put("build.md", None)
    first.put("a.md", "so that there is something to push")
    second.put("b.md", "second")

    def second_gets_in_first(_: str) -> str | None:
        second.sync()
        return None

    assert first.sync(second_gets_in_first).conflicts == (note("build.md"),)
    assert first.state().conflicts == (note("build.md"),)


def test_it_gives_up_when_the_others_never_stop_pushing(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(machine_sync, "ATTEMPTS", 2)
    first.put("a.md", "first")
    pushed = 0

    def second_always_gets_in_first(_: str) -> str | None:
        nonlocal pushed
        pushed += 1
        second.put("b.md", str(pushed))
        second.sync()
        return None

    with pytest.raises(GitError, match="git push failed"):
        first.sync(second_always_gets_in_first)
    assert pushed == 2


def test_after_a_push_that_failed_the_next_sync_finishes(remote: Path, first: Machine, second: Machine) -> None:
    first.put("build.md", "make")
    first.sync()
    first.put("build.md", None)
    first.put("new.md", "new")
    before, manifest = commits(remote), first.home.manifest.read_bytes()
    tries = []

    def refuse(url: str) -> str:
        tries.append(url)
        return "it is public"

    with pytest.raises(GitError, match="it is public"):
        first.sync(refuse)
    assert len(tries) == 1  # nobody else pushed, so trying again wouldn't help
    assert (commits(remote), first.home.manifest.read_bytes()) == (before, manifest)
    assert first.notes() == {"new.md": "new"}
    # The commit that wasn't pushed is in the working copy, but not in the memory repo
    waiting = (
        Change(note("build.md"), Kind.DELETED, Side.MACHINE),
        Change(note("new.md"), Kind.ADDED, Side.MACHINE),
    )
    assert first.state().waiting == waiting
    assert first.sync().changes == waiting
    second.sync()
    assert second.notes() == {"new.md": "new"}


def test_a_restore_that_was_cut_short_loses_no_note(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("a.md", "b.md"):
        first.put(name, name)
    first.sync()
    shutil.rmtree(first.memory())
    real = files.replace

    def failing(path: Path, content: bytes) -> None:
        if path.name == "b.md":
            raise OSError("the disk is full")
        real(path, content)

    with monkeypatch.context() as m:
        m.setattr(files, "replace", failing)
        with pytest.raises(OSError, match="the disk is full"):
            first.sync()
    assert first.notes().keys() == {"a.md", ".memloft-restoring"}

    assert first.state().waiting == (Change(note("b.md"), Kind.ADDED, Side.REPO),)
    assert {(edit.file, edit.kind, edit.folder) for edit in first.look_ahead().edits} == {
        (note("b.md"), Kind.ADDED, "app"),
        (note("MEMORY.md"), Kind.ADDED, "app"),
    }
    first.sync()
    second.sync()
    assert first.notes() == second.notes() == {"a.md": "a.md", "b.md": "b.md"}


def test_a_fetch_that_gets_no_answer_is_stopped(first: Machine, silent: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(working_copy, "NETWORK_SECONDS", 1)
    copy = WorkingCopy(first.home.repo)
    git(copy.path, "remote", "set-url", "origin", silent)
    with pytest.raises(NoAnswer, match="^git fetch got no answer within 1 seconds$"):
        copy.fetch()


def test_a_push_that_gets_no_answer_stops_the_sync_without_asking_again(
    first: Machine, second: Machine, silent: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    first.put("new.md", "new")
    git(first.home.repo, "config", "remote.origin.pushurl", silent)
    fetches = 0
    fetch = WorkingCopy.fetch

    def counted(self: WorkingCopy) -> None:
        nonlocal fetches
        fetches += 1
        fetch(self)
        # From here on, for the push: on a busy computer, a fetch that works can take longer than this
        patch.setattr(working_copy, "NETWORK_SECONDS", 1)

    with monkeypatch.context() as patch:
        patch.setattr(WorkingCopy, "fetch", counted)
        with pytest.raises(NoAnswer, match="^git push got no answer within 1 seconds$"):
            first.sync()
    assert fetches == 1  # the pull's: not another after the push, which would only wait as long again
    # Once the repo answers again, the next sync pushes what waited
    git(first.home.repo, "config", "--unset", "remote.origin.pushurl")
    first.sync()
    second.sync()
    assert second.notes() == {"new.md": "new"}


def test_without_the_memory_repo_nothing_changes(remote: Path, first: Machine) -> None:
    first.put("build.md", "make")
    remote.rename(remote.with_name("gone"))
    with pytest.raises(GitError, match="git fetch failed"):
        first.sync()
    assert first.files() == {"build.md": "make"}
    # status doesn't need it
    assert first.state().waiting == (Change(note("build.md"), Kind.ADDED, Side.MACHINE),)


def test_what_is_left_in_the_working_copy_isnt_taken_for_the_memory_repos(first: Machine) -> None:
    stray = first.home.repo / "claude-code/repos" / APP / "memory/stray.md"
    stray.parent.mkdir(parents=True)
    stray.write_text("left by a sync that was cut short")
    assert first.state().waiting == ()
    assert first.sync().changes == ()
    assert not stray.exists()


def test_a_link_in_the_memory_repo_is_left_out(first: Machine, second: Machine, remote: Path, tmp_path: Path) -> None:
    copy = machine_sync.open_repo(first.home, URL)
    folder = f"claude-code/repos/{APP}/memory"
    copy.commit({f"{folder}/café.md": b"line\r\n\n", f"{folder}/empty.md": b""}, "Notes", "pc")
    push_link(copy, f"{folder}/link.md", tmp_path / "outside.md")
    outlook = second.look_ahead()
    assert {edit.file: edit.after for edit in outlook.edits if "MEMORY" not in edit.file.path} == {
        note("café.md"): b"line\n\n",
        note("empty.md"): b"",
    }
    assert outlook.left_out == {note("link.md"): "not a regular file"}
    assert second.sync().left_out == outlook.left_out
    assert second.notes() == {"café.md": "line\n\n", "empty.md": ""}
    # Nor does a note of that name go where the link leads, or take its place
    second.put("link.md", "mine")
    assert second.sync().left_out == outlook.left_out
    assert second.notes()["link.md"] == "mine"
    assert not (tmp_path / "outside.md").exists()
    assert is_link(remote, f"{folder}/link.md")


def is_link(remote: Path, path: str) -> bool:
    listed = ["git", f"--git-dir={remote}", "ls-tree", "trunk", "--", path]
    return subprocess.run(listed, check=True, capture_output=True).stdout.startswith(b"120000")


NOTES_LINK, HOME_LINK = {File(APP, "memory/"): LINK}, {File(None, "CLAUDE.md"): LINK}
RULES_LINK, SKILLS_LINK = {File(None, "rules"): LINK}, {File(None, "skills"): LINK}
ALL_HOME_LINKS = HOME_LINK | RULES_LINK | SKILLS_LINK
LOCAL_LINK = {File(APP, "CLAUDE.local.md"): LINK}


@pytest.mark.parametrize(
    ("path", "left_out"),
    [
        ("claude-code", NOTES_LINK | LOCAL_LINK | ALL_HOME_LINKS),
        ("claude-code/home", ALL_HOME_LINKS),
        ("claude-code/home/rules", RULES_LINK),
        ("claude-code/home/skills", SKILLS_LINK),
        ("claude-code/repos", NOTES_LINK | LOCAL_LINK),
        (f"claude-code/repos/{APP}", NOTES_LINK | LOCAL_LINK),
        (f"claude-code/repos/{APP}/memory", NOTES_LINK),
        # Names that Windows and macOS take for the same
        (f"claude-code/repos/{APP}/Memory", NOTES_LINK),
        ("claude-code/home/CLAUDE.md", HOME_LINK),
        (f"claude-code/repos/{APP}/CLAUDE.local.md", LOCAL_LINK),
        ("claude-code/home/rules/work", None),
        ("claude-code/home/skills/release", None),
        ("claude-code/.gitattributes", {}),
    ],
)
def test_nothing_is_synced_through_a_link_in_the_memory_repo(
    first: Machine, second: Machine, remote: Path, tmp_path: Path, path: str, left_out: dict[File, str] | None
) -> None:
    for machine in (first, second):
        add_checkouts(machine, "app")
    first.put("build.md", "make")
    put(first.home.claude, "CLAUDE.md", b"be brief")
    put(first.home.claude, "rules/work/style.md", b"short lines")
    put(first.home.claude, "skills/release/SKILL.md", b"tag it")
    put(first.home.user / "app", "CLAUDE.local.md", b"port 8080")
    first.sync()
    second.sync()
    outside = tmp_path / "outside"
    if path.endswith((".md", ".gitattributes")):
        outside = outside / "file"
        outside.parent.mkdir()
    else:
        put(outside, "theirs.md", b"theirs")
    before = contents(tmp_path / "outside")
    copy = machine_sync.open_repo(first.home, URL)
    if path.endswith("Memory"):
        git(copy.path, "rm", "--quiet", "-r", "--cached", path.replace("Memory", "memory"))
    push_link(copy, path, outside)

    # What was synced earlier isn't taken for deleted, and what is new isn't written there
    held = contents(second.home.claude)
    second.put("new.md", "new")
    put(second.home.claude, "rules/work/new.md", b"new")
    put(second.home.claude, "skills/new/SKILL.md", b"new")
    outlook = second.look_ahead()
    report = second.sync()
    after = contents(second.home.claude)
    assert {name: after[name] for name in held if "MEMORY" not in name} == {
        name: text for name, text in held.items() if "MEMORY" not in name
    }
    assert (second.home.user / "app/CLAUDE.local.md").read_bytes() == b"port 8080"
    assert contents(tmp_path / "outside") == before
    assert is_link(remote, path)
    assert report.left_out == outlook.left_out
    if left_out is None:
        assert any(path.endswith(file.path.split("/new")[0]) for file in report.left_out)
    else:
        assert report.left_out == left_out
    assert second.sync().changes == second.state().waiting == ()


@pytest.mark.parametrize("synced", [True, False])
@pytest.mark.parametrize("leads_somewhere", [True, False])
@pytest.mark.parametrize(
    ("path", "name", "left_out"),
    [
        ("claude-code/home/claude.md", ".claude/CLAUDE.md", HOME_LINK),
        ("claude-code/home/rules/Work", ".claude/rules/work/style.md", {File(None, "rules/work/style.md"): IN_A_LINK}),
        (
            "claude-code/home/skills/Release",
            ".claude/skills/release/SKILL.md",
            {File(None, "skills/release"): LOOK_ALIKE},
        ),
        (f"claude-code/repos/{APP}/claude.local.md", "app/CLAUDE.local.md", LOCAL_LINK),
        (
            f"claude-code/repos/{APP}/memory/Build.md",
            ".claude/projects/app/memory/build.md",
            {note("build.md"): LOOK_ALIKE},
        ),
    ],
)
def test_a_link_is_in_the_way_of_a_file_that_looks_alike(
    first: Machine,
    second: Machine,
    remote: Path,
    tmp_path: Path,
    path: str,
    name: str,
    left_out: dict[File, str],
    leads_somewhere: bool,
    synced: bool,
) -> None:
    for machine in (first, second):
        add_checkouts(machine, "app")
    copy = machine_sync.open_repo(first.home, URL)
    if synced:
        put(first.home.user, name, b"mine")
        first.sync()
        second.sync()
        held = next(line for line in git(copy.path, "ls-files").splitlines() if line.lower().startswith(path.lower()))
        git(copy.path, "update-index", "--force-remove", held)
    outside = tmp_path / "outside"
    outside.mkdir()
    target = outside / "target"
    if leads_somewhere:
        put(outside, "target" if path.endswith(".md") else "target/theirs.md", b"theirs")
    before = contents(outside)
    push_link(copy, path, target)

    put(second.home.user, name, b"mine")
    outlook = second.look_ahead()
    report = second.sync()
    assert (second.home.user / name).read_bytes() == b"mine"
    assert contents(outside) == before
    assert is_link(remote, path)
    assert report.busy == ()
    assert left_out.items() <= report.left_out.items()
    assert report.left_out == outlook.left_out
    assert second.sync().changes == second.state().waiting == ()


@pytest.mark.parametrize("path", ["shared", "shared/across-agents", "shared/across-agents/second.json"])
def test_sharing_is_not_recorded_through_a_link(first: Machine, second: Machine, tmp_path: Path, path: str) -> None:
    outside = tmp_path / "outside"
    put(outside, "home/theirs.md", b"theirs")
    put(outside, "second.json", b"{}")
    before = contents(outside)
    second.scope = replace(second.scope, share_skills=True)
    put(second.home.claude, "skills/release/SKILL.md", b"tag it")
    second.sync()
    target = outside / "second.json" if path.endswith(".json") else outside
    push_link(machine_sync.open_repo(second.home, URL), path, target)
    for sharing in (True, False):
        second.scope = replace(second.scope, share_skills=sharing)
        second.sync()
        assert contents(outside) == before


def test_windows_line_endings_in_the_memory_repo_are_converted_once(first: Machine, second: Machine) -> None:
    first.put("build.md", "make\n")
    first.sync()
    copy = machine_sync.open_repo(first.home, URL)
    folder = f"claude-code/repos/{APP}/memory"
    copy.commit({f"{folder}/build.md": b"make\r\n", f"{folder}/test.md": b"pytest\r\n"}, "By hand", "pc")
    copy.push(private)
    expected = (
        Change(note("build.md"), Kind.CHANGED, Side.MACHINE),
        Change(note("test.md"), Kind.CHANGED, Side.MACHINE),
        Change(note("test.md"), Kind.ADDED, Side.REPO),
    )
    assert first.look_ahead().conflicts == ()
    assert first.state().waiting == first.sync().changes == expected
    assert first.notes() == {"build.md": "make\n", "test.md": "pytest\n"}
    second.sync()
    assert second.notes() == first.notes()
    assert first.sync().changes == second.sync().changes == first.state().waiting == ()


@contextmanager
def memloft_0_2() -> Iterator[None]:
    """Line endings as memloft 0.2.0 made them: it took one CR from a line that ends in CR CR LF."""

    def lf(text: bytes) -> bytes:
        return text.replace(b"\r\n", b"\n")

    with pytest.MonkeyPatch.context() as patch:
        for module in (versions, sync, machine_sync):
            patch.setattr(module, "lf", lf)
        patch.setattr(sync, "recorded_by_0_2", lambda *_: False)
        yield


def test_a_note_whose_lines_end_in_cr_cr_lf_syncs_like_any_other(first: Machine, second: Machine) -> None:
    first.put("build.md", "make\r\r\ntest\r\r\n")
    first.sync()
    assert first.state().waiting == first.sync().changes == ()
    second.sync()
    assert second.notes() == {"build.md": "make\ntest\n"}
    first.put("build.md", "ninja\r\r\n")
    assert first.sync().conflicts == ()
    second.sync()
    assert second.notes() == {"build.md": "ninja\n"}


@pytest.mark.parametrize("ending", ["\r\r\n", "\r\r\r\n"])
@pytest.mark.parametrize("syncs", [1, 2])
@pytest.mark.parametrize("text", ["ninja\n", None])
@pytest.mark.parametrize("changed_by", ["first", "second", "nobody"])
def test_the_update_makes_no_conflict_of_a_note_whose_lines_end_in_cr_cr_lf(
    first: Machine, second: Machine, ending: str, syncs: int, text: str | None, changed_by: str
) -> None:
    first.put("keep.md", "so that the folder isn't empty")
    first.put("build.md", f"make{ending}")
    with memloft_0_2():
        for _ in range(syncs):
            first.sync()
    if changed_by == "first":
        first.put("build.md", text)
    if changed_by == "second":
        second.sync()
        second.put("build.md", text)
        second.sync()
    for machine in (first, second, first):
        assert machine.sync().conflicts == ()
    assert first.state().waiting == second.state().waiting == ()
    expected = "make\n" if changed_by == "nobody" else text
    for machine in (first, second):
        found = machine.notes().get("build.md")
        assert (found and re.sub("\r+\n", "\n", found)) == expected


def test_a_machine_that_stays_on_0_2_shares_a_note_whose_lines_end_in_cr_cr_lf(first: Machine, second: Machine) -> None:
    first.put("build.md", "make\r\r\n")
    for _ in range(2):
        with memloft_0_2():
            assert first.sync().conflicts == ()
        assert second.sync().conflicts == ()
    assert first.notes() == second.notes() == {"build.md": "make\n"}
    first.put("build.md", "ninja\n")
    with memloft_0_2():
        assert first.sync().conflicts == ()
    assert second.sync().conflicts == ()
    assert second.notes() == {"build.md": "ninja\n"}


def test_state_knows_the_memory_repo_as_of_the_last_fetch(first: Machine, second: Machine) -> None:
    first.put("theirs.md", "1")
    first.put("both.md", "1")
    first.sync()
    second.put("ours.md", "2")
    second.put("both.md", "2")
    ours = [Change(note(name), Kind.ADDED, Side.MACHINE) for name in ("both.md", "ours.md")]
    assert second.state() == State(URL, "2026-12-14T18:30:00Z", tuple(ours), ())
    second.look_ahead()  # fetches
    # The second version of both.md isn't listed, since it doesn't exist yet
    assert second.state().waiting == (
        Change(note("both.md"), Kind.CHANGED, Side.MACHINE),
        Change(note("both.md"), Kind.CHANGED, Side.REPO),
        Change(note("ours.md"), Kind.ADDED, Side.MACHINE),
        Change(note("theirs.md"), Kind.ADDED, Side.REPO),
    )


def test_claude_md_syncs_and_conflicts_like_a_note(remote: Path, first: Machine, second: Machine) -> None:
    for machine, text in ((first, "one"), (second, "two")):
        machine.home.claude.mkdir()
        (machine.home.claude / "CLAUDE.md").write_text(text)
    conflict = (File(None, "CLAUDE.md"),)
    first.sync()
    assert second.look_ahead().conflicts == conflict
    assert second.sync().conflicts == second.state().conflicts == first.sync().conflicts == conflict
    both = {"CLAUDE.md": "one", conflict_name("CLAUDE.md", b"two"): "two"}
    assert first.claude_md == second.claude_md == both
    log = ["git", f"--git-dir={remote}", "log", "--format=%s", "-1"]
    assert subprocess.run(log, check=True, capture_output=True).stdout == b"Sync CLAUDE.md\n"


def test_claude_md_comes_back_when_claude_codes_folder_was_started_over(first: Machine) -> None:
    (first.memory()).mkdir(parents=True)
    (first.home.claude / "CLAUDE.md").write_text("be brief")
    first.put("build.md", "make")
    first.sync()
    shutil.rmtree(first.home.claude)
    (first.home.claude).mkdir()
    edits = {str(edit.file): edit.after for edit in first.look_ahead().edits}
    assert edits == {
        "~/.claude/CLAUDE.md": b"be brief",
        f"{APP}: memory/build.md": b"make",
        f"{APP}: memory/MEMORY.md": b"- [build](build.md)\n",
    }
    first.sync()
    assert first.claude_md == {"CLAUDE.md": "be brief"}
    assert first.notes() == {"build.md": "make"}


def test_notes_moved_to_the_cloud_dont_look_like_a_folder_that_was_started_over(first: Machine) -> None:
    first.put("build.md", "make")
    put(first.home.claude, "CLAUDE.md", b"be brief\n")
    put(first.home.claude, "rules/style.md", b"short\n")
    first.sync()
    put_record(first.home.claude, "app", 1, "moved")
    shutil.rmtree(first.memory())
    first.scope = Scope({})
    (first.home.claude / "CLAUDE.md").unlink()
    (first.home.claude / "rules/style.md").unlink()
    gone = {(change.file.path, change.kind) for change in first.sync().changes}
    assert gone == {("CLAUDE.md", Kind.DELETED), ("rules/style.md", Kind.DELETED)}


def skill(name: str) -> File:
    return File(None, f"skills/{name}/SKILL.md")


def test_skills_reach_the_other_machine(first: Machine, second: Machine) -> None:
    for name in ("release", "review"):
        put(first.home.claude, f"skills/{name}/SKILL.md", b"one\r\n")
        sent = (Change(skill(name), Kind.ADDED, Side.MACHINE),)
        assert first.state().waiting == first.sync().changes == sent
        assert last_message(first) == f"Sync skills/{name}/SKILL.md"
    edits = second.look_ahead().edits
    assert [(edit.file, edit.after) for edit in edits] == [
        (skill("release"), b"one\n"),
        (skill("review"), b"one\n"),
    ]
    arrives = tuple(Change(skill(name), Kind.ADDED, Side.REPO) for name in ("release", "review"))
    assert second.state().waiting == second.sync().changes == arrives
    skills = second.home.claude / "skills"
    assert contents(skills) == {"release/SKILL.md": b"one\n", "review/SKILL.md": b"one\n"}

    shutil.rmtree(skills / "release")
    put(skills, "review/SKILL.md", b"two")
    second.sync()
    assert last_message(second) == "Sync 2 skills"
    put(first.home.claude, "skills/review/SKILL.md", b"three")
    assert first.look_ahead().conflicts == first.sync().conflicts == first.state().conflicts == (skill("review"),)
    assert first.state().waiting == ()


def test_a_skill_that_isnt_synced_is_named_before_and_by_the_sync(first: Machine, second: Machine) -> None:
    put(first.home.claude, "skills/release/SKILL.md", b"run run.sh")
    put(first.home.claude, "skills/release/run.sh", b"make")
    left_out = {File(None, "skills/release"): MORE_FILES}
    assert first.state().left_out == first.look_ahead().left_out == first.sync().left_out == left_out
    # Also when it is in the memory repo like that
    copy = machine_sync.open_repo(first.home, URL)
    folder = "claude-code/home/skills/release"
    copy.commit({f"{folder}/SKILL.md": b"run run.sh", f"{folder}/bin/run.sh": b"make"}, "A skill", "pc")
    copy.push(private)
    assert second.look_ahead().left_out == second.sync().left_out == second.state().left_out == left_out
    assert not (second.home.claude / "skills").exists()


def test_a_skills_folder_that_is_a_link_is_left_alone(first: Machine, second: Machine, tmp_path: Path) -> None:
    put(first.home.claude, "skills/release/SKILL.md", b"one")
    first.sync()
    second.sync()
    shutil.rmtree(second.home.claude / "skills")
    dotfiles = tmp_path / "dotfiles"
    put(dotfiles, "mine/SKILL.md", b"mine")
    link(second.home.claude / "skills", dotfiles)
    left_out = {File(None, "skills"): LINK}
    assert second.state().left_out == second.look_ahead().left_out == second.sync().left_out == left_out
    assert second.state().waiting == ()
    assert contents(dotfiles) == {"mine/SKILL.md": b"mine"}
    assert first.sync().changes == ()


def test_rules_reach_the_other_machine(first: Machine, second: Machine) -> None:
    style, git_rule = File(None, "rules/code/style.md"), File(None, "rules/git.md")
    put(first.home.claude, style.path, b"one\r\n")
    sent = (Change(style, Kind.ADDED, Side.MACHINE),)
    assert first.state().waiting == first.sync().changes == sent
    assert last_message(first) == "Sync rules/code/style.md"
    assert [(edit.file, edit.after) for edit in second.look_ahead().edits] == [(style, b"one\n")]
    assert second.state().waiting == second.sync().changes == (Change(style, Kind.ADDED, Side.REPO),)
    assert contents(second.home.claude / "rules") == {"code/style.md": b"one\n"}

    put(second.home.claude, style.path, b"two")
    put(second.home.claude, git_rule.path, b"two")
    put(second.home.claude, "CLAUDE.md", b"two")
    put(second.home.claude, skill("release").path, b"two")
    second.sync()
    assert last_message(second) == "Sync CLAUDE.md, 2 rules and skills/release/SKILL.md"
    put(first.home.claude, style.path, b"three")
    assert first.look_ahead().conflicts == first.sync().conflicts == first.state().conflicts == (style,)
    assert first.state().waiting == ()


def test_a_rules_folder_that_is_a_link_is_left_alone(first: Machine, second: Machine, tmp_path: Path) -> None:
    put(first.home.claude, "rules/style.md", b"one")
    first.sync()
    dotfiles = tmp_path / "dotfiles"
    put(dotfiles, "mine.md", b"mine")
    second.home.claude.mkdir(exist_ok=True)
    link(second.home.claude / "rules", dotfiles)
    left_out = {File(None, "rules"): LINK}
    assert second.state().left_out == second.look_ahead().left_out == second.sync().left_out == left_out
    assert contents(dotfiles) == {"mine.md": b"mine"}
    assert first.sync().changes == ()


def test_the_users_instructions_stay_if_they_arent_to_be_synced(first: Machine) -> None:
    put(first.home.claude, "CLAUDE.md", b"one")
    put(first.home.claude, "rules/style.md", b"one")
    put(first.home.claude, "skills/release/SKILL.md", b"one")
    first.scope = replace(first.scope, instructions=False)
    assert (first.state().waiting, first.look_ahead().edits, first.sync().changes) == ((), (), ())


def test_a_skill_renamed_to_other_upper_and_lower_case_is_never_lost(first: Machine, second: Machine) -> None:
    put(first.home.claude, "skills/release/SKILL.md", b"one")
    first.sync()
    second.sync()
    (first.home.claude / "skills/release").rename(first.home.claude / "skills/Release")
    for machine in (first, second, first, second):
        machine.sync()
        (found,) = contents(machine.home.claude / "skills").items()
        assert (found[0].casefold(), found[1]) == ("release/skill.md", b"one")


def test_what_another_checkout_here_gets_isnt_waiting_in_the_repo(first: Machine, tmp_path: Path) -> None:
    pc = Machine(tmp_path / "pc", "app", "app2")
    pc.put("build.md", "make")
    assert pc.state().waiting == (Change(note("build.md"), Kind.ADDED, Side.MACHINE),)


def everything(machine: Machine) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in machine.home.user.rglob("*") if path.is_file()}


@pytest.mark.parametrize("seed", range(4))
def test_looking_ahead_changes_nothing_and_says_what_the_sync_then_does(
    seed: int, remote: Path, first: Machine, tmp_path: Path
) -> None:
    pc = Machine(tmp_path / "pc", "app", "app2", "app3")
    pick = random.Random(seed)
    texts = ["1\n", "2\n", "---\nname: a\n---\n1\n", None]

    def change_some(machine: Machine) -> None:
        for folder in machine.scope.projects[APP]:
            for name in ("a.md", "b.md", "c.md", "d.md"):
                if pick.random() < 0.5:
                    machine.put(name, pick.choice(texts), folder)

    for _ in range(2):
        change_some(first)
        first.sync()
        change_some(pc)
        pc.sync()
    change_some(first)
    first.sync()
    change_some(pc)

    expected: dict[str | None, dict[str, str]] = {folder: pc.files(folder) for folder in pc.scope.projects[APP]}
    before = commits(remote)
    outlook = pc.look_ahead()
    assert {folder: pc.files(folder) for folder in pc.scope.projects[APP]} == expected
    assert commits(remote) == before

    stored = pc.home.repo / "claude-code/repos" / APP / "memory"
    expected[None] = {path.name: path.read_text() for path in stored.glob("*")}
    for edit in outlook.edits:
        name = edit.file.path.removeprefix("memory/")
        assert expected[edit.folder].get(name, "").encode() == (edit.before or b"")
        if edit.after is None:
            del expected[edit.folder][name]
        else:
            expected[edit.folder][name] = edit.after.decode()
    assert pc.sync().conflicts == outlook.conflicts
    assert {folder: pc.files(folder) for folder in pc.scope.projects[APP]} | {
        None: {path.name: path.read_text() for path in stored.glob("*")}
    } == expected


def test_state_writes_nothing(first: Machine) -> None:
    first.put("build.md", "make")
    before = everything(first)
    first.state()
    assert everything(first) == before


def test_a_machine_that_isnt_set_up_is_told_how(tmp_path: Path) -> None:
    with pytest.raises(NotReady, match="memloft init .* memloft join"):
        machine_sync.open_repo(Home(tmp_path), None)


def test_settings_that_name_another_memory_repo_stop_it(first: Machine) -> None:
    with pytest.raises(NotReady, match="other.git, but this machine was set up with https://example.com/you/memories"):
        machine_sync.open_repo(first.home, "https://example.com/you/other.git")
    assert machine_sync.open_repo(first.home, None).url() == URL


def start_over(remote: Path) -> None:
    WorkingCopy(remote).delete()
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=trunk", str(remote)], check=True)


def init_again(machine: Machine) -> None:
    WorkingCopy(machine.home.repo).delete()
    notes = gather(machine.home.claude_projects, machine.scope.projects)
    setup.init(machine.home, URL, machine.home.config, machine="pc", why_not_private=private, gather=lambda: notes)
    machine.sync()


def test_a_memory_repo_that_was_started_over_deletes_nothing(remote: Path, first: Machine, second: Machine) -> None:
    for name in ("same", "older-there", "only-here"):
        first.put(f"{name}.md", "old")
    put(first.home.claude, "CLAUDE.md", b"be brief")
    put(first.home.claude, "rules/style.md", b"use tabs")
    first.sync()
    second.sync()
    second.put("older-there.md", "new")
    second.sync()

    # The first machine never saw the newer note, and has lost some files since
    start_over(remote)
    first.put("only-here.md", None)
    (first.home.claude / "CLAUDE.md").unlink()
    (first.home.claude / "rules/style.md").unlink()
    init_again(first)

    assert second.look_ahead().conflicts == (note("older-there.md"),)
    assert not [change for change in second.state().waiting if change.kind is Kind.DELETED]
    done = second.sync()
    assert done.started_over and done.conflicts == (note("older-there.md"),)
    expected = {"same.md": "old", "only-here.md": "old", "older-there.md": "old"}
    expected[conflict_name("older-there.md", b"new")] = "new"
    assert second.notes() == expected
    assert second.claude_md == {"CLAUDE.md": "be brief"}
    assert not first.sync().started_over
    assert first.notes() == expected and first.claude_md == {"CLAUDE.md": "be brief"}

    # From then on, a deletion counts again
    first.put("same.md", None)
    first.sync()
    assert not second.sync().started_over
    assert "same.md" not in second.notes()


def test_a_memory_repo_that_is_empty_again_stops_the_sync(remote: Path, first: Machine, second: Machine) -> None:
    first.put("build.md", "make")
    first.put("alone.md", "only there", folder="solo")
    first.scope = replace(first.scope, projects={**first.scope.projects, "github.com/you/solo": ["solo"]})
    first.sync()
    second.sync()
    start_over(remote)
    second.put("test.md", "pytest")
    for command in (second.sync, second.look_ahead, second.state):
        with pytest.raises(GitError, match="the memory repo is empty, or .* rename the folder .* run memloft init"):
            command()
    # As the error says: what only the memory repo had, such as a project that isn't here, is still in there
    assert (second.home.repo / repo_folder("github.com/you/solo") / "alone.md").read_bytes() == b"only there"
    assert commits(remote) == 0
    assert second.notes() == {"build.md": "make", "test.md": "pytest"}
    init_again(second)
    first.sync()
    assert first.notes() == second.notes() == {"build.md": "make", "test.md": "pytest"}


def test_a_git_error_names_the_command_that_failed(first: Machine) -> None:
    copy = machine_sync.open_repo(first.home, URL)
    with pytest.raises(GitError, match="^git commit failed: "):
        copy.commit({"claude-code/home/CLAUDE.md": b"new"}, "A name git refuses", "<>")


def test_a_layout_from_a_newer_memloft_stops_it(first: Machine, second: Machine) -> None:
    copy = machine_sync.open_repo(first.home, URL)
    copy.commit({"memloft.json": json.dumps({"layout": 2}).encode()}, "Newer", "pc")
    copy.push(private)
    second.put("build.md", "make")
    for command in (second.sync, second.look_ahead):
        with pytest.raises(GitError, match="update memloft"):
            command()
    assert second.files() == {"build.md": "make"}


LOCAL = File(APP, "CLAUDE.local.md")


def add_checkouts(machine: Machine, *names: str) -> list[Path]:
    """Real checkouts of the project on a machine."""
    paths = [machine.home.user / name for name in names]
    for path in paths:
        subprocess.run(["git", "init", "--quiet", str(path)], check=True, env=without_git_dir())
    machine.scope = replace(machine.scope, checkouts={APP: [str(path) for path in paths]})
    return paths


def without_git_dir() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name not in ("GIT_DIR", "GIT_INDEX_FILE")}


def last_message(machine: Machine) -> str:
    return git(machine.home.repo, "log", "-1", "--format=%s")


def test_settings_json_stays_as_it_is_on_both_sides(first: Machine, second: Machine) -> None:
    stored = "claude-code/home/settings.json"
    copy = machine_sync.open_repo(first.home, URL)
    copy.commit({stored: b'{"model": "opus"}'}, "An earlier memloft synced it", "pc")
    copy.push(private)
    put(first.home.claude, "settings.json", b'{"hooks": {}}')
    for machine in (first, second):
        state = machine.state()
        assert (state.waiting, state.left_out, machine.look_ahead().edits) == ((), {}, ())
        assert machine.sync().changes == ()
    assert (first.home.claude / "settings.json").read_bytes() == b'{"hooks": {}}'
    assert not (second.home.claude / "settings.json").exists()
    assert git(second.home.repo, "show", f"origin/HEAD:{stored}") == '{"model": "opus"}'


def test_a_memory_folder_that_is_a_link_is_left_out(first: Machine, second: Machine, tmp_path: Path) -> None:
    put(tmp_path / "elsewhere", "private.md", b"private")
    memory = first.home.claude_projects / first.scope.projects[APP][0] / "memory"
    memory.parent.mkdir(parents=True, exist_ok=True)
    link(memory, tmp_path / "elsewhere")
    assert gather(first.home.claude_projects, first.scope.projects).files == {}
    second.put("build.md", "make")
    second.sync()
    for left_out in (first.look_ahead().left_out, first.sync().left_out, first.state().left_out):
        assert left_out == {File(APP, "memory/"): LINK}
    assert first.state().waiting == ()
    assert contents(tmp_path / "elsewhere") == {"private.md": b"private"}


def test_a_projects_claude_local_md_reaches_its_checkout_on_another_machine(first: Machine, second: Machine) -> None:
    (here,), (there,) = add_checkouts(first, "work"), add_checkouts(second, "elsewhere")
    (here / "CLAUDE.local.md").write_bytes(b"mine")
    put(here, ".claude/settings.local.json", b"{}")
    change = Change(LOCAL, Kind.ADDED, Side.MACHINE)
    assert first.state().waiting == (change,)
    assert first.sync().changes == (change,)
    assert last_message(first) == f"Sync the personal files of {APP}"
    assert first.state().waiting == ()

    assert [edit.folder for edit in second.look_ahead().edits] == [str(there.resolve())]
    assert second.state().waiting == (replace(change, origin=Side.REPO),)
    second.sync()
    assert (there / "CLAUDE.local.md").read_bytes() == b"mine"
    assert not (there / ".claude").exists()


def test_a_conflict_in_a_checkouts_file_waits(first: Machine, second: Machine) -> None:
    for machine, text in ((first, b"1"), (second, b"2")):
        (path,) = add_checkouts(machine, "work")
        (path / "CLAUDE.local.md").write_bytes(text)
    first.sync()
    assert second.look_ahead().conflicts == (LOCAL,)
    assert second.sync().conflicts == second.state().conflicts == (LOCAL,)


def test_a_folder_named_like_a_note_in_the_memory_repo_is_left_alone_in_status_and_diff(
    first: Machine,
) -> None:
    first.put("build.md", "mine")
    first.put("MEMORY.md", "- [build](build.md)\n")
    copy = machine_sync.open_repo(first.home, URL)
    folder = f"claude-code/repos/{APP}/memory"
    copy.commit({f"{folder}/build.md/note.md": b"repo\n"}, "A folder named like a note", "pc")
    copy.push(private)
    left_out = {
        File(APP, "memory/build.md"): "not a regular file",
        File(APP, "memory/build.md/note.md"): "not a regular file",
    }
    outlook = first.look_ahead()
    assert outlook.edits == () and left_out.items() <= outlook.left_out.items()
    state = first.state()
    assert state.waiting == () and left_out.items() <= state.left_out.items()
    report = first.sync()
    assert report.changes == () and left_out.items() <= report.left_out.items()


def test_what_isnt_synced_is_named_before_and_by_the_sync(first: Machine) -> None:
    (path,) = add_checkouts(first, "work")
    (path / "CLAUDE.local.md").write_bytes(b"the project's")
    subprocess.run(["git", "-C", str(path), "add", "--force", "CLAUDE.local.md"], check=True, env=without_git_dir())
    put(first.home.claude, "skills/deploy/SKILL.md", b"run it")
    put(first.home.claude, "skills/deploy/run.sh", b"run")
    first.put("deeper/note.md", "one")
    first.put("data.json", "{}")
    first.put("MEMORY.md", "Always use tabs.\n")
    left_out = first.look_ahead().left_out
    assert {file: why for file, why in left_out.items() if file.path.startswith("memory/")} == {
        File(APP, "memory/data.json"): NOT_MD,
        File(APP, "memory/MEMORY.md"): OWN_TEXT,
    }
    assert {File(None, "skills/deploy"), LOCAL} < left_out.keys()
    assert first.sync().left_out == left_out
    assert first.state().waiting == ()


def test_a_note_in_a_folder_inside_the_memory_folder_reaches_the_other_machine(first: Machine, second: Machine) -> None:
    first.put("deeper/notes/build.md", "make")
    added = Change(note("deeper/notes/build.md"), Kind.ADDED, Side.MACHINE)
    assert first.state().waiting == (added,)
    assert first.sync().changes == (added,)
    assert [(edit.file, edit.before, edit.after) for edit in second.look_ahead().edits] == [
        (note("deeper/notes/build.md"), None, b"make")
    ]
    assert second.state().waiting == (replace(added, origin=Side.REPO),)
    assert second.sync().changes == (replace(added, origin=Side.REPO),)
    assert (second.memory() / "deeper/notes/build.md").read_bytes() == b"make"
    assert second.state().waiting == ()


@pytest.mark.parametrize("seed", range(6))
def test_looking_ahead_at_personal_files_says_what_the_sync_then_does(
    seed: int, first: Machine, second: Machine
) -> None:
    pick = random.Random(seed)
    checkouts = {id(first): add_checkouts(first, "one"), id(second): add_checkouts(second, "one", "two", "three")}

    def change_some(machine: Machine) -> None:
        for checkout in checkouts[id(machine)]:
            if pick.random() < 0.5:
                (checkout / "CLAUDE.local.md").write_bytes(pick.choice([b"1\n", b"2\n", b"3\n"]))
            elif pick.random() < 0.3:
                (checkout / "CLAUDE.local.md").unlink(missing_ok=True)

    for machine in (first, second, first, second, first):
        change_some(machine)
        if machine is second:
            machine.sync()
        else:
            first.sync()
    change_some(second)

    stored = second.home.repo / "claude-code"
    texts = {None: stored / "repos" / APP}
    for checkout in checkouts[id(second)]:
        texts[str(checkout.resolve())] = checkout  # type: ignore[index]

    def local_files() -> dict[tuple[str | None, str], bytes]:
        return {(at, path.name): path.read_bytes() for at, folder in texts.items() for path in folder.glob("*.md")}

    outlook = second.look_ahead()
    expected = local_files()
    for edit in outlook.edits:
        if edit.after is None:
            del expected[edit.folder, edit.file.path]
        else:
            expected[edit.folder, edit.file.path] = edit.after
    done = second.sync()

    assert local_files() == expected
    assert done.conflicts == outlook.conflicts


def test_an_agent_that_is_off_is_left_alone_and_then_goes_on_from_the_last_sync(
    remote: Path, first: Machine, second: Machine
) -> None:
    names = ("both", "here", "there", "gone-here", "gone-there", "same")
    for name in names:
        first.put(f"{name}.md", "old")
    put(first.home.claude, "CLAUDE.md", b"old\n")
    put(first.home.claude, "rules/style.md", b"old\n")
    put(first.home.claude, "skills/release/SKILL.md", b"old\n")
    first.sync()
    second.sync()

    # While it is off on the second machine, both go on
    on, second.scope = second.scope, replace(second.scope, agents=())
    for machine, texts in (
        (first, {"both": "first", "there": "new", "gone-there": None}),
        (second, {"both": "second", "here": "new", "gone-here": None}),
    ):
        for name, text in texts.items():
            machine.put(f"{name}.md", text)
    put(second.home.claude, "CLAUDE.md", b"new\n")
    (second.home.claude / "rules/style.md").unlink()
    first.sync()
    here, there = contents(second.home.claude), commits(remote)
    for _ in range(2):
        state, outlook = second.state(), second.look_ahead()
        assert (state.waiting, state.conflicts, state.left_out) == ((), (), {})
        assert (outlook.edits, outlook.conflicts) == ((), ())
        assert second.sync() == Report((), (), {}, ())
    assert contents(second.home.claude) == here and commits(remote) == there

    second.scope = on
    assert len(second.sync().conflicts) == 1
    first.sync()
    merged = {"both.md": "first", conflict_name("both.md", b"second"): "second"}
    merged |= {"here.md": "new", "there.md": "new", "same.md": "old"}
    assert second.notes() == first.notes() == merged
    for machine in (first, second):
        assert machine.claude_md == {"CLAUDE.md": "new\n"}
        assert not (machine.home.claude / "rules/style.md").exists()
        assert contents(machine.home.claude / "skills") == {"release/SKILL.md": b"old\n"}


def test_folders_a_later_memloft_adds_stay_as_they_are(
    remote: Path, first: Machine, second: Machine, tmp_path: Path
) -> None:
    def stored() -> dict[str, bytes]:
        other.pull()
        return {name: text for name, text in contents(other.path).items() if name in LATER}

    later = WorkingCopy(tmp_path / "later")
    later.clone(URL)
    later.commit(LATER, "Add what a later memloft knows", "later")
    later.push(private)
    other = WorkingCopy(tmp_path / "other")
    other.clone(URL)

    put(first.home.claude, "CLAUDE.md", b"be brief\n")
    put(first.home.claude, "rules/style.md", b"use tabs\n")
    put(first.home.claude, "skills/release/SKILL.md", b"tag it\n")
    first.put("build.md", "make")
    first.put("test.md", "pytest")
    for machine in (first, second, first):
        assert not machine.sync().left_out
        assert stored() == LATER
    # A conflict, and then everything the two know of the project deleted
    first.put("build.md", "ninja")
    second.put("build.md", "bazel")
    first.sync()
    assert len(second.sync().conflicts) == 1
    assert stored() == LATER
    for name in second.notes():
        second.put(name, None)
    second.sync()
    first.sync()
    assert first.notes() == second.notes() == {}
    assert stored() == LATER

    for machine in (first, second):
        state = machine.state()
        assert (state.waiting, state.conflicts, state.left_out) == ((), (), {})
        here = contents(machine.home.claude)
        assert not [name for name, text in here.items() if b"later" in text]


class NoPullRequests:
    """The memory repo's host without gh: nothing says which pull requests are open, and none can be opened."""

    def open_pull_requests(self, _: str) -> dict[str, str]:
        raise PullRequestError("no gh")

    def create(self, *_: str) -> str:
        raise PullRequestError("no gh")


def consolidated(machine: Machine, changes: dict[str, str]) -> tuple[int, list[str]]:
    """How often Claude Code was asked, and the notes it was said to keep. changes is what it proposes."""
    asked: list[str] = []
    kept: list[str] = []

    def ask(question: str) -> object:
        asked.append(question)
        return {"changes": [{"path": path, "content": text, "reason": "why"} for path, text in changes.items()]}

    try:
        consolidate.run(
            machine.home,
            URL,
            machine="pc",
            agents=["claude-code"],
            instructions=True,
            share_skills=False,
            why_not_private=private,
            asked="Claude Code",
            ask=lambda: ask,
            pull_requests=NoPullRequests(),
            starting=lambda _: None,
            keeping=kept.extend,
            now=NOW,
        )
    except consolidate.ConsolidateError:
        assert changes  # its branch is pushed, with no pull request
    return len(asked), kept


@pytest.mark.parametrize("proposes", [False, True], ids=["no changes", "another change"])
@pytest.mark.parametrize("what", ["note", "CLAUDE.md", "CLAUDE.local.md", "skill", "rule"])
def test_what_one_side_deleted_stays_for_good_once_consolidation_keeps_it(
    remote: Path, second: Machine, tmp_path: Path, what: str, proposes: bool
) -> None:
    checkout = tmp_path / "work"
    without_git_dir = {name: value for name, value in os.environ.items() if name not in ("GIT_DIR", "GIT_INDEX_FILE")}
    subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, env=without_git_dir)
    second.scope = replace(second.scope, checkouts={APP: [str(checkout)]})
    second.put("lint.md", "Run ruff.")
    path, here, file = {
        "note": (f"{repo_folder(APP)}/lint.md", second.memory() / "lint.md", note("lint.md")),
        "CLAUDE.md": (CLAUDE_MD, second.home.claude / "CLAUDE.md", File(None, "CLAUDE.md")),
        "CLAUDE.local.md": (
            f"{project_folder(APP)}/CLAUDE.local.md",
            checkout / "CLAUDE.local.md",
            File(APP, "CLAUDE.local.md"),
        ),
        "skill": (
            "claude-code/home/skills/release/SKILL.md",
            second.home.claude / "skills/release/SKILL.md",
            skill("release"),
        ),
        "rule": (
            "claude-code/home/rules/code/style.md",
            second.home.claude / "rules/code/style.md",
            File(None, "rules/code/style.md"),
        ),
    }[what]
    here.parent.mkdir(parents=True, exist_ok=True)
    here.write_bytes(b"Use tabs.")
    second.sync()
    # As another machine's sync would
    other = WorkingCopy(tmp_path / "other")
    other.clone(URL)
    other.commit({path: None}, "Delete", "other")
    other.push(private)
    here.write_bytes(b"Use spaces.")
    assert second.sync().conflicts == second.state().conflicts == (file,)

    assert consolidated(second, {f"{repo_folder(APP)}/new.md": "New."} if proposes else {}) == (1, [path])
    assert second.state().conflicts == second.sync().conflicts == ()
    assert here.read_bytes() == b"Use spaces."
    if not proposes:  # else the branch it pushed has to be merged first
        assert consolidated(second, {}) == (0, [])

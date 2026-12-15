"""Whole syncs with real git: each machine is a home folder, and the memory repo a bare repo on this disk."""

import json
import random
import shutil
import subprocess
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import URL

from memloft import files, machine_sync, setup
from memloft.git import GitError
from memloft.home import Home
from memloft.machine_sync import Change, File, Kind, NotReady, Outlook, Report, Scope, State
from memloft.notes import gather
from memloft.sync import Side
from memloft.versions import conflict_name
from memloft.working_copy import git

APP = "github.com/you/app"
NOW = datetime(2026, 12, 14, 18, 30, tzinfo=UTC)


class Machine:
    """A user's home folder, set up with the memory repo, with one or more checkouts of one project."""

    def __init__(self, user: Path, *folders: str, first: bool = False) -> None:
        self.home = Home(user)
        self.scope = Scope({APP: list(folders or ("app",))})
        user.mkdir()
        if first:
            notes = gather(self.home.claude_projects, {})
            setup.init(self.home, URL, self.home.config, machine="pc", why_not_private=private, gather=lambda: notes)
        else:
            setup.join(self.home, URL, self.home.config, why_not_private=private)
        self.sync()

    def sync(self, check: Callable[[str], str | None] | None = None) -> Report:
        copy = machine_sync.open_repo(self.home, URL)
        return machine_sync.sync(
            self.home, copy, self.scope, machine="pc", why_not_private=check or private, now=lambda: NOW
        )

    def state(self) -> State:
        return machine_sync.state(self.home, machine_sync.open_repo(self.home, URL), self.scope)

    def look_ahead(self) -> Outlook:
        return machine_sync.look_ahead(self.home, machine_sync.open_repo(self.home, URL), self.scope)

    def memory(self, folder: str = "app") -> Path:
        return self.home.claude_projects / folder / "memory"

    def put(self, name: str, text: str | None, folder: str = "app") -> None:
        path = self.memory(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(text.encode())

    @property
    def claude_md(self) -> dict[str, str]:
        return {path.name: path.read_bytes().decode() for path in self.home.claude.glob("*.md")}

    def files(self, folder: str = "app") -> dict[str, str]:
        return {path.name: path.read_bytes().decode() for path in self.memory(folder).glob("*")}

    def notes(self, folder: str = "app") -> dict[str, str]:
        return {name: text for name, text in self.files(folder).items() if name != "MEMORY.md"}


@pytest.fixture
def first(remote: Path, tmp_path: Path) -> Machine:
    return Machine(tmp_path / "first", first=True)


@pytest.fixture
def second(first: Machine, tmp_path: Path) -> Machine:
    return Machine(tmp_path / "second")


def private(_: str) -> str | None:
    return None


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
        assert second.notes() == first.notes() == ({} if text is None else {"build.md": text})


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


def test_memory_md_lists_the_notes_after_a_sync(first: Machine, second: Machine) -> None:
    first.put("build.md", "---\nname: Build\ndescription: use make\n---\n")
    first.put("MEMORY.md", "- [old](gone.md) - hook\n")
    first.sync()
    second.sync()
    assert first.files()["MEMORY.md"] == second.files()["MEMORY.md"] == "- [Build](build.md) — use make\n"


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


def test_a_link_in_the_memory_repo_is_left_out(first: Machine, second: Machine) -> None:
    copy = machine_sync.open_repo(first.home, URL)
    folder = f"claude-code/repos/{APP}/memory"
    copy.commit({f"{folder}/café.md": b"line\r\n\n", f"{folder}/empty.md": b""}, "Notes", "pc")
    blob = git(copy.path, "rev-parse", f"HEAD:{folder}/café.md")
    git(copy.path, "update-index", "--add", "--cacheinfo", f"120000,{blob},{folder}/link.md")
    identity = ("-c", "user.name=a", "-c", "user.email=a@b", "-c", "commit.gpgSign=false")
    git(copy.path, *identity, "commit", "--quiet", "-m", "A link")
    copy.push(private)
    outlook = second.look_ahead()
    assert {edit.file: edit.after for edit in outlook.edits if "MEMORY" not in edit.file.path} == {
        note("café.md"): b"line\r\n\n",
        note("empty.md"): b"",
    }
    assert outlook.left_out == {note("link.md"): "not a regular file"}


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
    # The sync puts a dropped machine: field back
    texts = ["1\n", "2\n", "---\nmachine: pc\n---\n1\n", "---\nname: a\n---\n1\n", None]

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


def test_a_layout_from_a_newer_memloft_stops_it(first: Machine, second: Machine) -> None:
    copy = machine_sync.open_repo(first.home, URL)
    copy.commit({"memloft.json": json.dumps({"layout": 2}).encode()}, "Newer", "pc")
    copy.push(private)
    second.put("build.md", "make")
    for command in (second.sync, second.look_ahead):
        with pytest.raises(GitError, match="update memloft"):
            command()
    assert second.files() == {"build.md": "make"}

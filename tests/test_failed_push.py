"""Whole syncs whose push fails, or that are cut off: what had arrived by then is no change of this machine's, and what
it still has to send isn't taken for synced."""

import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import APP, NOW, URL, Machine, private
from test_machine_sync import init_again, note, start_over
from test_skills import put

from memloft import files, machine_sync, manifest
from memloft.git import GitError
from memloft.machine_sync import Change, File, Kind
from memloft.manifest import Manifest
from memloft.sync import Side
from memloft.versions import conflict_name
from memloft.working_copy import git

Check = Callable[[str], str | None]


def meanwhile(act: Callable[[], object]) -> Check:
    """A check that the repo is private, during which another machine gets its push in first, once."""
    waiting = [act]

    def check(_: str) -> str | None:
        if waiting:
            waiting.pop()()
        return None

    return check


def fail(machine: Machine) -> None:
    """A sync whose push doesn't happen."""
    with pytest.raises(GitError, match="can't tell"):
        machine.sync(lambda _: "memloft can't tell whether the memory repo is private")


def share(name: str, text: str, *machines: Machine) -> None:
    machines[0].put(name, text)
    for machine in machines:
        machine.sync()


def send(machine: Machine, name: str, text: str | None) -> None:
    machine.put(name, text)
    machine.sync()


@pytest.mark.parametrize("then", ["bazel", None])
def test_a_note_the_other_machine_changed_twice_is_no_conflict(
    first: Machine, second: Machine, then: str | None
) -> None:
    share("build.md", "make", first, second)
    send(second, "build.md", "ninja")
    first.put("a.md", "so that there is something to push")
    assert first.sync(meanwhile(lambda: send(second, "build.md", then))).conflicts == ()
    assert first.notes().get("build.md") == then
    assert len(first.notes()) == (1 if then is None else 2)


@pytest.mark.parametrize("then", ["bazel", None])
def test_a_note_that_arrived_before_a_failed_push_is_no_conflict_later(
    first: Machine, second: Machine, then: str | None
) -> None:
    share("build.md", "make", first, second)
    send(second, "build.md", "ninja")
    first.put("a.md", "so that there is something to push")
    fail(first)
    assert first.state().waiting == (Change(note("a.md"), Kind.ADDED, Side.MACHINE),)
    send(second, "build.md", then)
    assert first.sync().conflicts == ()
    assert first.notes().get("build.md") == then
    assert len(first.notes()) == (1 if then is None else 2)


def test_a_deletion_that_arrived_before_a_failed_push_isnt_this_machines(first: Machine, second: Machine) -> None:
    share("build.md", "make", first, second)
    send(second, "build.md", None)
    first.put("a.md", "so that there is something to push")
    fail(first)
    send(second, "build.md", "ninja")
    assert first.sync().conflicts == ()
    assert first.notes()["build.md"] == "ninja"


def test_a_note_that_arrived_with_windows_line_endings_is_no_conflict_later(first: Machine, second: Machine) -> None:
    # The sync converts it in the repo, and that isn't a change to what it says
    share("build.md", "make\n", first, second)
    copy = machine_sync.open_repo(second.home, URL)
    copy.commit({f"claude-code/repos/{APP}/memory/build.md": b"ninja\r\n"}, "By hand", "pc")
    copy.push(private)
    fail(first)
    second.sync()
    send(second, "build.md", "bazel\n")
    assert first.sync().conflicts == ()
    assert first.notes() == {"build.md": "bazel\n"}


@pytest.mark.parametrize("folder", [".copilot", ".agents"])
def test_what_arrived_in_another_agents_new_folder_is_no_conflict_later(
    first: Machine, second: Machine, folder: str
) -> None:
    name = {".copilot": ".copilot/copilot-instructions.md", ".agents": ".agents/skills/release/SKILL.md"}[folder]
    for machine in (first, second):
        (machine.home.user / ".copilot").mkdir()
        machine.scope = replace(machine.scope, agents=("claude-code", "copilot-cli"))
    put(second.home.user, name, b"one\n")
    second.sync()
    first.put("a.md", "so that there is something to push")
    fail(first)
    put(second.home.user, name, b"two\n")
    second.sync()
    assert first.sync().conflicts == ()
    assert (first.home.user / name).read_bytes() == b"two\n"


def test_what_this_machine_changed_still_goes_out(first: Machine, second: Machine) -> None:
    for name in ("changed.md", "deleted.md"):
        share(name, "old", first, second)
    first.put("changed.md", "new")
    first.put("deleted.md", None)
    first.put("added.md", "new")
    waiting = (
        Change(note("added.md"), Kind.ADDED, Side.MACHINE),
        Change(note("changed.md"), Kind.CHANGED, Side.MACHINE),
        Change(note("deleted.md"), Kind.DELETED, Side.MACHINE),
    )
    for _ in range(2):
        fail(first)
        assert first.state().waiting == waiting
    assert first.sync(meanwhile(lambda: send(second, "b.md", "second"))).changes == (
        waiting[0],
        Change(note("b.md"), Kind.ADDED, Side.REPO),
        *waiting[1:],
    )
    second.sync()
    assert first.notes() == second.notes() == {"added.md": "new", "b.md": "second", "changed.md": "new"}


@pytest.mark.parametrize("later", [False, True], ids=["the same sync", "a later sync"])
def test_a_second_version_that_wasnt_pushed_isnt_deleted(first: Machine, second: Machine, later: bool) -> None:
    share("build.md", "make", first, second)
    send(second, "build.md", "ninja")
    first.put("build.md", "bazel")
    both = {"build.md": "just", conflict_name("build.md", b"bazel"): "bazel"}
    if later:
        fail(first)
        send(second, "build.md", "just")
        report = first.sync()
    else:
        report = first.sync(meanwhile(lambda: send(second, "build.md", "just")))
    assert report.conflicts == first.state().conflicts == (note("build.md"),)
    second.sync()
    assert first.notes() == second.notes() == both


@pytest.mark.parametrize("sends", ["app", "app2"])
@pytest.mark.parametrize("later", [False, True], ids=["the same sync", "a later sync"])
def test_what_one_checkout_got_from_another_isnt_in_the_repo_yet(
    first: Machine, second: Machine, tmp_path: Path, sends: str, later: bool
) -> None:
    pc = Machine(tmp_path / "pc", "app", "app2")
    for name in ("changed.md", "deleted.md"):
        share(name, "old", pc, second)
    pc.put("added.md", "new", sends)
    pc.put("changed.md", "new", sends)
    pc.put("deleted.md", None, sends)
    if later:
        fail(pc)
        assert pc.notes("app") == pc.notes("app2") == {"added.md": "new", "changed.md": "new"}
        send(second, "b.md", "second")
        report = pc.sync()
    else:
        report = pc.sync(meanwhile(lambda: send(second, "b.md", "second")))
    assert report.conflicts == ()
    second.sync()
    expected = {"added.md": "new", "b.md": "second", "changed.md": "new"}
    assert pc.notes("app") == pc.notes("app2") == second.notes() == expected


def test_a_note_kept_before_a_failed_push_is_still_a_conflict_later(first: Machine, second: Machine) -> None:
    share("build.md", "make", first, second)
    send(second, "build.md", "ninja")
    first.put("build.md", None)
    first.put("a.md", "so that there is something to push")
    fail(first)
    assert first.state().conflicts == first.sync().conflicts == first.state().conflicts == (note("build.md"),)
    assert first.notes()["build.md"] == "ninja"


def test_starting_again_forgets_no_conflict_between_two_checkouts(
    first: Machine, second: Machine, tmp_path: Path
) -> None:
    pc = Machine(tmp_path / "pc", "app", "app2")
    share("build.md", "make", pc)
    pc.put("build.md", "ninja", "app")
    pc.put("build.md", None, "app2")
    assert pc.sync(meanwhile(lambda: send(second, "b.md", "second"))).conflicts == (note("build.md"),)
    assert pc.state().conflicts == (note("build.md"),)


@pytest.mark.parametrize("later", [False, True], ids=["the same sync", "a later sync"])
def test_a_memory_repo_that_was_started_over_is_still_said(
    remote: Path, first: Machine, second: Machine, later: bool
) -> None:
    share("build.md", "make", first, second)
    start_over(remote)
    init_again(first)
    send(first, "arrives.md", "one")
    second.put("a.md", "so that there is something to push")
    if later:
        fail(second)
        send(first, "arrives.md", "two")
        report = second.sync()
    else:
        report = second.sync(meanwhile(lambda: send(first, "arrives.md", "two")))
    assert report.started_over and report.conflicts == ()
    assert second.notes() == {"a.md": "so that there is something to push", "arrives.md": "two", "build.md": "make"}
    assert not second.sync().started_over


def test_a_failed_push_leaves_the_time_of_the_last_sync_and_knows_the_repos_commit(
    remote: Path, first: Machine, second: Machine
) -> None:
    send(second, "build.md", "make")
    first.put("a.md", "so that there is something to push")
    copy = machine_sync.open_repo(first.home, URL)
    with pytest.raises(GitError):
        machine_sync.sync(
            first.home,
            copy,
            first.scope,
            machine="first",
            why_not_private=lambda _: "it is public",
            now=lambda: NOW.replace(year=2027),
        )
    assert first.state().last_sync == "2026-12-14T18:30:00Z"
    # The commit that brought build.md is taken back: that deletes it nowhere
    subprocess.run(["git", f"--git-dir={remote}", "update-ref", "refs/heads/trunk", "trunk~1"], check=True)
    assert manifest.load(first.home.manifest, URL).commit == copy.upstream()
    report = first.sync()
    assert report.started_over
    assert first.notes() == {"a.md": "so that there is something to push", "build.md": "make"}


def test_a_note_that_was_busy_before_a_failed_push_keeps_both_versions(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    share("build.md", "make", first, second)
    second.put("new.md", "theirs")
    send(second, "build.md", "ninja")
    first.put("a.md", "so that there is something to push")
    write = files.replace_unchanged

    def written_to(path: Path, before: bytes | None, after: bytes | None) -> bool:
        if first.memory() in path.parents and path.name in ("build.md", "new.md"):
            path.write_bytes(b"mine")
        return write(path, before, after)

    with monkeypatch.context() as patch:
        patch.setattr(files, "replace_unchanged", written_to)
        fail(first)
    assert first.sync().conflicts == (note("build.md"), note("new.md"))
    second.sync()
    expected = {"a.md": "so that there is something to push", "build.md": "ninja", "new.md": "theirs"}
    expected |= {conflict_name(name, b"mine"): "mine" for name in ("build.md", "new.md")}
    assert first.notes() == second.notes() == expected


@pytest.mark.parametrize("saves", [0, 1], ids=["before the push", "after the push"])
def test_a_sync_cut_off_when_it_saves_is_finished_by_the_next(
    first: Machine, second: Machine, monkeypatch: pytest.MonkeyPatch, saves: int
) -> None:
    for name in ("deleted.md", "gone.md"):
        share(name, "old", first, second)
    second.put("arrives.md", "one")
    send(second, "gone.md", None)
    first.put("deleted.md", None)
    first.put("a.md", "first")
    save = manifest.save
    done: list[Path] = []

    def cut_off(path: Path, last: Manifest) -> None:
        if len(done) == saves:
            raise OSError("the computer was turned off")
        done.append(path)
        save(path, last)

    with monkeypatch.context() as patch:
        patch.setattr(manifest, "save", cut_off)
        with pytest.raises(OSError, match="turned off"):
            first.sync()
    report = first.sync()
    assert report.conflicts == () and not report.started_over
    second.sync()
    assert first.notes() == second.notes() == {"a.md": "first", "arrives.md": "one"}
    assert first.state().waiting == second.state().waiting == ()


def test_an_own_file_and_a_skill_that_arrived_before_a_failed_push_are_no_conflict_later(
    first: Machine, second: Machine
) -> None:
    def write(text: bytes) -> None:
        for name in ("CLAUDE.md", "rules/code/style.md", "skills/release/SKILL.md"):
            put(second.home.claude, name, text)
        second.sync()

    write(b"one\n")
    first.sync()
    write(b"two\n")
    first.put("a.md", "so that there is something to push")
    fail(first)
    write(b"three\n")
    report = first.sync()
    assert report.conflicts == ()
    assert Change(File(None, "CLAUDE.md"), Kind.CHANGED, Side.REPO) in report.changes
    assert (first.home.claude / "skills/release/SKILL.md").read_bytes() == b"three\n"
    assert git(first.home.repo, "status", "--short") == ""

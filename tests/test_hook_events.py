"""What each event does, with the syncing itself made up. test_cli.py runs the hooks for real."""

import json
import os
from collections.abc import Callable
from pathlib import Path

import pytest
from test_skills import link

from memloft import hook_state
from memloft.git import GitError
from memloft.home import Home
from memloft.hook_events import MOST_NAMES, Answer, Event, Work, describe, fingerprint, handle, read_event, to_json
from memloft.hook_state import FORGET_SECONDS, Arrival, State, update
from memloft.machine_sync import Change, File, Kind, Report
from memloft.sync import Side

APP = "github.com/you/app"
OTHER = "github.com/you/other"
NOW = 1_800_000_000.0
MINUTE = 60.0


def note(name: str, project: str = APP) -> File:
    return File(project, f"memory/{name}")


def arrives(*names: str, project: str = APP, kind: Kind = Kind.ADDED) -> Report:
    return Report(tuple(Change(note(name, project), kind, Side.REPO) for name in names), (), {}, ())


NOTHING = arrives()


class Machine:
    """A machine whose syncs do what the test says."""

    def __init__(self, user: Path) -> None:
        self.home = Home(user)
        self.home.repo.mkdir(parents=True)
        self.syncs = 0
        self.looks = 0
        self.result: Report | Exception = NOTHING
        self.changed = False
        self.mark = "a"
        self.while_syncing: Callable[[], None] = lambda: None

    def sync(self) -> Report:
        self.syncs += 1
        self.while_syncing()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def has_changes(self) -> bool:
        self.looks += 1
        return self.changed

    def event(self, name: str, at: float = 0, session: str = "one", folder: str = APP) -> Answer:
        """An event that many minutes after the start. The folder is named after its project."""
        work = Work(self.sync, self.has_changes, lambda: self.mark, lambda folder: folder)
        return handle(Event(name, session, folder), self.home, work, pull_seconds=15 * MINUTE, now=NOW + at * MINUTE)


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def test_a_session_pulls_when_it_starts_however_recent_the_last_pull(machine: Machine) -> None:
    machine.event("SessionStart")
    machine.event("SessionStart", 1)
    assert machine.syncs == 2


def test_a_message_pulls_only_once_the_last_pull_is_old_enough(machine: Machine) -> None:
    machine.event("SessionStart")
    machine.event("UserPromptSubmit", 14.9)
    assert machine.syncs == 1
    machine.event("UserPromptSubmit", 15)
    assert machine.syncs == 2
    machine.event("UserPromptSubmit", 16, session="two")  # every session on the machine shares the pull
    assert machine.syncs == 2


def test_a_clock_set_back_doesnt_stop_the_pulls(machine: Machine) -> None:
    machine.event("SessionStart", 600)
    machine.event("UserPromptSubmit", 0)
    assert machine.syncs == 2


def test_claude_is_told_what_arrived_once(machine: Machine) -> None:
    machine.result = arrives("build.md")
    said = machine.event("SessionStart").for_claude
    assert said and "new: build.md." in said
    machine.result = arrives("test.md", kind=Kind.CHANGED)
    said = machine.event("UserPromptSubmit", 15).for_claude
    assert said and "changed: test.md." in said and "build.md" not in said
    assert machine.event("UserPromptSubmit", 16) == Answer()


def test_what_a_push_or_another_session_brought_in_is_told_at_the_next_message(machine: Machine) -> None:
    machine.event("SessionStart")
    machine.event("SessionStart", session="two")
    machine.changed = True
    machine.result = arrives("build.md")
    assert machine.event("Stop", 1) == Answer()  # saying it here would make Claude go on
    for session in ("one", "two"):
        said = machine.event("UserPromptSubmit", 2, session=session).for_claude
        assert said and "build.md" in said
    assert hook_state.load(machine.home.hook_state).arrivals == ()


def test_a_session_isnt_told_about_other_projects_or_what_came_before_it(machine: Machine) -> None:
    machine.event("SessionStart")
    machine.result = arrives("build.md")
    assert machine.event("UserPromptSubmit", 15, folder=OTHER).for_claude is None
    machine.result = NOTHING
    assert machine.event("SessionStart", 16, session="new") == Answer()


@pytest.mark.parametrize("path", ["CLAUDE.md", "rules/code/style.md"])
def test_every_session_is_told_about_the_users_instructions(machine: Machine, path: str) -> None:
    machine.result = Report((Change(File(None, path), Kind.CHANGED, Side.REPO),), (), {}, ())
    said = machine.event("SessionStart", folder=OTHER).for_claude
    assert said and f"changed: ~/.claude/{path}." in said


def test_notes_this_machine_sent_arent_news(machine: Machine) -> None:
    machine.result = Report((Change(note("build.md"), Kind.ADDED, Side.MACHINE),), (), {}, ())
    assert machine.event("SessionStart") == Answer()


def test_a_turn_that_changed_no_note_only_looks_at_the_fingerprint(machine: Machine) -> None:
    machine.event("Stop")
    assert (machine.looks, machine.syncs) == (1, 0)
    machine.event("Stop", 1)
    assert (machine.looks, machine.syncs) == (1, 0)
    machine.mark, machine.changed = "b", True
    machine.event("Stop", 2)
    assert (machine.looks, machine.syncs) == (2, 1)
    machine.event("Stop", 3)
    assert (machine.looks, machine.syncs) == (2, 1)


def test_a_note_that_changes_during_the_push_is_taken_by_the_next_turn(machine: Machine) -> None:
    machine.changed = True
    machine.while_syncing = lambda: setattr(machine, "mark", "b")
    machine.event("Stop")
    machine.event("Stop", 1)
    assert machine.syncs == 2


def test_a_push_counts_as_a_pull(machine: Machine) -> None:
    machine.changed = True
    machine.event("Stop")
    machine.event("UserPromptSubmit", 14)
    assert machine.syncs == 1


def test_a_failed_pull_is_said_and_not_tried_on_every_message(machine: Machine) -> None:
    machine.result = GitError("no network")
    assert "no network" in machine.event("SessionStart").for_user[0]
    assert machine.event("UserPromptSubmit", 1) == Answer()
    assert "no network" in machine.event("UserPromptSubmit", 15).for_user[0]


def test_a_failed_push_is_tried_every_turn_but_said_once(machine: Machine) -> None:
    machine.changed = True
    machine.result = GitError("no network")
    assert "no network" in machine.event("Stop").for_user[0]
    assert machine.event("Stop", 1) == Answer()
    machine.result = GitError("refused")
    assert "refused" in machine.event("Stop", 2).for_user[0]
    assert machine.syncs == 3
    machine.result = NOTHING
    assert machine.event("Stop", 3) == Answer()
    machine.mark, machine.result = "b", GitError("refused")
    assert "refused" in machine.event("Stop", 4).for_user[0]


def test_only_new_conflicts_are_said(machine: Machine) -> None:
    machine.result = Report((), (note("build.md"),), {}, ())
    said = (f"conflict: {APP}: memory/build.md waits for consolidation",)
    assert machine.event("SessionStart").for_user == said
    assert machine.event("SessionStart", 1).for_user == ()
    machine.result = NOTHING  # settled
    machine.event("SessionStart", 2)
    machine.result = Report((), (note("build.md"),), {}, ())
    assert machine.event("SessionStart", 3).for_user == said


def test_a_machine_that_isnt_set_up_says_so_once_a_session_and_makes_nothing(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "user")
    machine.home.repo.rmdir()
    machine.home.root.rmdir()
    assert "isn't set up" in machine.event("SessionStart").for_user[0]
    assert machine.event("UserPromptSubmit") == machine.event("Stop") == Answer()
    assert not machine.home.root.exists()


def test_an_event_memloft_doesnt_use_does_nothing(machine: Machine) -> None:
    assert machine.event("PostToolUse") == Answer()
    assert (machine.syncs, machine.looks) == (0, 0)


def test_a_damaged_state_file_starts_over(machine: Machine) -> None:
    machine.home.hook_state.write_text('{"next": 1}')
    machine.result = arrives("build.md")
    said = machine.event("SessionStart").for_claude
    assert said and "build.md" in said


def test_a_session_nobody_uses_is_forgotten_with_what_waited_for_it(machine: Machine) -> None:
    machine.event("SessionStart", session="old")
    machine.result = arrives("build.md")
    machine.event("SessionStart", 1)
    assert len(hook_state.load(machine.home.hook_state).arrivals) == 1
    machine.result = NOTHING
    machine.event("SessionStart", FORGET_SECONDS / MINUTE + 0.5)
    state = hook_state.load(machine.home.hook_state)
    assert (set(state.sessions), state.arrivals) == ({"one"}, ())


def test_the_state_is_read_back_as_it_was_saved(machine: Machine) -> None:
    state = State(
        next=2,
        arrivals=(Arrival(1, note("é.md"), Kind.DELETED),),
        conflicts=frozenset({note("a.md"), File(None, "CLAUDE.md")}),
        pulled=NOW,
        checked="a",
        failure="no network",
    ).seen("one", NOW)
    update(machine.home, lambda _: (state, None))
    assert hook_state.load(machine.home.hook_state) == state


def test_claude_hears_of_each_note_once_as_it_is_now() -> None:
    steps = [
        ("a.md", Kind.ADDED),
        ("a.md", Kind.CHANGED),
        ("B.md", Kind.CHANGED),
        ("c.md", Kind.CHANGED),
        ("c.md", Kind.DELETED),
    ]
    said = describe(Arrival(i, note(name), kind) for i, (name, kind) in enumerate(steps))
    assert said and "differs: new: a.md; changed: B.md; deleted: c.md." in said


def test_claude_hears_of_the_users_instructions_but_not_of_settings_files_or_skills() -> None:
    settings = [File(None, "settings.json"), File(APP, ".claude/settings.local.json"), File(None, "skills/a/SKILL.md")]
    assert describe(Arrival(i, file, Kind.CHANGED) for i, file in enumerate(settings)) is None
    every = [*settings, File(None, "CLAUDE.md"), File(APP, "CLAUDE.local.md")]
    said = describe(Arrival(i, file, Kind.CHANGED) for i, file in enumerate(every))
    assert said and "differs: changed: CLAUDE.local.md (in the project's checkout), ~/.claude/CLAUDE.md." in said


def test_a_long_list_is_cut() -> None:
    said = describe(Arrival(i, note(f"{i:03}.md"), Kind.ADDED) for i in range(MOST_NAMES + 3))
    assert said and f"{MOST_NAMES - 1:03}.md and 3 more." in said and f"{MOST_NAMES:03}.md" not in said


def test_the_answer_is_in_claude_codes_format() -> None:
    assert to_json("Stop", Answer()) == ""
    assert json.loads(to_json("SessionStart", Answer("read é", ("one", "two")))) == {
        "systemMessage": "memloft: one\nmemloft: two",
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "read é"},
    }


def test_an_event_is_read_with_the_folder_the_session_started_in() -> None:
    data = json.dumps({"hook_event_name": "Stop", "session_id": "one", "cwd": "/é", "new": 1}).encode()
    assert read_event(data, {}) == Event("Stop", "one", "/é")
    assert read_event(data, {"CLAUDE_PROJECT_DIR": "/app"}) == Event("Stop", "one", "/app")


@pytest.mark.parametrize("data", [b"", b"[]", b"{}", b"\xff"])
def test_anything_else_isnt_an_event(data: bytes) -> None:
    with pytest.raises(ValueError, match="hook events"):
        read_event(data, {})


def test_the_fingerprint_changes_with_the_notes_only(tmp_path: Path) -> None:
    memory = tmp_path / "projects" / "app" / "memory"
    memory.mkdir(parents=True)
    marks = [fingerprint(tmp_path)]
    note = memory / "build.md"
    note.write_text("one")
    marks.append(fingerprint(tmp_path))
    about = note.stat()
    os.utime(note, ns=(about.st_atime_ns, about.st_mtime_ns + 1_000_000_000))
    marks.append(fingerprint(tmp_path))
    note.rename(memory / "test.md")
    marks.append(fingerprint(tmp_path))
    (tmp_path / "skills" / "release").mkdir(parents=True)
    (tmp_path / "skills" / "release" / "SKILL.md").write_text("one")
    marks.append(fingerprint(tmp_path))
    (tmp_path / "rules" / "code").mkdir(parents=True)
    (tmp_path / "rules" / "code" / "style.md").write_text("one")
    marks.append(fingerprint(tmp_path))
    link(tmp_path / "rules" / "loop", tmp_path / "rules")  # it isn't followed, or this would never end
    assert len(set(marks)) == len(marks)
    (memory / "MEMORY.md").write_text("index")
    (memory.parent / "session.jsonl").write_text("{}")
    assert fingerprint(tmp_path) == marks[-1]

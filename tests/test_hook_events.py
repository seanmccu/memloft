"""What each event does, with the syncing itself made up. test_cli.py runs the hooks for real."""

import json
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import link

from memloft import hook_state
from memloft.agents import CLAUDE, CLAUDE_CODE, COPILOT_CLI, Agent, Folder
from memloft.git import GitError
from memloft.home import Home
from memloft.hook_events import MOST_NAMES, Answer, Event, Work, describe, fingerprint, handle, read_event, to_json
from memloft.hook_state import State, update
from memloft.machine_sync import STARTED_OVER, Change, File, Kind, Report
from memloft.sync import Side

APP = "github.com/you/app"
OTHER = "github.com/you/other"
USER = Path("home", "you")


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
        self.not_local: str | None = None

    def sync(self) -> Report:
        self.syncs += 1
        self.while_syncing()
        if isinstance(self.result, Exception):
            raise self.result
        return self.result

    def has_changes(self) -> bool:
        self.looks += 1
        return self.changed

    def event(self, name: str, folder: str = APP, agent: Agent = CLAUDE_CODE) -> Answer:
        """The folder is named after its project."""
        work = Work(self.sync, self.has_changes, lambda: self.mark, lambda folder: folder, lambda: self.not_local)
        return handle(Event(name, folder), self.home, work, agent)


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def test_a_session_pulls_every_time_it_starts(machine: Machine) -> None:
    machine.event("SessionStart")
    machine.event("SessionStart")
    assert machine.syncs == 2


def test_a_session_is_told_what_its_own_pull_brought_in(machine: Machine) -> None:
    machine.result = arrives("build.md")
    said = machine.event("SessionStart").for_model
    assert said and "new: build.md." in said
    machine.result = arrives("test.md", kind=Kind.CHANGED)
    said = machine.event("SessionStart").for_model
    assert said and "changed: test.md." in said and "build.md" not in said
    machine.result = NOTHING
    assert machine.event("SessionStart") == Answer()


def test_what_a_push_brought_in_isnt_said(machine: Machine) -> None:
    machine.changed = True
    machine.result = arrives("build.md")
    assert machine.event("Stop") == Answer()  # saying it would make Claude go on working
    assert machine.syncs == 1


def test_a_session_isnt_told_about_other_projects(machine: Machine) -> None:
    machine.result = arrives("build.md")
    assert machine.event("SessionStart", folder=OTHER) == Answer()


@pytest.mark.parametrize("path", ["CLAUDE.md", "rules/code/style.md"])
def test_every_session_is_told_about_the_users_instructions(machine: Machine, path: str) -> None:
    machine.result = Report((Change(File(None, path), Kind.CHANGED, Side.REPO),), (), {}, ())
    said = machine.event("SessionStart", folder=OTHER).for_model
    assert said and f"changed: {Path(machine.home.user, '.claude', path)}." in said
    assert "~" not in said  # a model can take ~ for another folder


def test_notes_this_machine_sent_arent_news(machine: Machine) -> None:
    machine.result = Report((Change(note("build.md"), Kind.ADDED, Side.MACHINE),), (), {}, ())
    assert machine.event("SessionStart") == Answer()


def test_a_turn_that_changed_no_note_only_looks_at_the_fingerprint(machine: Machine) -> None:
    machine.event("Stop")
    assert (machine.looks, machine.syncs) == (1, 0)
    machine.event("Stop")
    assert (machine.looks, machine.syncs) == (1, 0)
    machine.mark, machine.changed = "b", True
    machine.event("Stop")
    assert (machine.looks, machine.syncs) == (2, 1)
    machine.event("Stop")
    assert (machine.looks, machine.syncs) == (2, 1)


def test_a_note_that_changes_during_the_push_is_taken_by_the_next_turn(machine: Machine) -> None:
    machine.changed = True
    machine.while_syncing = lambda: setattr(machine, "mark", "b")
    machine.event("Stop")
    machine.event("Stop")
    assert machine.syncs == 2


def test_a_failed_pull_is_said_at_every_start(machine: Machine) -> None:
    machine.result = GitError("no network")
    for _ in range(2):
        assert "no network" in machine.event("SessionStart").for_user[0]


def test_a_failed_push_is_tried_every_turn_but_said_once(machine: Machine) -> None:
    machine.changed = True
    machine.result = GitError("no network")
    assert "no network" in machine.event("Stop").for_user[0]
    assert machine.event("Stop") == Answer()
    machine.result = GitError("refused")
    assert "refused" in machine.event("Stop").for_user[0]
    assert machine.syncs == 3
    machine.result = NOTHING
    assert machine.event("Stop") == Answer()
    machine.mark, machine.result = "b", GitError("refused")
    assert "refused" in machine.event("Stop").for_user[0]


REFUSED = "git fetch failed: Failed to connect to example.com port 443 after {} ms: Could not connect to server"


@pytest.mark.parametrize(
    ("first", "then"),
    [
        (REFUSED.format(2057), REFUSED.format(21)),
        ("Connection timed out after 300123 milliseconds", "Connection timed out after 300004 milliseconds"),
    ],
)
def test_a_failure_that_took_another_time_is_the_same_one(machine: Machine, first: str, then: str) -> None:
    machine.changed, machine.result = True, GitError(first)
    assert first in machine.event("Stop").for_user[0]  # with its numbers
    machine.result = GitError(then)
    assert machine.event("Stop") == Answer()
    assert machine.event("Stop") == Answer()


@pytest.mark.parametrize(
    ("first", "then"),
    [
        ("The requested URL returned error: 502", "The requested URL returned error: 403"),
        (REFUSED.format(21), REFUSED.format(21).replace("443", "8443")),
        ("Connection timed out after 21 ms", "Connection reset after 21 ms"),
    ],
)
def test_a_failure_with_another_number_in_it_is_another_one(machine: Machine, first: str, then: str) -> None:
    machine.changed, machine.result = True, GitError(first)
    machine.event("Stop")
    machine.result = GitError(then)
    assert then in machine.event("Stop").for_user[0]


def test_a_failure_an_older_memloft_saved_isnt_said_again(machine: Machine) -> None:
    saved: dict[str, object] = {
        "conflicts": [],
        "checked": None,
        "failure": REFUSED.format(2057),
        "started_over": False,
    }
    machine.home.hook_state.write_text(json.dumps(saved))
    machine.changed, machine.result = True, GitError(REFUSED.format(21))
    assert machine.event("Stop") == Answer()


def test_the_log_has_every_failed_sync(machine: Machine, logged: Callable[[], str]) -> None:
    machine.changed, machine.result = True, GitError("no network")
    machine.event("Stop")
    machine.event("Stop")  # the user isn't told again
    assert logged().count(" WARNING the sync failed: no network\n") == 2


def test_only_new_conflicts_are_said(machine: Machine) -> None:
    machine.result = Report((), (note("build.md"),), {}, ())
    said = (f"conflict: {APP}: memory/build.md waits for consolidation",)
    assert machine.event("SessionStart").for_user == said
    assert machine.event("SessionStart").for_user == ()
    machine.result = NOTHING  # settled
    machine.event("SessionStart")
    machine.result = Report((), (note("build.md"),), {}, ())
    assert machine.event("SessionStart").for_user == said


def test_a_machine_that_isnt_set_up_says_so_once_a_session_and_makes_nothing(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "user")
    machine.home.repo.rmdir()
    machine.home.root.rmdir()
    assert "isn't set up" in machine.event("SessionStart").for_user[0]
    assert machine.event("Stop") == Answer()
    assert not machine.home.root.exists()


def test_a_damaged_state_file_starts_over(machine: Machine) -> None:
    machine.home.hook_state.write_text('{"checked": "a"}')
    machine.event("Stop")
    assert machine.looks == 1
    machine.event("Stop")
    assert machine.looks == 1


def test_the_state_is_read_back_as_it_was_saved(machine: Machine) -> None:
    files = {note("é.md"), File(None, "CLAUDE.md"), File(None, "skills/a/SKILL.md", "~/.other")}
    state = State(frozenset(files), checked="a", failure="no network", started_over=True)
    update(machine.home, lambda _: (state, None))
    assert hook_state.load(machine.home.hook_state) == state


def test_an_older_memlofts_state_is_read_without_what_is_gone(machine: Machine) -> None:
    old = {
        "next": 2,
        "arrivals": [{"number": 1, "project": APP, "file": "memory/build.md", "change": "added"}],
        "sessions": {"one": {"told": 1, "used": 1_800_000_000.0}},
        "conflicts": [{"project": APP, "file": "memory/a.md"}],
        "pulled": 1_800_000_000.0,
        "checked": "a",
        "failure": None,
    }
    machine.home.hook_state.write_text(json.dumps(old))
    assert hook_state.load(machine.home.hook_state) == State(frozenset({note("a.md")}), checked="a")


def test_claude_hears_of_each_note_once_as_it_is_now() -> None:
    steps = [
        ("a.md", Kind.ADDED),
        ("a.md", Kind.CHANGED),
        ("B.md", Kind.CHANGED),
        ("c.md", Kind.CHANGED),
        ("c.md", Kind.DELETED),
    ]
    said = describe((Change(note(name), kind, Side.REPO) for name, kind in steps), USER)
    assert said and "differs: new: a.md; changed: B.md; deleted: c.md." in said


def test_claude_hears_of_the_users_instructions_but_not_of_skills() -> None:
    skill = File(None, "skills/a/SKILL.md")
    assert describe([Change(skill, Kind.CHANGED, Side.REPO)], USER) is None
    every = [skill, File(None, "CLAUDE.md"), File(APP, "CLAUDE.local.md")]
    said = describe((Change(file, Kind.CHANGED, Side.REPO) for file in every), USER)
    claude_md = USER / ".claude" / "CLAUDE.md"
    assert said and f"differs: changed: CLAUDE.local.md (in the project's checkout), {claude_md}." in said


def test_a_memory_repo_that_was_started_over_is_said(machine: Machine) -> None:
    machine.result = Report((), (), {}, (), started_over=True)
    assert machine.event("SessionStart").for_user == (STARTED_OVER,)


def test_a_long_list_is_cut() -> None:
    said = describe(arrives(*(f"{i:03}.md" for i in range(MOST_NAMES + 3))).changes, USER)
    assert said and f"{MOST_NAMES - 1:03}.md and 3 more." in said and f"{MOST_NAMES:03}.md" not in said


def test_the_answer_is_in_claude_codes_format() -> None:
    assert to_json("Stop", Answer()) == ""
    assert json.loads(to_json("SessionStart", Answer("read é", ("one", "two")))) == {
        "systemMessage": "memloft: one\nmemloft: two",
        "hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": "read é"},
    }


def test_an_event_is_read_with_the_folder_the_session_started_in() -> None:
    data = json.dumps({"hook_event_name": "Stop", "session_id": "one", "cwd": "/é", "new": 1}).encode()
    assert read_event(data, {}) == Event("Stop", "/é")
    assert read_event(data, {"CLAUDE_PROJECT_DIR": "/app"}) == Event("Stop", "/app")


@pytest.mark.parametrize("data", [b"", b"[]", b"{}", b"\xff"])
def test_anything_else_isnt_an_event(data: bytes) -> None:
    with pytest.raises(ValueError, match="hook event"):
        read_event(data, {})


def test_the_fingerprint_changes_with_the_notes_only(tmp_path: Path) -> None:
    memory = tmp_path / "projects" / "app" / "memory"
    memory.mkdir(parents=True)
    marks = [fingerprint({CLAUDE: tmp_path})]
    note = memory / "build.md"
    note.write_text("one")
    marks.append(fingerprint({CLAUDE: tmp_path}))
    about = note.stat()
    os.utime(note, ns=(about.st_atime_ns, about.st_mtime_ns + 1_000_000_000))
    marks.append(fingerprint({CLAUDE: tmp_path}))
    note.rename(memory / "test.md")
    marks.append(fingerprint({CLAUDE: tmp_path}))
    (tmp_path / "skills" / "release").mkdir(parents=True)
    (tmp_path / "skills" / "release" / "SKILL.md").write_text("one")
    marks.append(fingerprint({CLAUDE: tmp_path}))
    (tmp_path / "rules" / "code").mkdir(parents=True)
    (tmp_path / "rules" / "code" / "style.md").write_text("one")
    marks.append(fingerprint({CLAUDE: tmp_path}))
    (memory / "deeper").mkdir()
    (memory / "deeper" / "note.md").write_text("one")
    marks.append(fingerprint({CLAUDE: tmp_path}))
    link(tmp_path / "rules" / "loop", tmp_path / "rules")  # it isn't followed, or this would never end
    assert len(set(marks)) == len(marks)
    (memory / "MEMORY.md").write_text("index")
    (memory.parent / "session.jsonl").write_text("{}")
    assert fingerprint({CLAUDE: tmp_path}) == marks[-1]


def test_the_fingerprint_tells_folders_apart(tmp_path: Path) -> None:
    other = Folder("other", ".other", ("CLAUDE.md", "deep/**/*.md"))
    one, two = tmp_path / "one", tmp_path / "two"
    (two / "deep" / "er").mkdir(parents=True)
    one.mkdir()
    marks = [fingerprint({CLAUDE: one, other: two})]
    (one / "CLAUDE.md").write_text("same")
    marks.append(fingerprint({CLAUDE: one, other: two}))
    (one / "CLAUDE.md").rename(two / "CLAUDE.md")
    marks.append(fingerprint({CLAUDE: one, other: two}))
    (two / "deep" / "er" / "a.md").write_text("one")
    marks.append(fingerprint({CLAUDE: one, other: two}))
    assert len(set(marks)) == len(marks)
    (two / "settings.json").write_text("{}")
    assert fingerprint({CLAUDE: one, other: two}) == marks[-1]


def test_notes_that_arent_local_are_said_at_every_start_but_not_after_a_turn(machine: Machine) -> None:
    machine.not_local, machine.changed = "not here", True
    assert machine.event("SessionStart") == machine.event("SessionStart") == Answer(for_user=("not here",))
    machine.result = arrives("build.md")
    answer = machine.event("SessionStart")
    assert answer.for_model and answer.for_user == ("not here",)
    assert machine.event("Stop") == Answer()


def copilot(path: str, home: str = "~/.copilot") -> Change:
    return Change(File(None, path, home), Kind.CHANGED, Side.REPO)


def test_each_agent_is_told_about_its_own_files_only(machine: Machine) -> None:
    changes = (
        *arrives("build.md").changes,
        Change(File(None, "CLAUDE.md"), Kind.CHANGED, Side.REPO),
        copilot("copilot-instructions.md"),
        copilot("skills/release/SKILL.md", "~/.agents"),
    )
    machine.result = Report(changes, (), {}, ())
    machine.not_local = "about Claude Code's notes"
    answer = machine.event("SessionStart", agent=COPILOT_CLI)
    # Copilot CLI read its skills before the hook ran, so they count too
    user = machine.home.user
    names = f"{user / '.agents/skills/release/SKILL.md'}, {user / '.copilot/copilot-instructions.md'}"
    assert answer.for_model and f"differs: changed: {names}." in answer.for_model
    assert answer.for_user == ()
    said = machine.event("SessionStart").for_model
    assert said and f"new: build.md; changed: {user / '.claude/CLAUDE.md'}." in said


def test_a_later_agent_with_notes_is_told_about_them(machine: Machine) -> None:
    later = replace(COPILOT_CLI, name="later", project_notes=True)
    machine.result = arrives("build.md")
    machine.not_local = "not here"
    answer = machine.event("SessionStart", agent=later)
    assert answer.for_model and "new: build.md." in answer.for_model
    assert answer.for_user == ("not here",)


def test_a_later_agent_that_reloads_skills_isnt_told_about_them() -> None:
    later = replace(COPILOT_CLI, name="later", reloads_skills=True)
    skill = copilot("skills/release/SKILL.md", "~/.agents")
    assert describe([skill], USER, later) is None
    assert describe([skill], USER, COPILOT_CLI) is not None


@pytest.mark.parametrize("event", ["SessionStart", "Stop"])
def test_what_copilot_cli_may_not_have_shown_is_said_until_claude_code_has(machine: Machine, event: str) -> None:
    machine.changed = True
    machine.result = GitError("no network")
    machine.event(event, agent=COPILOT_CLI)
    assert "no network" in machine.event("Stop").for_user[0]  # Claude Code can show it, so it wasn't taken as said

    conflict = f"conflict: {APP}: memory/build.md waits for consolidation"
    machine.result = Report((), (note("build.md"),), {}, (), started_over=True)
    machine.event(event, agent=COPILOT_CLI)
    machine.result = Report((), (note("build.md"),), {}, ())  # to the next sync, the memory repo is an ordinary one
    for agent in (COPILOT_CLI, COPILOT_CLI, CLAUDE_CODE):
        assert machine.event("SessionStart", agent=agent).for_user == (STARTED_OVER, conflict)
    for agent in (COPILOT_CLI, CLAUDE_CODE):
        assert machine.event("SessionStart", agent=agent).for_user == ()


def test_the_answer_is_in_copilot_clis_format() -> None:
    assert to_json("SessionStart", Answer(), COPILOT_CLI) == ""
    assert json.loads(to_json("SessionStart", Answer("read é"), COPILOT_CLI)) == {"additionalContext": "read é"}
    both = json.loads(to_json("SessionStart", Answer("read é", ("one", "two")), COPILOT_CLI))
    asked = "Tell the user this before anything else. memloft sync shows it too:\nmemloft: one\nmemloft: two"
    assert both == {"additionalContext": f"{asked}\n\nread é"}
    # Any answer to the end of a turn could make it go on working
    assert to_json("Stop", Answer("read é", ("one",)), COPILOT_CLI) == ""

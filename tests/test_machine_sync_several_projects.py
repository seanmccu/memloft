"""Whole syncs, with real git, of notes that list several projects."""

import os
import random
import subprocess
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import URL

from memloft import consolidate, machine_sync, setup
from memloft.git import GitError
from memloft.github import PullRequestError
from memloft.home import Home
from memloft.machine_sync import Change, File, Kind, Report, Scope
from memloft.notes import gather, project_folder, repo_folder
from memloft.proposals import CLAUDE_MD, AskError
from memloft.sharing import copy_name, tag
from memloft.sync import Side
from memloft.versions import conflict_name
from memloft.working_copy import WorkingCopy

APP, SITE, DOCS = "github.com/you/app", "github.com/you/site", "github.com/you/docs"
COPY = copy_name("build.md", tag(APP))


class Machine:
    """A user's home folder, set up with the memory repo, with one checkout of each project."""

    def __init__(self, user: Path, *projects: str, first: bool = False) -> None:
        self.home = Home(user)
        self.scope = Scope({project: [project.rpartition("/")[2]] for project in projects})
        user.mkdir()
        if first:
            notes = gather(self.home.claude_projects, {})
            setup.init(self.home, URL, self.home.config, machine="pc", why_not_private=private, gather=lambda: notes)
        else:
            setup.join(self.home, URL, self.home.config, why_not_private=private)
        self.sync()

    def sync(self, check: Callable[[str], str | None] | None = None) -> Report:
        copy = machine_sync.open_repo(self.home, URL)
        return machine_sync.sync(self.home, copy, self.scope, machine="pc", why_not_private=check or private)

    def waiting(self) -> tuple[Change, ...]:
        return machine_sync.state(self.home, machine_sync.open_repo(self.home, URL), self.scope).waiting

    def state_conflicts(self) -> tuple[File, ...]:
        return machine_sync.state(self.home, machine_sync.open_repo(self.home, URL), self.scope).conflicts

    def look_ahead(self) -> machine_sync.Outlook:
        return machine_sync.look_ahead(self.home, machine_sync.open_repo(self.home, URL), self.scope)

    def memory(self, project: str) -> Path:
        return self.home.claude_projects / project.rpartition("/")[2] / "memory"

    def put(self, project: str, name: str, text: str | None) -> None:
        path = self.memory(project) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(text.encode())

    def files(self, project: str) -> dict[str, str]:
        return read(self.memory(project))

    def notes(self, project: str) -> dict[str, str]:
        return {name: text for name, text in self.files(project).items() if name != "MEMORY.md"}

    def stored(self, project: str) -> dict[str, str]:
        return read(self.home.repo / repo_folder(project))


def read(folder: Path) -> dict[str, str]:
    return {path.name: path.read_bytes().decode() for path in folder.glob("*")}


def private(_: str) -> str | None:
    return None


def public(_: str) -> str | None:
    return "it is public"


def note(text: str, *repos: str) -> str:
    return f"---\nname: build\nrepos: [{', '.join(repos)}]\n---\n{text}\n"


V1, V2 = note("v1", SITE), note("v2", SITE)
NOTE, ITS_COPY = File(APP, "memory/build.md"), File(SITE, f"memory/{COPY}")


@pytest.fixture
def first(remote: Path, tmp_path: Path) -> Machine:
    """Has both projects."""
    return Machine(tmp_path / "first", APP, SITE, first=True)


@pytest.fixture
def second(first: Machine, tmp_path: Path) -> Machine:
    """Has only site, with a copy of app's note."""
    first.put(APP, "build.md", V1)
    first.sync()
    second = Machine(tmp_path / "second", SITE)
    assert second.notes(SITE) == {COPY: V1}
    return second


def test_an_edit_to_a_copy_reaches_the_note_on_another_machine(remote: Path, first: Machine, second: Machine) -> None:
    second.put(SITE, COPY, V2)
    sent = (Change(NOTE, Kind.CHANGED, Side.MACHINE),)
    assert second.waiting() == sent
    assert [(e.file, e.folder) for e in second.look_ahead().edits] == [(NOTE, None)]
    assert second.sync().changes == sent
    log = ["git", f"--git-dir={remote}", "log", "--format=%s", "-1"]
    assert subprocess.run(log, check=True, capture_output=True).stdout.decode() == f"Sync the notes of {APP}\n"

    first.look_ahead()  # fetches
    arriving = (Change(NOTE, Kind.CHANGED, Side.REPO), Change(ITS_COPY, Kind.CHANGED, Side.REPO))
    assert first.waiting() == arriving
    assert first.sync().changes == arriving
    assert first.notes(APP) == {"build.md": V2} and first.notes(SITE) == {COPY: V2}
    assert first.waiting() == second.waiting() == ()


def test_a_deleted_copy_waits_as_a_conflict(first: Machine, second: Machine) -> None:
    second.put(SITE, COPY, None)
    outlook = second.look_ahead()
    assert second.sync().conflicts == outlook.conflicts == (ITS_COPY,)
    assert first.sync().conflicts == ()
    assert first.notes(APP) == {"build.md": V1}


NOTE_PATH = f"{repo_folder(APP)}/build.md"


class Host:
    """Where pull requests go. The user merges each at once."""

    def __init__(self, remote: Path, error: str | None = None) -> None:
        self.remote, self.error = remote, error

    def open_pull_requests(self, _: str) -> dict[str, str]:
        return {}

    def create(self, _: str, branch: str, base: str, *__: str) -> str:
        if self.error:
            raise PullRequestError(self.error)
        merge = ["git", f"--git-dir={self.remote}", "update-ref", f"refs/heads/{base}", f"refs/heads/{branch}"]
        subprocess.run(merge, check=True)
        return "link"


def consolidated(
    machine: Machine,
    host: Host,
    answers: dict[str, str | None] | None,
    keeping: Callable[[list[str]], None] = lambda _: None,
) -> tuple[list[str], list[str]]:
    """The questions Claude Code was asked, and the projects that were said to get a copy back. Without answers, it
    gives none that can be used."""
    asked: list[str] = []
    returning: list[str] = []

    def ask(question: str) -> object:
        asked.append(question)
        if answers is None:
            raise AskError("not signed in")
        return {"changes": [{"path": p, "content": text, "reason": "why"} for p, text in answers.items()]}

    def returned(copies: list[tuple[str, str]]) -> None:
        assert all(path == NOTE_PATH for path, _ in copies)
        returning.extend(project for _, project in copies)

    try:
        consolidate.run(
            machine.home,
            URL,
            machine="pc",
            claude_md=True,
            why_not_private=private,
            ask=lambda: ask,
            pull_requests=host,
            starting=lambda _: None,
            returning=returned,
            keeping=keeping,
            now=datetime(2026, 12, 14, tzinfo=UTC),
        )
    except consolidate.ConsolidateError:
        assert answers is None or host.error
    return asked, returning


@pytest.mark.parametrize("settled", [note("v1"), None], ids=["not about site", "deleted"])
def test_consolidation_can_settle_a_deleted_copy(
    remote: Path, first: Machine, second: Machine, settled: str | None
) -> None:
    second.put(SITE, COPY, None)
    assert second.sync().conflicts == (ITS_COPY,)
    asked, returning = consolidated(second, Host(remote), {NOTE_PATH: settled})
    assert f"- {NOTE_PATH} (deleted from {SITE})\n" in asked[0] and returning == []
    assert second.sync().conflicts == first.sync().conflicts == ()
    assert second.notes(SITE) == first.notes(SITE) == {}
    assert first.notes(APP) == ({} if settled is None else {"build.md": settled})
    assert consolidated(second, Host(remote), {}) == ([], [])


@pytest.mark.parametrize(
    ("also", "error"),
    [({}, None), ({CLAUDE_MD: "Be brief."}, None), ({CLAUDE_MD: "Be brief."}, "no gh")],
    ids=["no pull request", "with other changes", "without gh"],
)
def test_a_deleted_copy_comes_back_if_consolidation_leaves_the_note(
    remote: Path, second: Machine, also: dict[str, str | None], error: str | None
) -> None:
    second.put(SITE, COPY, None)
    second.sync()
    assert consolidated(second, Host(remote, error), also)[1] == [SITE]
    assert second.state_conflicts() == ()
    assert second.sync().conflicts == ()
    assert second.notes(SITE) == {COPY: V1}
    assert consolidated(second, Host(remote), {}) == ([], [])


def test_a_deleted_copy_stays_a_conflict_if_claude_gave_no_answer(remote: Path, second: Machine) -> None:
    second.put(SITE, COPY, None)
    second.sync()
    asked, returning = consolidated(second, Host(remote), None)
    assert len(asked) == 1 and returning == []
    assert second.sync().conflicts == (ITS_COPY,)
    assert second.notes(SITE) == {}


def delete_in_repo(path: str, folder: Path) -> None:
    """Delete a file in the memory repo, as another machine's sync would."""
    copy = WorkingCopy(folder)
    copy.clone(URL)
    copy.commit({path: None}, "Delete", "other")
    copy.push(private)


@pytest.mark.parametrize("error", [None, "no gh"], ids=["with gh", "without gh"])
@pytest.mark.parametrize("what", ["note", "copy", "CLAUDE.md", "CLAUDE.local.md"])
def test_what_one_side_deleted_stays_for_good_once_consolidation_keeps_it(
    remote: Path, first: Machine, second: Machine, tmp_path: Path, what: str, error: str | None
) -> None:
    checkout = tmp_path / "work"
    without_git_dir = {name: value for name, value in os.environ.items() if name not in ("GIT_DIR", "GIT_INDEX_FILE")}
    subprocess.run(["git", "init", "--quiet", str(checkout)], check=True, env=without_git_dir)
    second.scope = replace(second.scope, checkouts={SITE: [str(checkout)]})
    second.put(SITE, "lint.md", "Run ruff.")
    path, here, file = {
        "note": (f"{repo_folder(SITE)}/lint.md", second.memory(SITE) / "lint.md", File(SITE, "memory/lint.md")),
        "copy": (NOTE_PATH, second.memory(SITE) / COPY, ITS_COPY),
        "CLAUDE.md": (CLAUDE_MD, second.home.claude / "CLAUDE.md", File(None, "CLAUDE.md")),
        "CLAUDE.local.md": (
            f"{project_folder(SITE)}/CLAUDE.local.md",
            checkout / "CLAUDE.local.md",
            File(SITE, "CLAUDE.local.md"),
        ),
    }[what]
    # Not the text of app's note, or it would be asked about as a duplicate of that
    before, after = (V1, V2) if what == "copy" else ("Use tabs.", "Use spaces.")
    here.write_bytes(before.encode())
    second.sync()
    delete_in_repo(path, tmp_path / "other")
    here.write_bytes(after.encode())
    assert second.sync().conflicts == second.state_conflicts() == (file,)

    kept: list[str] = []
    also: dict[str, str | None] = {f"{repo_folder(SITE)}/new.md": "New."} if error else {}
    asked, _ = consolidated(second, Host(remote, error), also, kept.extend)
    assert len(asked) == 1 and kept == [path]
    assert second.state_conflicts() == second.sync().conflicts == ()
    assert here.read_bytes() == after.encode()
    assert consolidated(second, Host(remote), {}) == ([], [])


def test_a_copy_changed_on_both_sides_waits_for_both(first: Machine, second: Machine) -> None:
    first.put(APP, "build.md", V2)
    first.sync()
    ours = note("ours", SITE)
    second.put(SITE, COPY, ours)
    second.look_ahead()
    assert second.waiting() == (
        Change(NOTE, Kind.CHANGED, Side.MACHINE),
        Change(ITS_COPY, Kind.CHANGED, Side.REPO),
    )
    assert second.sync().conflicts == (ITS_COPY,)
    assert first.sync().conflicts == (NOTE, ITS_COPY)
    assert first.notes(APP) == {"build.md": V2, conflict_name("build.md", ours.encode()): ours}


@pytest.mark.parametrize("edit", [V2, note("v2", APP)], ids=["still about site", "about app only"])
def test_an_edit_to_a_copy_survives_a_push_that_fails(first: Machine, second: Machine, edit: str) -> None:
    second.put(SITE, COPY, edit)
    for _ in range(2):
        with pytest.raises(GitError, match="it is public"):
            second.sync(public)
        assert second.notes(SITE) == {COPY: edit}
    second.sync()
    first.sync()
    assert first.notes(APP) == {"build.md": edit}
    second.sync()
    assert second.notes(SITE) == ({COPY: V2} if edit == V2 else {})


def test_an_edit_to_a_copy_survives_another_machine_pushing_first(first: Machine, second: Machine) -> None:
    edit = note("v2", APP)
    second.put(SITE, COPY, edit)

    def first_gets_in_first(_: str) -> str | None:
        first.put(APP, "build.md", note("theirs", SITE))
        first.sync()
        return None

    second.sync(first_gets_in_first)
    first.sync()
    assert first.notes(APP) == {
        "build.md": note("theirs", SITE),
        conflict_name("build.md", edit.encode()): edit,
    }
    second.sync()
    assert second.notes(SITE) == {COPY: note("theirs", SITE)}


@pytest.mark.parametrize("seed", range(4))
def test_looking_ahead_says_what_the_sync_then_does(seed: int, remote: Path, first: Machine, tmp_path: Path) -> None:
    pc = Machine(tmp_path / "pc", SITE, DOCS)
    pick = random.Random(seed)

    def change_some(machine: Machine) -> None:
        for project in machine.scope.projects:
            for name in sorted({*machine.notes(project), "a.md", "b.md"}):
                if pick.random() < 0.4:
                    text = note(str(pick.randrange(3)), *pick.sample((APP, SITE, DOCS), pick.randint(0, 3)))
                    machine.put(project, name, pick.choice([text, text, text, None]))

    for _ in range(2):
        change_some(first)
        first.sync()
        change_some(pc)
        pc.sync()
    change_some(first)
    first.sync()
    change_some(pc)

    def everything() -> dict[tuple[str | None, str | None], dict[str, str]]:
        found: dict[tuple[str | None, str | None], dict[str, str]] = {}
        for project in (APP, SITE, DOCS):
            found[project, None] = pc.stored(project)
            for folder in pc.scope.projects.get(project, ()):
                found[project, folder] = pc.files(project)
        return found

    before = {place: files for place, files in everything().items() if place[1]}
    outlook = pc.look_ahead()
    expected = everything()
    assert before == {place: files for place, files in expected.items() if place[1]}
    for edit in outlook.edits:
        name, files = edit.file.path.removeprefix("memory/"), expected[edit.file.project, edit.folder]
        assert files.get(name, "").encode() == (edit.before or b"")
        if edit.after is None:
            del files[name]
        else:
            files[name] = edit.after.decode()
    assert pc.sync().conflicts == outlook.conflicts
    assert everything() == expected

"""memloft consolidate with real git, and a stand-in for Claude Code and for GitHub."""

import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import LATER, URL, push_link

from memloft import manifest, setup
from memloft.consolidate import LONGEST_TEXT, ConsolidateError, Done, name_of, read_files, run, text
from memloft.git import GitError
from memloft.github import PullRequestError
from memloft.home import Home
from memloft.manifest import Entry, Manifest, Pair
from memloft.notes import REPO_HOME, Notes
from memloft.proposals import CLAUDE_MD, Ask, AskError, Change, Proposals, Task
from memloft.versions import digest
from memloft.working_copy import WorkingCopy

MEMORY = "claude-code/repos/github.com/you/app/memory"
NOTE, SECOND = f"{MEMORY}/build.md", f"{MEMORY}/build.conflict-0123456789ab.md"
FILES = {NOTE: b"Run make.\n", SECOND: b"Run ninja.\n", CLAUDE_MD: b"Be brief.\n"}
SETTLED = {
    "changes": [
        {"path": NOTE, "content": "Run ninja.\n", "reason": "Ninja is newer."},
        {"path": SECOND, "content": None, "reason": "Merged into build.md."},
    ]
}
NOW = datetime(2026, 12, 14, 18, 30, 5, tzinfo=UTC)
BRANCH = "memloft/consolidate-20261214-183005"


@dataclass
class Host:
    """The memory repo's pull requests, or the error that asking about them gives."""

    found: dict[str, str] = field(default_factory=dict)
    list_error: str | None = None
    create_error: str | None = None
    created: list[tuple[str, str, str]] = field(default_factory=list)

    def open_pull_requests(self, url: str) -> dict[str, str]:
        if self.list_error:
            raise PullRequestError(self.list_error)
        return self.found

    def create(self, url: str, branch: str, base: str, title: str, text: str) -> str:
        if self.create_error:
            raise PullRequestError(self.create_error)
        self.created.append((branch, base, text))
        return "https://example.com/pull/1"


def set_up(tmp_path: Path, files: dict[str, bytes]) -> Home:
    home = Home(tmp_path / "home")
    home.user.mkdir()
    setup.init(home, URL, home.config, machine="laptop-7", why_not_private=lambda _: None, gather=lambda: Notes(files))
    return home


@pytest.fixture
def home(remote: Path, tmp_path: Path) -> Iterator[Home]:
    home = set_up(tmp_path, FILES)
    before = {path: path.read_bytes() for path in home.root.rglob("*") if path.is_file()}
    yield home
    # Nothing on this machine changes, and the copy it worked in is gone
    after = {path: path.read_bytes() for path in home.root.rglob("*") if path.is_file()}
    assert {path: after[path] for path in after if path != home.manifest} == before


def consolidate(
    home: Home,
    answer: Any = SETTLED,
    host: Host | None = None,
    *,
    public: bool = False,
    agents: tuple[str, ...] = ("claude-code",),
    instructions: bool = True,
    keeping: Callable[[list[str]], None] = lambda _: None,
    asked: str = "Claude Code",
    step: Callable[[str], None] = lambda _: None,
) -> tuple[Done, list[str], list[Task]]:
    """Run it. Also returns the questions Claude Code was asked, and the tasks that were announced."""
    questions: list[str] = []
    announced: list[Task] = []

    def ask(question: str) -> Any:
        questions.append(question)
        if isinstance(answer, Exception):
            raise answer
        return answer() if callable(answer) else answer

    def asker() -> Ask:
        return ask

    done = run(
        home,
        URL,
        machine="laptop-7",
        agents=agents,
        instructions=instructions,
        share_skills=False,
        why_not_private=lambda _: "it is public" if public else None,
        asked=asked,
        ask=asker,
        pull_requests=host or Host(),
        starting=announced.extend,
        keeping=keeping,
        now=NOW,
        step=step,
    )
    return done, questions, announced


def in_remote(remote: Path, *arguments: str) -> str:
    command = ["git", f"--git-dir={remote}", *arguments]
    return subprocess.run(command, check=True, capture_output=True, encoding="utf-8").stdout


def branches(remote: Path) -> list[str]:
    return in_remote(remote, "for-each-ref", "--format=%(refname:lstrip=2)").split()


def test_conflicts_become_a_pull_request_with_the_merged_notes(remote: Path, home: Home) -> None:
    host = Host()
    done, asked, announced = consolidate(home, host=host)
    assert done.link == "https://example.com/pull/1"
    assert len(asked) == 1 and announced == [Task("github.com/you/app", conflicts=(SECOND,))]
    assert in_remote(remote, "show", f"{BRANCH}:{NOTE}") == "Run ninja.\n"
    assert in_remote(remote, "diff", "--name-status", "trunk", BRANCH).split() == ["D", SECOND, "M", NOTE]
    assert in_remote(remote, "log", "-1", "--format=%an <%ae>", BRANCH).strip() == "laptop-7 <memloft@localhost>"
    # Only the user merges it
    assert in_remote(remote, "show", f"trunk:{NOTE}") == "Run make.\n"
    ((branch, base, about),) = host.created
    assert (branch, base) == (BRANCH, "trunk")
    assert "## Github.com" not in about and "## github.com/you/app\n" in about
    assert f"- **Changed** `{NOTE}`: Ninja is newer.\n- **Deleted** `{SECOND}`: Merged into build.md.\n" in about


def test_claude_sees_and_changes_files_with_linux_line_endings(remote: Path, tmp_path: Path) -> None:
    home = set_up(tmp_path, {NOTE: b"Run make.\r\nTwice.\n", SECOND: b"Run ninja.\r\n"})
    found = read_files(home.repo, ["claude-code"], instructions=True)
    assert found == {NOTE: b"Run make.\nTwice.\n", SECOND: b"Run ninja.\n"}


OTHER_APP = "claude-code/repos/github.com/you/other"


@pytest.mark.parametrize(
    ("link", "written"),
    [
        (f"{MEMORY}/notes.md", f"{MEMORY}/notes.md"),
        (f"{MEMORY}/Notes.md", f"{MEMORY}/notes.md"),
        (f"{OTHER_APP}/memory", f"{OTHER_APP}/memory/notes.md"),
    ],
)
def test_nothing_is_written_through_a_link(remote: Path, tmp_path: Path, link: str, written: str) -> None:
    home = set_up(tmp_path, FILES | {f"{OTHER_APP}/CLAUDE.local.md": b"Port 8080.\n"})
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "file").write_bytes(b"theirs")
    push_link(WorkingCopy(home.repo), link, outside / "file" if link.endswith(".md") else outside)
    new = {"path": written, "content": "New.\n", "reason": "It is new."}
    with pytest.raises(GitError, match="has a link at"):
        consolidate(home, {"changes": [*SETTLED["changes"], new]})
    assert [(path.name, path.read_bytes()) for path in outside.iterdir()] == [("file", b"theirs")]
    assert branches(remote) == ["trunk"]


@pytest.mark.parametrize("link", ["claude-code", SECOND])
def test_nothing_is_read_through_a_link(remote: Path, tmp_path: Path, link: str) -> None:
    home = set_up(tmp_path, FILES)
    outside = tmp_path / "outside" / NOTE.removeprefix("claude-code/")
    outside.parent.mkdir(parents=True)
    for name in (NOTE, SECOND):
        outside.with_name(Path(name).name).write_bytes(b"theirs")
    push_link(WorkingCopy(home.repo), link, tmp_path / "outside" if link == "claude-code" else outside)
    done, asked, _ = consolidate(home)
    assert (done.tasks, asked) == (0, [])


def test_nothing_to_consolidate_asks_nothing(remote: Path, tmp_path: Path) -> None:
    done, asked, announced = consolidate(set_up(tmp_path, {NOTE: b"Run make.\n"}))
    assert (done.link, done.tasks, asked, announced) == (None, 0, [], [])


def test_no_changes_means_no_pull_request(remote: Path, home: Home) -> None:
    host = Host()
    done, _, _ = consolidate(home, {"changes": []}, host)
    assert (done.link, done.tasks, host.created) == (None, 1, [])
    assert branches(remote) == ["trunk"]


def test_a_note_kept_after_a_deletion_is_one_to_settle(remote: Path, tmp_path: Path) -> None:
    home = set_up(tmp_path, {NOTE: b"Run make.\n", f"{MEMORY}/b.md": b"Not flagged.\n"})
    pair = Pair("projects/app/memory", MEMORY)
    manifest.save(home.manifest, Manifest(URL).updated(pair, {"build.md": Entry("x", kept=True), "b.md": Entry("y")}))
    _, _, announced = consolidate(home, {"changes": []})
    assert announced == [Task("github.com/you/app", kept=(NOTE,))]


IN_APP = Pair("projects/app/memory", MEMORY)
OTHER = f"{MEMORY}/other.md"


def flag(home: Home, pair: Pair, name: str, text: bytes) -> None:
    """Have the manifest say that a file with this text was kept though one side had deleted it."""
    last = manifest.load(home.manifest, URL)
    entries = {**last.entries(pair), name: Entry(digest(text), kept=True)}
    manifest.save(home.manifest, last.updated(pair, entries))


def flags(home: Home) -> dict[str, bool]:
    """Each file in the manifest, and whether any folder has it flagged."""
    found: dict[str, bool] = {}
    for entries in manifest.load(home.manifest, URL).folders.values():
        for name, entry in entries.items():
            found[name] = found.get(name, False) or entry.kept
    return found


def test_what_claude_leaves_as_it_is_stays_and_isnt_asked_about_again(remote: Path, tmp_path: Path) -> None:
    folder = "claude-code/repos/github.com/you/app"
    local = f"{folder}/CLAUDE.local.md"
    home = set_up(tmp_path, {NOTE: b"Run make.\n", local: b"Use port 80.\n", CLAUDE_MD: b"Be brief.\n"})
    flag(home, IN_APP, "build.md", b"Run make.\n")
    flag(home, Pair("projects/app2/memory", MEMORY), "build.md", b"Run make.\n")  # another checkout
    flag(home, Pair("/work/app", folder), "CLAUDE.local.md", b"Use port 80.\n")
    flag(home, Pair("", REPO_HOME), "CLAUDE.md", b"Be brief.\n")
    kept: list[str] = []
    done, asked, _ = consolidate(home, {"changes": []}, keeping=kept.extend)
    assert len(asked) == done.tasks == 2
    assert kept == [CLAUDE_MD, local, NOTE]
    assert flags(home) == {"build.md": False, "CLAUDE.local.md": False, "CLAUDE.md": False}
    assert consolidate(home, AssertionError("asked"))[0].tasks == 0


def test_without_gh_a_kept_note_is_settled_and_one_with_a_change_waits(remote: Path, tmp_path: Path) -> None:
    home = set_up(tmp_path, {NOTE: b"Run make.\n", OTHER: b"Old.\n"})
    flag(home, IN_APP, "build.md", b"Run make.\n")
    flag(home, IN_APP, "other.md", b"Old.\n")
    kept: list[str] = []
    answer = {"changes": [{"path": OTHER, "content": "New.\n", "reason": "It was old."}]}
    with pytest.raises(ConsolidateError, match=f"{BRANCH} .*no gh"):
        consolidate(home, answer, Host(list_error="no gh", create_error="no gh"), keeping=kept.extend)
    assert kept == [NOTE]
    assert flags(home) == {"build.md": False, "other.md": True}


def kept_nothing(notes: list[str]) -> None:
    raise AssertionError(notes)


def test_a_note_stays_flagged_without_a_usable_answer(remote: Path, tmp_path: Path) -> None:
    home = set_up(tmp_path, {NOTE: b"Run make.\n"})
    flag(home, IN_APP, "build.md", b"Run make.\n")
    with pytest.raises(ConsolidateError, match="too long"):
        consolidate(home, AskError("too long"), keeping=kept_nothing)
    assert flags(home) == {"build.md": True}


def test_a_newer_conflict_than_the_one_claude_saw_stays(remote: Path, tmp_path: Path) -> None:
    home = set_up(tmp_path, {NOTE: b"Run make.\n"})
    flag(home, IN_APP, "build.md", b"Run make.\n")

    def answer() -> Any:
        flag(home, IN_APP, "build.md", b"Run ninja.\n")  # a sync ran meanwhile
        return {"changes": []}

    consolidate(home, answer, keeping=kept_nothing)
    assert flags(home) == {"build.md": True}


def test_nothing_of_an_agent_that_is_off_is_read(remote: Path, home: Home) -> None:
    assert consolidate(home, agents=()) == (Done(None, 0, Proposals()), [], [])
    assert branches(remote) == ["trunk"]


def test_claude_md_stays_out_of_it_if_it_isnt_synced(remote: Path, home: Home) -> None:
    _, asked, _ = consolidate(home, instructions=False)
    assert "Be brief." not in asked[0] and CLAUDE_MD not in asked[0]


def test_a_skills_conflict_is_settled_unless_skills_arent_synced(remote: Path, tmp_path: Path) -> None:
    skill = "claude-code/home/skills/release/SKILL.md"
    second = "claude-code/home/skills/release/SKILL.conflict-0123456789ab.md"
    home = set_up(tmp_path, {skill: b"Tag it.\n", second: b"Tag it, then publish.\n"})
    assert consolidate(home, instructions=False)[0].tasks == 0
    answer = {
        "changes": [
            {"path": skill, "content": "Tag it, then publish.", "reason": "The other one only adds a step."},
            {"path": second, "content": None, "reason": "Merged into SKILL.md."},
        ]
    }
    host = Host()
    _, asked, announced = consolidate(home, answer, host)
    assert len(asked) == 1 and [name_of(task.project) for task in announced] == ["your skills"]
    assert in_remote(remote, "show", f"{BRANCH}:{skill}") == "Tag it, then publish.\n"
    assert in_remote(remote, "diff", "--name-status", "trunk", BRANCH).split() == ["D", second, "M", skill]
    ((_, _, about),) = host.created
    assert "## Your skills\n" in about


def test_a_rules_conflict_is_settled_unless_rules_arent_synced(remote: Path, tmp_path: Path) -> None:
    rule = "claude-code/home/rules/code/style.md"
    second = "claude-code/home/rules/code/style.conflict-0123456789ab.md"
    home = set_up(tmp_path, {rule: b"Use tabs.\n", second: b"Use tabs. Be brief.\n"})
    assert consolidate(home, instructions=False)[0].tasks == 0
    answer = {
        "changes": [
            {"path": rule, "content": "Use tabs. Be brief.", "reason": "The other one only adds a rule."},
            {"path": second, "content": None, "reason": "Merged into style.md."},
        ]
    }
    _, asked, announced = consolidate(home, answer)
    assert len(asked) == 1 and [name_of(task.project) for task in announced] == ["your CLAUDE.md and rules"]
    assert in_remote(remote, "show", f"{BRANCH}:{rule}") == "Use tabs. Be brief.\n"
    assert in_remote(remote, "diff", "--name-status", "trunk", BRANCH).split() == ["D", second, "M", rule]


def test_copilot_clis_conflicts_are_settled_if_it_is_on(remote: Path, tmp_path: Path) -> None:
    own = "copilot-cli/home/copilot-instructions.md"
    second = "copilot-cli/home/copilot-instructions.conflict-0123456789ab.md"
    home = set_up(tmp_path, {own: b"Be kind.\n", second: b"Be kind and brief.\n"})
    both = ("claude-code", "copilot-cli")
    assert consolidate(home)[0].tasks == consolidate(home, agents=both, instructions=False)[0].tasks == 0
    answer = {
        "changes": [
            {"path": own, "content": "Be kind and brief.", "reason": "The other one only adds a word."},
            {"path": second, "content": None, "reason": "Merged into copilot-instructions.md."},
        ]
    }
    host = Host()
    _, asked, announced = consolidate(home, answer, host, agents=("copilot-cli",))  # also without Claude Code's files
    assert len(asked) == 1 and [name_of(task.project) for task in announced] == ["your instructions for Copilot CLI"]
    assert in_remote(remote, "show", f"{BRANCH}:{own}") == "Be kind and brief.\n"
    ((_, _, about),) = host.created
    assert "## Your instructions for Copilot CLI\n" in about


def test_folders_a_later_memloft_adds_are_not_read(remote: Path, tmp_path: Path) -> None:
    home = set_up(tmp_path, LATER)
    assert consolidate(home)[0] == Done(None, 0, Proposals())
    WorkingCopy(home.repo).commit(FILES, "Add a conflict", "laptop-7")
    WorkingCopy(home.repo).push(lambda _: None)
    done, asked, tasks = consolidate(home)
    assert done.link and tasks == [Task("github.com/you/app", conflicts=(SECOND,))]
    assert len(asked) == 1 and "later" not in asked[0] and "instances" not in asked[0]
    assert in_remote(remote, "diff", "--name-only", "trunk", BRANCH).split() == [SECOND, NOTE]


def test_an_open_consolidation_stops_it(remote: Path, home: Home) -> None:
    host = Host({"someones/branch": "https://example.com/pull/7"})
    assert consolidate(home, {"changes": []}, host)[1]
    host.found["memloft/consolidate-20261201-000000"] = "https://example.com/pull/8"
    with pytest.raises(ConsolidateError, match="https://example.com/pull/8"):
        consolidate(home, AssertionError("asked"), host)


def test_without_gh_the_branch_is_pushed_and_named_and_stops_the_next_run(remote: Path, home: Home) -> None:
    host = Host(list_error="no gh", create_error="no gh")
    with pytest.raises(ConsolidateError, match=f"{BRANCH} .*no gh.* into trunk"):
        consolidate(home, host=host)
    assert branches(remote) == [BRANCH, "trunk"]
    with pytest.raises(ConsolidateError, match=f"{BRANCH} .*earlier consolidation"):
        consolidate(home, AssertionError("asked"), host)
    in_remote(remote, "update-ref", "refs/heads/trunk", f"refs/heads/{BRANCH}")  # the user merged it
    assert consolidate(home, host=host)[0].link is None


def test_a_public_repo_is_refused_before_claude_is_asked(remote: Path, home: Home) -> None:
    with pytest.raises(ConsolidateError, match="it is public"):
        consolidate(home, AssertionError("asked"), public=True)


def test_consolidate_asks_git_from_memlofts_own_folder(
    remote: Path, home: Home, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = tmp_path / "checkout"
    broken.mkdir()
    (broken / ".git").write_text("garbage\n", encoding="utf-8")
    monkeypatch.chdir(broken)
    done, _, _ = consolidate(home)
    assert done.link == "https://example.com/pull/1"


def test_a_failure_for_every_project_is_an_error(remote: Path, home: Home) -> None:
    with pytest.raises(ConsolidateError, match="^not signed in$"):
        consolidate(home, AskError("not signed in"))
    assert branches(remote) == ["trunk"]


def test_a_push_that_fails_leaves_no_copy(remote: Path, home: Home, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object) -> None:
        raise GitError("the network dropped")

    monkeypatch.setattr("memloft.working_copy.WorkingCopy.push", fail)
    with pytest.raises(GitError, match="network"):
        consolidate(home)


def test_the_user_is_told_which_agent_is_asked(remote: Path, home: Home) -> None:
    said: list[str] = []
    consolidate(home, asked="Copilot CLI", step=said.append)
    assert "waiting for Copilot CLI: github.com/you/app (1 of 1)" in said


def test_the_text_says_what_was_not_done_and_fits_in_a_pull_request() -> None:
    changes = tuple(Change(f"{MEMORY}/{n}.md", None, b"x", "why " * 50) for n in range(1000))
    short = text(Proposals({"": changes[:1]}, {"github.com/you/app": "too long"}), "Copilot CLI")
    assert "had Copilot CLI propose these changes" in short
    assert "## Your CLAUDE.md and rules\n" in short and "**Added**" in short
    assert "## Not done\n\n- nothing proposed for github.com/you/app: too long\n" in short
    long = text(Proposals({"github.com/you/app": changes}), "Claude Code")
    assert len(long) < LONGEST_TEXT + 100 and "the diff has the rest" in long

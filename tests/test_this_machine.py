"""What is found on a machine and what its hooks do with it, without a command. test_cli.py runs the commands."""

import json
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import URL, locked
from test_cloud_memory import put_record

from memloft import setup
from memloft.agents import AGENTS, CLAUDE_CODE, COPILOT_CLI, Agent
from memloft.home import Home
from memloft.notes import Notes
from memloft.projects import Projects, Reason, folder_name, full_folder_name
from memloft.proposals import AskError
from memloft.settings import Settings, load
from memloft.this_machine import (
    agent_to_ask,
    agents_to_offer,
    agents_to_share,
    agents_with,
    hook_work,
    missing_folders,
    projects_here,
    scope_of,
    sharing_is_open,
)

APP = "github.com/you/app"
BOTH = ("claude-code", "copilot-cli")


def settings(
    *folders: Path,
    instructions: bool = True,
    agents: tuple[str, ...] = ("claude-code",),
    share_skills: bool = False,
    asked: str | None = None,
) -> Settings:
    return Settings(None, (), (), None, "pc", folders, instructions, agents, share_skills, asked)


def git(*arguments: str) -> None:
    subprocess.run(["git", *arguments], check=True, capture_output=True)


@pytest.fixture
def home(tmp_path: Path) -> Home:
    return Home(tmp_path.resolve() / "user")


@pytest.fixture
def app(home: Home, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A checkout, and the folder Claude Code keeps for it, with one note."""
    for variable in ("GIT_DIR", "GIT_INDEX_FILE"):
        monkeypatch.delenv(variable, raising=False)  # conftest.py's remote sets them, as a git hook does
    checkout = home.user / "git" / "app"
    git("init", "--quiet", str(checkout))
    git("-C", str(checkout), "remote", "add", "origin", "git@github.com:you/app.git")
    folder = home.claude_projects / folder_name(str(checkout))
    (folder / "memory").mkdir(parents=True)
    (folder / "session.jsonl").write_text(json.dumps({"cwd": str(checkout)}), encoding="utf-8")
    (folder / "memory" / "build.md").write_text("use make", encoding="utf-8")
    return checkout


@pytest.mark.parametrize(
    ("on", "installed", "named", "asked"),
    [
        (BOTH, ("claude", "copilot"), None, "claude-code"),
        (BOTH, ("copilot",), None, "copilot-cli"),
        (BOTH, (), None, "claude-code"),
        (("claude-code",), ("copilot",), None, "claude-code"),  # Copilot CLI is off, so it doesn't get the notes
        (("copilot-cli",), ("claude",), None, "copilot-cli"),
        (BOTH, ("claude", "copilot"), "copilot-cli", "copilot-cli"),
        (BOTH, ("copilot",), "claude-code", "claude-code"),  # the user's choice stands
        (("copilot-cli",), ("claude", "copilot"), "claude-code", "claude-code"),
        ((), ("claude", "copilot"), None, "claude-code"),
    ],
)
def test_an_installed_agent_that_is_on_consolidates_unless_the_user_names_one(
    on: tuple[str, ...], installed: tuple[str, ...], named: str | None, asked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("memloft.this_machine.which", lambda command: command if command in installed else None)
    assert agent_to_ask(settings(agents=on, asked=named)).name == asked


def test_a_later_agent_consolidates_only_once_it_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    later = replace(COPILOT_CLI, name="later", title="Later", command="later")
    monkeypatch.setattr("memloft.this_machine.AGENTS", (*AGENTS, later))
    monkeypatch.setattr("memloft.this_machine.which", lambda command: command)
    assert agent_to_ask(settings(agents=("later", "copilot-cli"))) == COPILOT_CLI
    with pytest.raises(AskError, match="such as 'later': memloft won't choose"):
        agent_to_ask(settings(agents=("later",)))  # not Claude Code, which is off: the user didn't choose it
    assert agent_to_ask(settings(agents=("later",), asked="later")) == later


def test_an_agent_that_is_always_used_needs_no_folder(home: Home) -> None:
    assert not home.has(COPILOT_CLI)
    assert home.has(replace(COPILOT_CLI, always_used=True))
    home.of(COPILOT_CLI.own).mkdir(parents=True)
    assert home.has(COPILOT_CLI)


def test_no_other_agent_is_asked_for_one_memloft_doesnt_know() -> None:
    with pytest.raises(AskError, match="consolidate.agent names 'codex'"):
        agent_to_ask(settings(asked="codex"))


def use(home: Home, *agents: Agent) -> None:
    """The user has used these agents on this machine."""
    for agent in agents:
        home.of(agent.own).mkdir(parents=True)


def test_setup_offers_the_agents_that_are_used_here_and_off(home: Home) -> None:
    assert agents_to_offer(home, load(home, {})) == []
    use(home, CLAUDE_CODE, COPILOT_CLI)
    assert agents_to_offer(home, load(home, {})) == [COPILOT_CLI]


@pytest.mark.parametrize("variable", ["MEMLOFT_SYNC_AGENTS=claude-code", "MEMLOFT_SYNC_INSTRUCTIONS=false"])
def test_setup_offers_no_agent_if_the_settings_leave_no_choice(home: Home, variable: str) -> None:
    use(home, COPILOT_CLI)
    assert agents_to_offer(home, load(home, dict([variable.split("=")]))) == []


def test_setup_offers_nothing_on_a_machine_that_is_set_up(home: Home) -> None:
    use(home, COPILOT_CLI)
    both = replace(load(home, {}), agents=BOTH)
    assert agents_to_offer(home, load(home, {})) and agents_to_share(home, both) and sharing_is_open(home, both)
    home.repo.mkdir(parents=True)
    assert not agents_to_offer(home, load(home, {}))
    assert not agents_to_share(home, both) and not sharing_is_open(home, both)


@pytest.mark.parametrize(
    ("used", "wanted", "names"),
    [
        ((CLAUDE_CODE, COPILOT_CLI), [COPILOT_CLI], BOTH),
        ((CLAUDE_CODE, COPILOT_CLI), [], ("claude-code",)),
        ((COPILOT_CLI,), [COPILOT_CLI], ("copilot-cli",)),  # Claude Code was only on by default
        ((COPILOT_CLI,), [], ("claude-code",)),
    ],
)
def test_an_agent_the_user_wants_joins_claude_code_only_where_that_is_used(
    home: Home, used: tuple[Agent, ...], wanted: list[Agent], names: tuple[str, ...]
) -> None:
    use(home, *used)
    assert agents_with(home, load(home, {}), wanted) == names


def test_skills_can_be_shared_between_claude_code_and_another_agent_used_here(home: Home) -> None:
    found = load(home, {})
    assert agents_to_share(home, replace(found, agents=BOTH)) == []
    use(home, COPILOT_CLI)
    assert agents_to_share(home, replace(found, agents=BOTH)) == [CLAUDE_CODE, COPILOT_CLI]
    assert agents_to_share(home, replace(found, agents=("claude-code",))) == []
    assert agents_to_share(home, replace(found, agents=("copilot-cli",))) == []


@pytest.mark.parametrize(
    ("variable", "is_open"),
    [
        ("MEMLOFT_SYNC_AGENTS=claude-code", True),  # one agent is enough where other machines share
        ("MEMLOFT_SYNC_AGENTS=copilot-cli", False),
        ("MEMLOFT_SYNC_ACROSS_AGENTS=skills", False),
        ("MEMLOFT_SYNC_INSTRUCTIONS=false", False),
    ],
)
def test_sharing_is_open_while_claude_code_has_skills_to_share_and_nothing_is_chosen(
    home: Home, variable: str, is_open: bool
) -> None:
    use(home, COPILOT_CLI)
    found = load(home, dict([variable.split("=")]))
    assert sharing_is_open(home, found) == is_open


def test_projects_are_found_by_their_sessions_and_in_the_folders_to_search(home: Home, app: Path) -> None:
    clone = app.parent / "clone"
    git("init", "--quiet", str(clone))
    git("-C", str(clone), "remote", "add", "origin", "https://github.com/you/app")
    opened, unopened = folder_name(str(app)), full_folder_name(str(clone))
    assert projects_here(home, settings()).found == {APP: [opened]}
    found = projects_here(home, settings(app.parent))
    assert found.found == {APP: [opened, unopened]}
    assert found.checkouts == {opened: str(app), unopened: str(clone)}


def test_a_project_whose_notes_are_in_the_cloud_is_set_apart(home: Home, app: Path) -> None:
    folder = folder_name(str(app))
    put_record(home.claude, folder, 1, "moved")
    found = projects_here(home, settings())
    assert (found.found, found.in_cloud) == ({}, {APP: [folder]})
    assert found.skipped == {folder: Reason.CLOUD_MEMORY}


def test_no_projects_are_looked_for_with_claude_code_off(home: Home, app: Path) -> None:
    assert projects_here(home, settings(app.parent, agents=())) == Projects({}, {})


def test_a_folder_to_search_that_isnt_one_is_named(tmp_path: Path) -> None:
    file = tmp_path / "file"
    file.write_text("")
    assert missing_folders(settings(tmp_path, file, tmp_path / "gone")) == [file, tmp_path / "gone"]


def test_a_folder_to_search_that_isnt_ours_to_read_is_named(tmp_path: Path) -> None:
    folder = tmp_path / "private" / "git"
    folder.mkdir(parents=True)
    with locked(folder.parent):
        assert missing_folders(settings(tmp_path, folder)) == [folder]


def test_the_scope_has_the_checkout_of_a_project_whose_notes_are_in_the_cloud() -> None:
    projects = Projects({APP: ["a"]}, {}, {"a": "/a", "b": "/b", "c": "/c"}, {APP: ["b"], "host.com/you/lib": ["c"]})
    scope = scope_of(settings(instructions=False), projects)
    assert scope.projects == {APP: ["a"]}
    assert scope.checkouts == {APP: ["/a", "/b"], "host.com/you/lib": ["/c"]}
    assert (scope.instructions, scope.agents, scope.share_skills) == (False, ("claude-code",), False)
    assert scope_of(settings(share_skills=True), Projects({}, {})).share_skills


def test_a_hooks_work_finds_the_projects_once_and_only_when_it_needs_them(home: Home, app: Path, remote: Path) -> None:
    setup.init(
        home,
        URL,
        home.config,
        machine="pc",
        why_not_private=lambda url: None,
        gather=lambda: Notes({}),
    )
    looked, asked = [], []

    def find() -> Projects:
        looked.append(True)
        return projects_here(home, settings())

    def why_not_private(url: str) -> None:
        asked.append(url)

    work = hook_work(home, settings(), find, why_not_private)
    before = work.fingerprint()
    assert work.project(str(app)) == APP
    assert work.project(str(home.user)) is None
    assert not looked

    assert work.has_changes()
    assert [change.file.path for change in work.sync().changes] == ["memory/build.md"]
    assert asked  # nothing is pushed before that
    assert not work.has_changes()
    assert work.not_local() is None
    assert len(looked) == 1
    assert work.fingerprint() == before
    (home.claude_projects / folder_name(str(app)) / "memory" / "test.md").write_text("use pytest", encoding="utf-8")
    assert work.fingerprint() != before


def test_a_hook_looks_at_the_shared_skills_if_agents_share_them(home: Home) -> None:
    def fingerprint(share: bool) -> str:
        return hook_work(home, settings(share_skills=share), lambda: Projects({}, {}), lambda _: None).fingerprint()

    before = {share: fingerprint(share) for share in (False, True)}
    skill = home.user / ".agents" / "skills" / "release" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("tag it", encoding="utf-8")
    assert fingerprint(False) == before[False]
    assert fingerprint(True) != before[True]

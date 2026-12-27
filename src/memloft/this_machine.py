"""What there is to sync on this machine, and the work its hooks need done. Prints nothing: the caller says what is
wrong and what is being done."""

import os
import sys
from collections.abc import Callable, Collection
from functools import cache
from pathlib import Path
from shutil import which

from memloft import cloud_memory, hook_events, machine_sync, transcripts
from memloft.agents import AGENTS, CLAUDE_CODE, COPILOT_CLI, Agent, folders_of
from memloft.checkouts import find_checkouts
from memloft.git import Finder, look
from memloft.home import Home
from memloft.machine_sync import Scope
from memloft.projects import Checkout, Projects, add_checkouts, find_projects, project_key, set_apart
from memloft.proposals import AskError
from memloft.settings import Settings, Source
from memloft.sync import Side


def claude_code_is_on(settings: Settings) -> bool:
    """Whether memloft syncs Claude Code's files."""
    return CLAUDE_CODE.name in settings.agents


def agents_on(settings: Settings) -> list[Agent]:
    return [agent for agent in AGENTS if agent.name in settings.agents]


# The agents that consolidate without being named. One memloft supports later only does once consolidate.agent names it:
# until then, a user who turns it on to sync its files would also send their notes to its company without choosing to
ASKED_UNNAMED = (CLAUDE_CODE, COPILOT_CLI)


def agent_to_ask(settings: Settings) -> Agent:
    """The agent that consolidates: the one the settings name, or else the first of ASKED_UNNAMED that is on and whose
    command is installed. Claude Code is on by default, so that it is on doesn't mean that the user has it.

    If none is installed, it is the first of them that is on, and asking it says what is missing. If no agent is on,
    there is nothing to ask. If only others are, the user has to name one."""
    name = settings.consolidate_agent
    if name is None:
        on = [agent for agent in agents_on(settings) if agent in ASKED_UNNAMED]
        others = [agent.name for agent in agents_on(settings) if agent not in ASKED_UNNAMED]
        if others and not on:
            raise AskError(f"set consolidate.agent to the agent to ask, such as {others[0]!r}: memloft won't choose")
        return next((agent for agent in on if which(agent.command)), on[0] if on else CLAUDE_CODE)
    for agent in AGENTS:
        if agent.name == name:
            return agent
    # Another agent isn't asked instead: it would send the user's notes to a company they didn't choose
    raise AskError(f"consolidate.agent names {name!r}, which isn't an agent memloft knows")


def agents_off(home: Home, settings: Settings) -> list[Agent]:
    """The agents that are off, but for those that aren't used on this machine anyway."""
    return [agent for agent in AGENTS if agent.name not in settings.agents and home.of(agent.own).is_dir()]


def agents_missing(home: Home, settings: Settings) -> list[Agent]:
    """The agents that are on, but aren't used on this machine."""
    return [agent for agent in agents_on(settings) if not home.has(agent)]


def _is_open(home: Home, settings: Settings, key: str) -> bool:
    """Whether init and join may still ask what a setting about the user's own files should be: nothing has set it,
    those files are synced, and this machine isn't set up yet."""
    (setting,) = (setting for setting in settings.all if setting.key == key)
    return setting.source is Source.DEFAULT and settings.sync_instructions and not home.repo.exists()


def without_claude_code(home: Home) -> bool:
    """Whether the user doesn't use Claude Code on this machine. Home.has always counts it."""
    return not home.claude.is_dir()


def agents_to_offer(home: Home, settings: Settings) -> list[Agent]:
    """The agents that init and join ask about: those that are off and used here, if the user hasn't chosen yet."""
    return agents_off(home, settings) if _is_open(home, settings, "sync.agents") else []


def agents_with(home: Home, settings: Settings, wanted: Collection[Agent]) -> tuple[str, ...]:
    """The names of the agents to sync, once the user wants these of the agents_to_offer."""
    # Claude Code is only on by default here. If the user doesn't use it, a yes is for the other alone
    instead = wanted and without_claude_code(home)
    return tuple(agent.name for agent in AGENTS if agent in wanted or (agent.name in settings.agents and not instead))


def sharing_is_open(home: Home, settings: Settings) -> bool:
    """Whether init and join may ask to share skills between agents. Claude Code's are the ones to share."""
    return claude_code_is_on(settings) and _is_open(home, settings, "sync.across_agents")


def agents_to_share(home: Home, settings: Settings) -> list[Agent]:
    """The agents that init and join ask to share skills between: Claude Code and the others that are on and used here.
    Empty if there are no others, or if the user has chosen already."""
    agents = [agent for agent in agents_on(settings) if home.has(agent)]
    return agents if len(agents) > 1 and sharing_is_open(home, settings) else []


def missing_folders(settings: Settings) -> list[Path]:
    """The folders the settings say to search for checkouts that aren't folders."""
    # Not Path.is_dir: before Python 3.14, it raises PermissionError inside a folder that isn't the user's to read
    return [folder for folder in settings.checkout_folders if not os.path.isdir(folder)]


def projects_here(home: Home, settings: Settings) -> Projects:
    """Every project on this machine and its folders, including those a sync would create."""
    if not claude_code_is_on(settings):
        return Projects({}, {})  # they are found through Claude Code's folders, and only for its files
    ignore_case = sys.platform in ("win32", "darwin")
    finder = Finder()
    projects = find_projects(transcripts.folders(home.claude_projects), finder.look, ignore_case=ignore_case)
    paths = [str(path) for folder in settings.checkout_folders for path in find_checkouts(folder)]
    checkouts = [Checkout(path, remote) for path, remote in finder.remotes({path: path for path in paths}).items()]
    projects = add_checkouts(projects, checkouts, ignore_case=ignore_case)
    folders = [folder for folders in projects.found.values() for folder in folders]
    return set_apart(projects, cloud_memory.in_cloud(home.claude, folders))


def scope_of(settings: Settings, projects: Projects) -> Scope:
    """What the settings say to sync of these projects."""
    # CLAUDE.local.md is in the checkout, also of a project whose notes are in the user's Claude account
    checkouts: dict[str, list[str]] = {}
    for key, folders in (*projects.found.items(), *projects.in_cloud.items()):
        checkouts.setdefault(key, []).extend(projects.checkouts[folder] for folder in folders)
    return Scope(
        projects.found,
        instructions=settings.sync_instructions,
        checkouts=checkouts,
        agents=settings.agents,
        share_skills=settings.share_skills,
    )


def hook_work(
    home: Home,
    settings: Settings,
    find: Callable[[], Projects],
    why_not_private: Callable[[str], str | None],
) -> hook_events.Work:
    """The slow things a hook may need, none of them done until it does. find gives the projects on this machine."""
    # A hook can need them twice, and finding them asks git about every checkout
    projects = cache(find)

    def scope() -> Scope:
        return scope_of(settings, projects())

    def sync() -> machine_sync.Report:
        copy = machine_sync.open_repo(home, settings.repo_url)
        return machine_sync.sync(home, copy, scope(), machine=settings.machine_name, why_not_private=why_not_private)

    def has_changes() -> bool:
        copy = machine_sync.open_repo(home, settings.repo_url)
        state = machine_sync.state(home, copy, scope(), machine=settings.machine_name)
        return any(change.origin is Side.MACHINE for change in state.waiting)

    def project(folder: str) -> str | None:
        checkout = look(folder).checkout
        return project_key(checkout.remote) if checkout and checkout.remote else None

    def fingerprint() -> str:
        folders = folders_of(agents_on(settings), share_skills=settings.share_skills)
        return hook_events.fingerprint({folder: home.of(folder) for folder in folders})

    return hook_events.Work(
        sync,
        has_changes,
        fingerprint,
        project,
        lambda: cloud_memory.warning(projects().in_cloud),
    )

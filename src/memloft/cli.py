"""The memloft command. Only this module prints or reads the terminal, and progress.py shows there what it is doing; the
rest of the package returns values."""

import argparse
import io
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from shutil import which
from typing import Any, Protocol

from memloft import (
    __version__,
    claude_code,
    claude_hooks,
    cloud_memory,
    consolidate,
    copilot_cli,
    copilot_hooks,
    github,
    hook_events,
    hook_state,
    machine_sync,
    report,
    setup,
    this_machine,
)
from memloft.agents import AGENTS, CLAUDE, CLAUDE_CODE, COPILOT_CLI, SHARED, Agent
from memloft.claude_hooks import HooksError
from memloft.consolidate import ConsolidateError
from memloft.git import GitError
from memloft.home import Home
from memloft.machine_sync import File, NotReady
from memloft.manifest import ManifestError
from memloft.notes import Notes, gather, with_claude_md
from memloft.progress import CHECKING, FETCHING, Progress
from memloft.projects import Projects
from memloft.proposals import ANSWER, Ask, AskError, Task
from memloft.remote import why_not_private
from memloft.settings import SKILLS, Chosen, Setting, Settings, SettingsError, Source, env_name, load, with_repo_url
from memloft.this_machine import claude_code_is_on, hook_work, scope_of
from memloft.working_copy import WorkingCopy

# The exit code when the user stops memloft with Ctrl-C, as shells have it
STOPPED = 130

DESCRIPTION = (
    "Back up the memories Claude Code keeps, sync them across your machines through a private git repo of your own, "
    "and consolidate what each machine learned. Your coding agents' hooks run it while you work, and memloft sync "
    "syncs now. It can sync GitHub Copilot CLI's instructions and skills too."
)


def parser() -> argparse.ArgumentParser:
    # Without abbreviations: a script that uses --js for --json would break once another option starts with --js
    p = argparse.ArgumentParser(prog="memloft", description=DESCRIPTION, allow_abbrev=False)
    _add_common_options(p)
    commands = p.add_subparsers(title="commands", dest="command", metavar="<command>")

    for name, about in (
        ("init", "set up the first machine and the memory repo"),
        ("join", "add this machine to a memory repo another one set up"),
    ):
        p_setup = _add_command(commands, name, about)
        p_setup.add_argument("url", metavar="<repo-url>", help="an HTTPS or SSH URL of a private git repo of yours")
        p_setup.add_argument("--no-hooks", action="store_true", help="don't turn automatic sync on")
        p_setup.add_argument(
            "--agents",
            type=_agents,
            metavar="NAMES",
            help="the coding agents to sync on this machine, such as claude-code,copilot-cli. Without it, memloft asks",
        )
        p_setup.add_argument(
            "--across-agents",
            type=_across_agents,
            metavar="WHAT",
            help="what your agents share on this machine: skills, or none. Without it, memloft asks if you use two",
        )
    _add_command(commands, "sync", "pull, merge and push everything now")
    status = _add_command(commands, "status", "show what is synced, waiting or in conflict. Changes nothing")
    _add_command(commands, "diff", "show what a sync would change, line by line. Changes no memories")
    _add_command(
        commands,
        "consolidate",
        "have a coding agent settle conflicts and duplicate notes, and open a pull request in the memory repo",
    )
    config = _add_command(commands, "config", "show the settings and where each came from. Changes nothing")
    hooks = _add_command(commands, "hooks", "turn automatic sync on or off on this machine")
    hook_commands = hooks.add_subparsers(title="commands", dest="hooks_command", metavar="<command>")
    _add_command(hook_commands, "install", "turn automatic sync on: add memloft's hooks to each agent that is on")
    _add_command(hook_commands, "remove", "turn automatic sync off: take memloft's hooks out again")
    hooks_status = _add_command(hook_commands, "status", "say whether automatic sync is on. Changes nothing")
    hooks_run = _add_command(hook_commands, "run", "what the installed hooks call; not for use by hand")
    # run_hook reads it on its own: this is for the help
    hooks_run.add_argument("--agent", metavar="NAME", help="the agent whose hook it is. Without it, Claude Code")
    hooks.set_defaults(print_help=hooks.print_help)
    for p_json in (status, config, hooks_status):
        p_json.add_argument("--json", action="store_true", help="print one JSON object, for scripts")
    return p


def _agents(text: str) -> tuple[str, ...]:
    """What --agents names, in memloft's own order."""
    names = {name.strip() for name in text.split(",")}
    known = [agent.name for agent in AGENTS]
    if not names <= set(known):
        raise argparse.ArgumentTypeError(f"memloft knows {', '.join(known)}: name one or more, with commas in between")
    return tuple(name for name in known if name in names)


def _across_agents(text: str) -> bool:
    """What --across-agents names: whether skills are shared."""
    if text not in (SKILLS, "none"):
        raise argparse.ArgumentTypeError(f"memloft can share {SKILLS}: write {SKILLS}, or none")
    return text == SKILLS


def _add_command(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]", name: str, about: str
) -> argparse.ArgumentParser:
    p = commands.add_parser(name, help=about, description=f"{about[0].upper()}{about[1:]}.", allow_abbrev=False)
    _add_common_options(p, suppress=True)
    return p


def _add_common_options(p: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    """The options that work both before and after the command. suppress is for the ones after it: without the option
    there, what was given before the command stays."""
    p.add_argument("--version", action="version", version=f"memloft {__version__}")
    p.add_argument(
        "--config",
        metavar="FILE",
        type=Path,
        default=argparse.SUPPRESS if suppress else None,
        help="read this settings file instead of ~/.memloft/config.toml",
    )
    p.add_argument(
        "--quiet",
        action="store_true",
        default=argparse.SUPPRESS if suppress else False,
        help="print only problems: errors, warnings and conflicts",
    )


def main(argv: list[str] | None = None) -> int:
    try:
        return _main(sys.argv[1:] if argv is None else argv)
    except KeyboardInterrupt:
        print("memloft: stopped", file=sys.stderr)
        return STOPPED


def _main(argv: list[str]) -> int:
    # A path can hold characters a redirected Windows output can't encode: print those escaped instead of failing
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")
    if _is_hook_run(argv):
        return run_hook(argv)
    p = parser()
    args = p.parse_args(argv)
    if args.command is None:
        p.print_help(sys.stdout)
        return 0
    if args.command == "hooks" and args.hooks_command is None:
        args.print_help(sys.stdout)
        return 0
    home = Home(Path.home())
    try:
        # init and join write the settings file, so it doesn't have to be there yet
        settings = load(home, os.environ, args.config, config_can_be_new=args.command in ("init", "join"))
    except SettingsError as e:
        for problem in e.problems:
            print(f"memloft: error: {problem}", file=sys.stderr)
        return 1
    # Those of init and join come once the agents are chosen
    moved = [] if args.command in ("init", "join") else moved_folders(home, settings, os.environ)
    for warning in (*settings.warnings, *moved):
        print(f"memloft: warning: {warning}", file=sys.stderr)
    try:
        return run(args, home, settings, progress_for(args))
    except SettingsError as e:
        for problem in e.problems:
            print(f"memloft: error: {problem}", file=sys.stderr)
        return 1
    except (
        AskError,
        ConsolidateError,
        GitError,
        HooksError,
        ManifestError,
        NotReady,
        OSError,
        setup.SetupError,
    ) as e:
        print(f"memloft: error: {e}", file=sys.stderr)
        return 1


def moved_folders(home: Home, settings: Settings, environ: Mapping[str, str]) -> list[str]:
    """A warning for each agent that is told to keep its files where memloft doesn't look."""
    warnings = []
    for agent in (CLAUDE_CODE, *(agent for agent in this_machine.agents_on(settings) if agent != CLAUDE_CODE)):
        folder, ours = environ.get(agent.moved_by), home.user / agent.own.path
        if folder and os.path.normcase(os.path.realpath(folder)) != os.path.normcase(os.path.realpath(ours)):
            warnings.append(
                f"{agent.moved_by} tells {agent.title} to keep its files in {folder}, and memloft doesn't support that "
                f"yet: it only looks in {ours}"
            )
    return warnings


def progress_for(args: argparse.Namespace) -> Progress:
    """What shows that memloft is working: nothing for a script, or with --quiet."""
    silent = args.quiet or getattr(args, "json", False) or sys.stderr is None or not sys.stderr.isatty()
    return Progress(None if silent else sys.stderr)


def run(args: argparse.Namespace, home: Home, settings: Settings, progress: Progress) -> int:
    if args.command in ("init", "join"):
        check_settings(settings, args.url)
        check_options(home, settings, args)
        ask = can_ask() and not args.quiet
        agents = choose_agents(home, settings, args.agents, ask=ask)
        if agents is not None:
            settings = replace(settings, agents=agents)
        share_skills = choose_to_share(home, settings, named=args.across_agents, ask=ask)
        if share_skills is not None:
            settings = replace(settings, share_skills=share_skills)
        chosen = set_up_with(settings, _said(agents, share_skills))
        for warning in moved_folders(home, settings, os.environ):
            print(f"memloft: warning: {warning}", file=sys.stderr)
        hooks = not args.no_hooks
        if args.command == "init":
            return init(home, settings, args.url, args.config, progress, chosen=chosen, hooks=hooks, quiet=args.quiet)
        may_ask = can_ask_at_join(settings, share_skills, ask=ask)
        return join(
            home, settings, args.url, args.config, progress, chosen=chosen, hooks=hooks, quiet=args.quiet, ask=may_ask
        )
    if args.command == "sync":
        return sync(home, settings, progress, quiet=args.quiet)
    if args.command == "status":
        return status(home, settings, progress, quiet=args.quiet, as_json=args.json)
    if args.command == "diff":
        return diff(home, settings, progress, quiet=args.quiet)
    if args.command == "consolidate":
        return consolidate_memories(home, settings, progress, quiet=args.quiet)
    if args.command == "hooks":
        if args.hooks_command == "install":
            install_hooks(home, settings, args.config, quiet=args.quiet)
        elif args.hooks_command == "remove":
            remove_hooks(home, quiet=args.quiet)
        else:
            hooks_status(home, settings, quiet=args.quiet, as_json=args.json)
        return 0
    if args.json:
        print(config_json(settings))
    elif not args.quiet:
        print(config_text(settings, home))
    return 0


def can_ask() -> bool:
    """Whether somebody is there to answer a question: a script isn't."""
    return all(stream is not None and stream.isatty() for stream in (sys.stdin, sys.stderr))


def check_options(home: Home, settings: Settings, args: argparse.Namespace) -> None:
    """Refuse options that say otherwise than the settings, before any question is asked."""
    found = {setting.key: setting for setting in settings.all}
    if args.agents is not None and found["sync.agents"].source is Source.ENVIRONMENT:
        if set(args.agents) != set(settings.agents):
            raise SettingsError([f"{env_name('sync.agents')} names other agents than --agents: take one of them out"])
    if args.across_agents is not None and found["sync.across_agents"].source is Source.ENVIRONMENT:
        if args.across_agents != settings.share_skills:
            raise SettingsError([f"{env_name('sync.across_agents')} says otherwise than --across-agents: take one out"])
    options = Chosen(args.agents, args.across_agents, _said(args.agents, args.across_agents))
    with_repo_url(args.config or home.config, args.url, options)  # only for its errors: it writes nothing


def set_up_with(settings: Settings, said: frozenset[str]) -> Chosen:
    """What goes in the settings file: what the user said, and what the machine gets by default, so that a later version
    with other defaults doesn't change what it syncs. An environment variable stays the user's: its value isn't
    saved."""
    found = {setting.key: setting.source for setting in settings.all}
    saved = {key for key in ("sync.agents", "sync.across_agents") if key in said or found[key] is Source.DEFAULT}
    return Chosen(
        settings.agents if "sync.agents" in saved else None,
        settings.share_skills if "sync.across_agents" in saved else None,
        said,
    )


def _said(agents: tuple[str, ...] | None, share_skills: bool | None) -> frozenset[str]:
    """The settings that the user gave with an option or an answer."""
    said = {"sync.agents": agents, "sync.across_agents": share_skills}
    return frozenset(key for key, value in said.items() if value is not None)


def choose_agents(
    home: Home, settings: Settings, named: tuple[str, ...] | None, *, ask: bool
) -> tuple[str, ...] | None:
    """The agents to sync from now on: those named with --agents, or else what the user answers about each one that is
    on this machine and off. None if there is nothing to choose, so the settings stay as they are."""
    (setting,) = (setting for setting in settings.all if setting.key == "sync.agents")
    if named is not None:
        return named
    if not ask or setting.source is not Source.DEFAULT or not settings.sync_instructions or home.repo.exists():
        return None
    off = this_machine.agents_off(home, settings)
    if not off:
        return None
    alone = not home.claude.is_dir()
    yes = [agent.name for agent in off if wants(agent, alone=alone)]
    # Claude Code is only on by default here. Without ~/.claude the user doesn't use it: a yes is for the other alone
    wanted = set(yes) if alone and yes else {*settings.agents, *yes}
    return tuple(agent.name for agent in AGENTS if agent.name in wanted)


SHARE_QUESTION = "Share your skills between them?"
SHARING = f"those in {CLAUDE.shown}/skills also go to {SHARED.shown}/skills, and the other way round"


def choose_to_share(home: Home, settings: Settings, *, named: bool | None, ask: bool) -> bool | None:
    """Whether agents share their skills from now on: what --across-agents says, or else what the user answers, if
    Claude Code and another agent are on and used here. None if there is nothing to choose, as for choose_agents."""
    (setting,) = (setting for setting in settings.all if setting.key == "sync.across_agents")
    if named is not None:
        return named
    others = [agent for agent in this_machine.agents_on(settings) if agent != CLAUDE_CODE and home.has(agent)]
    if not ask or setting.source is not Source.DEFAULT or not settings.sync_instructions or home.repo.exists():
        return None
    if not others or not this_machine.claude_code_is_on(settings):
        return None
    names = " and ".join(agent.title for agent in (CLAUDE_CODE, *others))
    return asks_to_share(f"memloft can keep your skills the same for {names}: {SHARING}.", SHARE_QUESTION)


def can_ask_at_join(settings: Settings, share_skills: bool | None, *, ask: bool) -> bool:
    """Whether join may ask about sharing once it sees that other machines share: if nothing has answered it yet."""
    (setting,) = (setting for setting in settings.all if setting.key == "sync.across_agents")
    undecided = share_skills is None and setting.source is Source.DEFAULT
    return ask and undecided and settings.sync_instructions and this_machine.claude_code_is_on(settings)


def wants(agent: Agent, *, alone: bool) -> bool:
    """Ask whether to sync an agent. Only a clear yes is one, since it uploads files. alone is for a machine without
    Claude Code."""
    folders = " and ".join(folder.shown for folder in agent.folders)
    too = "" if alone else " too"
    print(
        f"You use {agent.title} on this machine{too}. memloft can sync its instructions and skills, in {folders}. It "
        "uploads them to your memory repo as they are, so look for secrets in them first.",
        file=sys.stderr,
    )
    return says_yes(f"Sync {agent.title}{too}?")


def asks_to_share(about: str, question: str) -> bool:
    """Ask whether to share skills between agents. about says what that does."""
    print(
        f"{about} Answer the same on all of your machines. Other tools put skills in {SHARED.shown}/skills too, and "
        "Claude Code runs what a skill says, so look through that folder first.",
        file=sys.stderr,
    )
    return says_yes(question)


def says_yes(question: str) -> bool:
    while True:
        print(f"{question} [y/N] ", end="", file=sys.stderr, flush=True)
        answer = sys.stdin.readline()
        if answer.strip().lower() in ("y", "yes"):
            return True
        if answer.strip().lower() in ("", "n", "no"):
            return False


def init(
    home: Home,
    settings: Settings,
    url: str,
    config: Path | None,
    progress: Progress,
    *,
    chosen: Chosen,
    hooks: bool,
    quiet: bool,
) -> int:
    projects = projects_here(home, settings, progress)

    def collect() -> Notes:
        notes = gather(home.claude_projects, projects.found)
        return (
            with_claude_md(notes, home.claude) if settings.sync_instructions and claude_code_is_on(settings) else notes
        )

    with progress.show(CHECKING):
        notes = setup.init(
            home,
            url,
            config or home.config,
            machine=settings.machine_name,
            why_not_private=why_not_private,
            gather=collect,
            chosen=chosen,
            step=progress.step,
        )
    if not quiet:
        claude_md = " and your CLAUDE.md" if notes.has_claude_md else ""
        print(f"Set up the memory repo {url} with {notes.count} notes from {notes.projects} projects{claude_md}.")
    return finish_setup(home, settings, projects, config, progress, hooks=hooks, quiet=quiet)


def join(
    home: Home,
    settings: Settings,
    url: str,
    config: Path | None,
    progress: Progress,
    *,
    chosen: Chosen,
    hooks: bool,
    quiet: bool,
    ask: bool = False,
) -> int:
    """ask is whether the user may be asked to share skills, if other machines do."""
    projects = projects_here(home, settings, progress)

    def decide(copy: WorkingCopy) -> Chosen:
        nonlocal settings
        if not ask or not machine_sync.others_share(copy, settings.machine_name):
            return chosen
        about = f"Your other machines keep your skills the same for Claude Code and other agents: {SHARING}."
        with progress.hidden():
            share = asks_to_share(about, "Share your skills on this machine too?")
        settings = replace(settings, share_skills=share)
        return set_up_with(settings, chosen.said | {"sync.across_agents"})

    with progress.show(CHECKING):
        setup.join(
            home,
            url,
            config or home.config,
            why_not_private=why_not_private,
            chosen=chosen,
            decide=decide,
            step=progress.step,
        )
    if not quiet:
        print(f"This machine now uses the memory repo {url}.")
    return finish_setup(home, settings, projects, config, progress, hooks=hooks, quiet=quiet)


def finish_setup(
    home: Home,
    settings: Settings,
    projects: Projects,
    config: Path | None,
    progress: Progress,
    *,
    hooks: bool,
    quiet: bool,
) -> int:
    """The last steps of init and join, once this machine has its working copy. One that fails doesn't stop the other:
    running init or join again is refused from here on."""
    problem = None
    if hooks:
        try:
            install_hooks(home, settings, config, quiet=quiet)
        except (HooksError, OSError) as e:
            problem = NotReady(
                f"this machine is set up, but automatic sync isn't on: {e}. Then run memloft hooks install"
            )
    code = first_sync(home, settings, projects, progress, quiet=quiet)
    if problem:
        raise problem
    return code


def first_sync(home: Home, settings: Settings, projects: Projects, progress: Progress, *, quiet: bool) -> int:
    """The last step of init and join. It also records what both sides hold, which later syncs compare with."""
    try:
        copy = WorkingCopy(home.repo)
        return sync_projects(home, settings, copy, projects, progress, quiet=quiet, say_nothing_to_do=False)
    except (GitError, ManifestError, OSError) as e:
        raise NotReady(f"this machine is set up, but its first sync failed: {e}. Run memloft sync to finish") from e


def sync(home: Home, settings: Settings, progress: Progress, *, quiet: bool) -> int:
    copy = machine_sync.open_repo(home, settings.repo_url)
    return sync_projects(home, settings, copy, projects_here(home, settings, progress), progress, quiet=quiet)


def sync_projects(
    home: Home,
    settings: Settings,
    copy: WorkingCopy,
    projects: Projects,
    progress: Progress,
    *,
    quiet: bool,
    say_nothing_to_do: bool = True,
) -> int:
    with progress.show(FETCHING):
        done = machine_sync.sync(
            home,
            copy,
            scope_of(settings, projects),
            machine=settings.machine_name,
            why_not_private=why_not_private,
            waiting=lambda: _say_waiting(progress, quiet),
            step=progress.step,
        )
    # So that the hooks don't say again what is said here
    news = hook_state.record(home, done)
    if not quiet and (done.changes or say_nothing_to_do):
        print(report.sync_text(done, copy.url()))
    if news.started_over:
        print(f"memloft: warning: {machine_sync.STARTED_OVER}", file=sys.stderr)
    for file in done.busy:
        print(f"memloft: warning: {file} changed during the sync: the next one takes it", file=sys.stderr)
    _warn_not_local(projects)
    _warn_left_out(done.left_out)
    return _say_conflicts(done.conflicts)


def status(home: Home, settings: Settings, progress: Progress, *, quiet: bool, as_json: bool) -> int:
    # It works before init and join too
    copy = machine_sync.open_repo(home, settings.repo_url) if home.repo.exists() else None
    projects = projects_here(home, settings, progress)
    with progress.show("comparing files"):
        scope = scope_of(settings, projects)
        state = machine_sync.state(home, copy, scope, machine=settings.machine_name) if copy else None
    _warn_not_local(projects)
    if state and state.others_share:
        print(
            "memloft: warning: another machine shares its skills between agents, and this one doesn't, so the skills "
            'in ~/.claude/skills no longer match. Share them here too: across_agents = ["skills"] under [sync] in the '
            "settings file",
            file=sys.stderr,
        )
    if as_json:
        print(report.status_json(projects, settings.machine_name, state))
    elif not quiet:
        off, missing = this_machine.agents_off(home, settings), this_machine.agents_missing(home, settings)
        print(report.status_text(projects, settings.machine_name, state, off=off, missing=missing))
    elif state:
        _warn_left_out(state.left_out)
        _say_conflicts(state.conflicts)
    return 3 if state and state.conflicts else 0


def diff(home: Home, settings: Settings, progress: Progress, *, quiet: bool) -> int:
    copy = machine_sync.open_repo(home, settings.repo_url)
    projects = projects_here(home, settings, progress)
    with progress.show(FETCHING):
        outlook = machine_sync.look_ahead(
            home,
            copy,
            scope_of(settings, projects),
            waiting=lambda: _say_waiting(progress, quiet),
            step=progress.step,
        )
    if not quiet:
        print(report.diff_text(outlook, projects))
    _warn_not_local(projects)
    _warn_left_out(outlook.left_out)
    return _say_conflicts(outlook.conflicts)


class Asker(Protocol):
    """How an agent is asked a question, through its own command."""

    def find(self) -> str: ...

    def ask(self, command: str, prompt: str, schema: Mapping[str, Any]) -> Any: ...


ASKERS: Mapping[str, Asker] = {CLAUDE_CODE.name: claude_code, COPILOT_CLI.name: copilot_cli}


def consolidate_memories(home: Home, settings: Settings, progress: Progress, *, quiet: bool) -> int:
    agent = this_machine.agent_to_ask(settings)

    def ask() -> Ask:
        asker = ASKERS[agent.name]
        command = asker.find()
        return lambda prompt: asker.ask(command, prompt, ANSWER)

    def say_starting(tasks: list[Task]) -> None:
        if not quiet:
            names = ", ".join(consolidate.name_of(task.project) for task in tasks)
            with progress.hidden():
                print(f"Asking {agent.title} about {names}. This can take several minutes.", flush=True)

    def say_keeping(notes: list[str]) -> None:
        if not quiet:
            with progress.hidden():
                for note in notes:
                    print(f"{agent.title} left {note} as it is, so it stays, though it had been deleted in one place.")

    url = machine_sync.open_repo(home, settings.repo_url).url()
    with progress.show(CHECKING):
        done = consolidate.run(
            home,
            url,
            machine=settings.machine_name,
            agents=settings.agents,
            instructions=settings.sync_instructions,
            share_skills=settings.share_skills,
            why_not_private=why_not_private,
            asked=agent.title,
            ask=ask,
            pull_requests=github,
            starting=say_starting,
            keeping=say_keeping,
            now=datetime.now(UTC),
            step=progress.step,
        )
    for failure in consolidate.failures(done.proposals.failed):
        print(f"memloft: warning: {failure}", file=sys.stderr)
    if quiet:
        return 0
    if done.link:
        print(f"Opened {done.link}\nReview it and merge it, then run memloft sync. Until then, no machine changes.")
    elif done.tasks:
        print(f"{agent.title} had no changes to propose.")
    elif not settings.agents:
        print("Nothing to consolidate: sync.agents names no agent, so every one is off.")
    else:
        print("Nothing to consolidate: the memory repo has no conflicts, and no notes that look like duplicates.")
    return 0


class HookFile(Protocol):
    """How memloft's hooks are put in the file an agent reads them from."""

    def installed(self, path: Path) -> dict[str, bool]: ...

    def install(self, path: Path, command: str) -> bool: ...

    def remove(self, path: Path) -> bool: ...


HOOK_FILES: Mapping[str, HookFile] = {CLAUDE_CODE.name: claude_hooks, COPILOT_CLI.name: copilot_hooks}


def install_hooks(home: Home, settings: Settings, config: Path | None, *, quiet: bool) -> None:
    missing = this_machine.agents_missing(home, settings)
    here = [agent for agent in this_machine.agents_on(settings) if agent not in missing]
    for agent in missing:
        print(
            f"memloft: warning: added no hooks for {agent.title}, since {agent.own.shown} isn't there. Once you use it "
            "on this machine, run memloft hooks install",
            file=sys.stderr,
        )
    if not here:
        if not missing:
            print(
                f"memloft: warning: added no hooks, since sync.agents doesn't name {CLAUDE_CODE.name}: nothing syncs "
                "by itself",
                file=sys.stderr,
            )
        return
    for agent in here:
        file = home.hooks_file(agent)
        changed = HOOK_FILES[agent.name].install(file, claude_hooks.command(config, agent))
        if not quiet:
            print(f"Automatic sync is {'now on' if changed else 'already on'}: the hooks are in {file}.")
    if which("memloft") is None:
        print(
            "memloft: warning: the hooks run the memloft command, which isn't on the PATH: until it is, nothing syncs "
            "by itself",
            file=sys.stderr,
        )


def remove_hooks(home: Home, *, quiet: bool) -> None:
    # Also of an agent that is off: its hooks do nothing, and this is how to be rid of them
    changed = [HOOK_FILES[agent.name].remove(home.hooks_file(agent)) for agent in AGENTS]
    if not quiet:
        print(f"Automatic sync is {'now off' if any(changed) else 'already off'}. memloft sync still works.")


def hooks_status(home: Home, settings: Settings, *, quiet: bool, as_json: bool) -> None:
    found = {agent.name: HOOK_FILES[agent.name].installed(home.hooks_file(agent)) for agent in AGENTS}
    if as_json:
        print(report.hooks_json([(agent.name, home.hooks_file(agent), found[agent.name]) for agent in AGENTS]))
    elif not quiet:
        for agent in AGENTS:
            # Nothing to say of one that isn't used, unless its hooks are there
            used = agent == CLAUDE_CODE or (agent.name in settings.agents and home.has(agent))
            if used or any(found[agent.name].values()):
                print(report.hooks_text(agent.name, home.hooks_file(agent), found[agent.name], settings.agents))


def _is_hook_run(argv: Sequence[str]) -> bool:
    """Whether this is memloft hooks run, with anything else on the command line too."""
    words = []
    arguments = iter(argv)
    for argument in arguments:
        if argument in ("--config", "--agent"):
            next(arguments, None)
        elif not argument.startswith("-"):
            words.append(argument)
    # Not only at the start: the value of an option this version doesn't know can come first
    return ("hooks", "run") in pairwise(words)


def run_hook(argv: Sequence[str]) -> int:
    """memloft hooks run. Whatever goes wrong, it exits with 0: an agent can take 2 as an order to block."""
    name, agent = "", CLAUDE_CODE
    try:
        if {"-h", "--help", "--version"} & set(argv):
            parser().parse_args(argv)
        # Arguments it doesn't know are left alone: a later version's hooks may have them
        options = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
        options.add_argument("--config", type=Path)
        # Without a name it is Claude Code, as the hooks 0.1.0 installed have it
        options.add_argument("--agent", default=CLAUDE_CODE.name)
        args, _ = options.parse_known_args(argv)
        known: list[Agent] = [each for each in AGENTS if each.name == args.agent]
        if not known:
            return 0  # a later memloft's hook
        agent = known[0]
        if sys.stdin is None or sys.stdin.isatty():
            raise ValueError("memloft hooks run is for an agent's hooks, which pass it an event: run memloft sync")
        event = hook_events.read_event(sys.stdin.buffer.read(), os.environ)
        name = event.name
        if name not in agent.hooks:
            return 0  # before the settings are read: an older memloft's hook on every message has nothing to say
        home = Home(Path.home())
        settings = load(home, os.environ, args.config)
        if agent.name not in settings.agents:
            # Not even a look at what changed: that would count as seen, and wait for another change once it is on again
            return 0
        work = hook_work(home, settings, lambda: projects_here(home, settings, Progress(None)), why_not_private)
        answer = hook_events.handle(event, home, work, agent)
    except (SystemExit, KeyboardInterrupt):
        return 0  # the help, or a wrong command line, which argparse has printed. Or the user stopped it
    except Exception as e:
        answer = hook_events.Answer(for_user=(f"{e or type(e).__name__}",))
    text = hook_events.to_json(name, answer, agent)
    if text:
        print(text)
    return 0


def _say_waiting(progress: Progress, quiet: bool) -> None:
    if not quiet:
        with progress.hidden():
            print("memloft: waiting for another memloft on this machine to finish", file=sys.stderr)
    progress.step("waiting for another memloft")


def _warn_not_local(projects: Projects) -> None:
    warning = cloud_memory.warning(projects.in_cloud)
    if warning:
        print(f"memloft: warning: {warning}", file=sys.stderr)


def _warn_left_out(left_out: Mapping[File, str]) -> None:
    for file, reason in left_out.items():
        print(f"memloft: warning: {file} isn't synced: {reason}", file=sys.stderr)


def _say_conflicts(conflicts: Sequence[File]) -> int:
    """Name every conflict. Returns the exit code."""
    for file in conflicts:
        print(f"memloft: conflict: {file} waits for consolidation", file=sys.stderr)
    return 3 if conflicts else 0


def check_settings(settings: Settings, url: str) -> None:
    """Refuse a URL the settings would overrule, as an environment variable does."""
    if settings.repo_url not in (None, url):
        raise setup.SetupError(
            f"the settings name another memory repo, {settings.repo_url}: memloft config shows where that is set"
        )


def projects_here(home: Home, settings: Settings, progress: Progress) -> Projects:
    """Every project on this machine. Warns about folders in the settings that aren't there."""
    for folder in this_machine.missing_folders(settings):
        print(f"memloft: warning: checkouts.folders has {folder}, which isn't a folder", file=sys.stderr)
    with progress.show("finding projects"):
        return this_machine.projects_here(home, settings)


def config_json(settings: Settings) -> str:
    """What memloft config --json prints. Its fields are part of the interface."""
    return json.dumps(
        {
            "file": None if settings.file is None else str(settings.file),
            "settings": [{"key": s.key, "value": s.value, "source": s.source} for s in settings.all],
        },
        indent=2,
    )


def config_text(settings: Settings, home: Home) -> str:
    rows = [(s.key, _shown(s), _origin(s)) for s in settings.all]
    keys, values = (max(len(row[column]) for row in rows) for column in (0, 1))
    file = settings.file or f"none ({home.config} doesn't exist)"
    return "\n".join(
        [f"Settings file: {file}", "", *(f"{key:<{keys}}  {value:<{values}}  {origin}" for key, value, origin in rows)]
    )


def _shown(setting: Setting) -> str:
    if isinstance(setting.value, bool):
        return "true" if setting.value else "false"
    if not setting.value:
        return "(none)"
    return setting.value if isinstance(setting.value, str) else ", ".join(setting.value)


def _origin(setting: Setting) -> str:
    return env_name(setting.key) if setting.source is Source.ENVIRONMENT else setting.source

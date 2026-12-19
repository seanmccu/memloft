"""The memloft command. Only this module prints or reads the terminal, and progress.py shows there what it is doing; the
rest of the package returns values."""

import argparse
import io
import json
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from functools import cache
from itertools import pairwise
from pathlib import Path
from shutil import which

from memloft import (
    __version__,
    claude_code,
    claude_hooks,
    cloud_memory,
    consolidate,
    github,
    hook_events,
    hook_state,
    machine_sync,
    report,
    setup,
    transcripts,
)
from memloft.agents import CLAUDE_CODE
from memloft.checkouts import find_checkouts
from memloft.claude_hooks import HooksError
from memloft.consolidate import ConsolidateError
from memloft.git import Finder, GitError, look
from memloft.home import Home
from memloft.machine_sync import File, NotReady, Scope
from memloft.manifest import ManifestError
from memloft.notes import Notes, gather, with_claude_md
from memloft.progress import CHECKING, FETCHING, Progress
from memloft.projects import Checkout, Projects, add_checkouts, find_projects, project_key, set_apart
from memloft.proposals import ANSWER, Ask, AskError, Task
from memloft.remote import why_not_private
from memloft.settings import Setting, Settings, SettingsError, Source, env_name, load
from memloft.sync import Side
from memloft.working_copy import WorkingCopy

# The exit code when the user stops memloft with Ctrl-C, as shells have it
STOPPED = 130

DESCRIPTION = (
    "Back up the memories Claude Code keeps, sync them across your machines through a private git repo of your own, "
    "and consolidate what each machine learned. Claude Code's hooks run it while you work, and memloft sync syncs now."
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
    _add_command(commands, "sync", "pull, merge and push everything now")
    status = _add_command(commands, "status", "show what is synced, waiting or in conflict. Changes nothing")
    _add_command(commands, "diff", "show what a sync would change, line by line. Changes no memories")
    _add_command(
        commands,
        "consolidate",
        "have Claude Code settle conflicts and duplicate notes, and open a pull request in the memory repo",
    )
    config = _add_command(commands, "config", "show the settings and where each came from. Changes nothing")
    hooks = _add_command(commands, "hooks", "turn automatic sync on or off on this machine")
    hook_commands = hooks.add_subparsers(title="commands", dest="hooks_command", metavar="<command>")
    _add_command(hook_commands, "install", "turn automatic sync on: add memloft's hooks to Claude Code's settings")
    _add_command(hook_commands, "remove", "turn automatic sync off: take memloft's hooks out again")
    hooks_status = _add_command(hook_commands, "status", "say whether automatic sync is on. Changes nothing")
    _add_command(hook_commands, "run", "what the installed hooks call; not for use by hand")
    hooks.set_defaults(print_help=hooks.print_help)
    for p_json in (status, config, hooks_status):
        p_json.add_argument("--json", action="store_true", help="print one JSON object, for scripts")
    return p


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
    for warning in (*settings.warnings, *other_claude_folder(home, os.environ)):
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


def other_claude_folder(home: Home, environ: Mapping[str, str]) -> list[str]:
    """A warning if Claude Code is told to keep its files where memloft doesn't look."""
    folder, ours = environ.get("CLAUDE_CONFIG_DIR"), home.user / CLAUDE_CODE.folder
    if not folder or os.path.normcase(os.path.realpath(folder)) == os.path.normcase(os.path.realpath(ours)):
        return []
    return [
        f"CLAUDE_CONFIG_DIR tells Claude Code to keep its files in {folder}, and memloft doesn't support that yet: it "
        f"only looks in {ours}"
    ]


def progress_for(args: argparse.Namespace) -> Progress:
    """What shows that memloft is working: nothing for a script, or with --quiet."""
    silent = args.quiet or getattr(args, "json", False) or sys.stderr is None or not sys.stderr.isatty()
    return Progress(None if silent else sys.stderr)


def run(args: argparse.Namespace, home: Home, settings: Settings, progress: Progress) -> int:
    if args.command == "init":
        return init(home, settings, args.url, args.config, progress, hooks=not args.no_hooks, quiet=args.quiet)
    if args.command == "join":
        return join(home, settings, args.url, args.config, progress, hooks=not args.no_hooks, quiet=args.quiet)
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


def init(
    home: Home, settings: Settings, url: str, config: Path | None, progress: Progress, *, hooks: bool, quiet: bool
) -> int:
    check_settings(settings, url)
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
            step=progress.step,
        )
    if not quiet:
        claude_md = " and your CLAUDE.md" if notes.has_claude_md else ""
        print(f"Set up the memory repo {url} with {notes.count} notes from {notes.projects} projects{claude_md}.")
    return finish_setup(home, settings, projects, config, progress, hooks=hooks, quiet=quiet)


def join(
    home: Home, settings: Settings, url: str, config: Path | None, progress: Progress, *, hooks: bool, quiet: bool
) -> int:
    check_settings(settings, url)
    projects = projects_here(home, settings, progress)
    with progress.show(CHECKING):
        setup.join(home, url, config or home.config, why_not_private=why_not_private, step=progress.step)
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
    hook_state.record(home, done)
    if not quiet and (done.changes or say_nothing_to_do):
        print(report.sync_text(done, copy.url()))
    if done.started_over:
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
        state = machine_sync.state(home, copy, scope_of(settings, projects)) if copy else None
    _warn_not_local(projects)
    if as_json:
        print(report.status_json(projects, settings.machine_name, state))
    elif not quiet:
        print(report.status_text(projects, settings.machine_name, state, settings.agents))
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


def consolidate_memories(home: Home, settings: Settings, progress: Progress, *, quiet: bool) -> int:
    def ask() -> Ask:
        command = claude_code.find()
        return lambda prompt: claude_code.ask(command, prompt, ANSWER)

    def say_starting(tasks: list[Task]) -> None:
        if not quiet:
            names = ", ".join(consolidate.name_of(task.project) for task in tasks)
            with progress.hidden():
                print(f"Asking Claude Code about {names}. This can take several minutes.", flush=True)

    def say_keeping(notes: list[str]) -> None:
        if not quiet:
            with progress.hidden():
                for note in notes:
                    print(f"Claude Code left {note} as it is, so it stays, though it had been deleted in one place.")

    url = machine_sync.open_repo(home, settings.repo_url).url()
    with progress.show(CHECKING):
        done = consolidate.run(
            home,
            url,
            machine=settings.machine_name,
            agents=settings.agents,
            instructions=settings.sync_instructions,
            why_not_private=why_not_private,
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
        print("Claude Code had no changes to propose.")
    elif not settings.agents:
        print("Nothing to consolidate: sync.agents names no agent, so every one is off.")
    else:
        print("Nothing to consolidate: the memory repo has no conflicts, and no notes that look like duplicates.")
    return 0


def claude_code_is_on(settings: Settings) -> bool:
    """Whether memloft syncs Claude Code's files."""
    return CLAUDE_CODE.name in settings.agents


def scope_of(settings: Settings, projects: Projects) -> Scope:
    # CLAUDE.local.md is in the checkout, also of a project whose notes are in the user's Claude account
    checkouts: dict[str, list[str]] = {}
    for key, folders in (*projects.found.items(), *projects.in_cloud.items()):
        checkouts.setdefault(key, []).extend(projects.checkouts[folder] for folder in folders)
    return Scope(
        projects.found,
        instructions=settings.sync_instructions,
        checkouts=checkouts,
        agents=settings.agents,
    )


def install_hooks(home: Home, settings: Settings, config: Path | None, *, quiet: bool) -> None:
    if not claude_code_is_on(settings):
        print(
            f"memloft: warning: added no hooks, since sync.agents doesn't name {CLAUDE_CODE.name}: nothing syncs by "
            "itself",
            file=sys.stderr,
        )
        return
    changed = claude_hooks.install(home.claude_settings, claude_hooks.command(config))
    if not quiet:
        print(f"Automatic sync is {'now on' if changed else 'already on'}: the hooks are in {home.claude_settings}.")
    if which("memloft") is None:
        print(
            "memloft: warning: the hooks run the memloft command, which isn't on the PATH: until it is, nothing syncs "
            "by itself",
            file=sys.stderr,
        )


def remove_hooks(home: Home, *, quiet: bool) -> None:
    # Also of an agent that is off: its hooks do nothing, and this is how to be rid of them
    changed = claude_hooks.remove(home.claude_settings)
    if not quiet:
        print(f"Automatic sync is {'now off' if changed else 'already off'}. memloft sync still works.")


def hooks_status(home: Home, settings: Settings, *, quiet: bool, as_json: bool) -> None:
    events = claude_hooks.installed(home.claude_settings)
    if as_json:
        print(report.hooks_json(CLAUDE_CODE.name, home.claude_settings, events))
    elif not quiet:
        print(report.hooks_text(CLAUDE_CODE.name, home.claude_settings, events, settings.agents))


def _is_hook_run(argv: Sequence[str]) -> bool:
    """Whether this is memloft hooks run, with anything else on the command line too."""
    words = []
    arguments = iter(argv)
    for argument in arguments:
        if argument == "--config":
            next(arguments, None)
        elif not argument.startswith("-"):
            words.append(argument)
    # Not only at the start: the value of an option this version doesn't know can come first
    return ("hooks", "run") in pairwise(words)


def run_hook(argv: Sequence[str]) -> int:
    """memloft hooks run. Whatever goes wrong, it exits with 0: Claude Code takes 2 as an order to block."""
    name = ""
    try:
        if {"-h", "--help", "--version"} & set(argv):
            parser().parse_args(argv)
        # Arguments it doesn't know are left alone: a later version's hooks may have them
        options = argparse.ArgumentParser(add_help=False, allow_abbrev=False, exit_on_error=False)
        options.add_argument("--config", type=Path)
        args, _ = options.parse_known_args(argv)
        if sys.stdin is None or sys.stdin.isatty():
            raise ValueError("memloft hooks run is for Claude Code's hooks, which pass it an event: run memloft sync")
        event = hook_events.read_event(sys.stdin.buffer.read(), os.environ)
        name = event.name
        if name not in CLAUDE_CODE.hooks:
            return 0  # before the settings are read: an older memloft's hook on every message has nothing to say
        home = Home(Path.home())
        settings = load(home, os.environ, args.config)
        if not claude_code_is_on(settings):
            # Not even a look at what changed: that would count as seen, and wait for another change once it is on again
            return 0
        answer = hook_events.handle(event, home, hook_work(home, settings))
    except (SystemExit, KeyboardInterrupt):
        return 0  # the help, or a wrong command line, which argparse has printed. Or the user stopped it
    except Exception as e:
        answer = hook_events.Answer(for_user=(f"{e or type(e).__name__}",))
    text = hook_events.to_json(name, answer)
    if text:
        print(text)
    return 0


def hook_work(home: Home, settings: Settings) -> hook_events.Work:
    """The slow things a hook may need, none of them done until it does."""
    # A hook can need them twice, and finding them asks git about every checkout
    projects = cache(lambda: projects_here(home, settings, Progress(None)))

    def scope() -> Scope:
        return scope_of(settings, projects())

    def sync() -> machine_sync.Report:
        copy = machine_sync.open_repo(home, settings.repo_url)
        return machine_sync.sync(home, copy, scope(), machine=settings.machine_name, why_not_private=why_not_private)

    def has_changes() -> bool:
        copy = machine_sync.open_repo(home, settings.repo_url)
        return any(change.origin is Side.MACHINE for change in machine_sync.state(home, copy, scope()).waiting)

    def project(folder: str) -> str | None:
        checkout = look(folder).checkout
        return project_key(checkout.remote) if checkout and checkout.remote else None

    return hook_events.Work(
        sync,
        has_changes,
        lambda: hook_events.fingerprint(home.claude),
        project,
        lambda: cloud_memory.warning(projects().in_cloud),
    )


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
    """Every project on this machine and its folders, including those a sync would create."""
    for folder in settings.checkout_folders:
        if not folder.is_dir():
            print(f"memloft: warning: checkouts.folders has {folder}, which isn't a folder", file=sys.stderr)
    if not claude_code_is_on(settings):
        return Projects({}, {})  # they are found through Claude Code's folders, and only for its files
    ignore_case = sys.platform in ("win32", "darwin")
    finder = Finder()
    with progress.show("finding projects"):
        projects = find_projects(transcripts.folders(home.claude_projects), finder.look, ignore_case=ignore_case)
        paths = [str(path) for folder in settings.checkout_folders for path in find_checkouts(folder)]
        checkouts = [Checkout(path, remote) for path, remote in finder.remotes({path: path for path in paths}).items()]
        projects = add_checkouts(projects, checkouts, ignore_case=ignore_case)
        folders = [folder for folders in projects.found.values() for folder in folders]
        return set_apart(projects, cloud_memory.in_cloud(home.claude, folders))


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

"""The memloft command. Only this module prints or reads the terminal; the rest of the package returns values."""

import argparse
import io
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from memloft import __version__, claude_code, consolidate, github, setup, transcripts
from memloft.checkouts import find_checkouts
from memloft.git import GitError, look, remote_url
from memloft.home import Home
from memloft.manifest import ManifestError
from memloft.notes import Notes, gather, with_claude_md
from memloft.projects import Checkout, Projects, Reason, add_checkouts, find_projects
from memloft.proposals import ANSWER, Ask, AskError, Task
from memloft.remote import why_not_private
from memloft.settings import Setting, Settings, SettingsError, Source, env_name, load

DESCRIPTION = (
    "Back up the memories Claude Code keeps, sync them across your machines through a private git repo of your own, "
    "and consolidate what each machine learned. So far it only sets up your memory repo, finds "
    "your projects and consolidates what is in the repo: syncing comes in a later release."
)

REASONS = {
    Reason.CHECKOUT_GONE: "its checkout was deleted or moved",
    Reason.CHECKOUT_UNKNOWN: "nothing in it says which checkout it belongs to",
    Reason.NO_REMOTE: "its checkout has no git remote that another machine could match",
    Reason.SUBFOLDER: "it is inside a checkout, and uses that checkout's memory",
    Reason.WORKTREE: "it is a worktree, and uses the main checkout's memory",
}


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="memloft", description=DESCRIPTION)
    _add_common_options(p, default=None)
    commands = p.add_subparsers(title="commands", dest="command", metavar="<command>")

    for name, about in (
        ("init", "set up the first machine and the memory repo"),
        ("join", "add this machine to a memory repo another one set up"),
    ):
        p_setup = _add_command(commands, name, about)
        p_setup.add_argument("url", metavar="<repo-url>", help="an HTTPS or SSH URL of a private git repo of yours")
    _add_command(commands, "status", "show each project Claude Code has a folder for on this machine. Changes nothing")
    _add_command(
        commands,
        "consolidate",
        "have Claude Code settle conflicts and duplicate notes, and open a pull request in the memory repo",
    )
    config = _add_command(commands, "config", "show the settings and where each came from. Changes nothing")
    config.add_argument("--json", action="store_true", help="print one JSON object, for scripts")
    return p


def _add_command(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]", name: str, about: str
) -> argparse.ArgumentParser:
    p = commands.add_parser(name, help=about, description=f"{about[0].upper()}{about[1:]}.")
    # SUPPRESS: without the option here, keep what was given before the command
    _add_common_options(p, default=argparse.SUPPRESS)
    return p


def _add_common_options(p: argparse.ArgumentParser, default: str | None) -> None:
    """The options that work both before and after the command."""
    p.add_argument("--version", action="version", version=f"memloft {__version__}")
    p.add_argument(
        "--config",
        metavar="FILE",
        type=Path,
        default=default,
        help="read this settings file instead of ~/.memloft/config.toml",
    )


def main(argv: list[str] | None = None) -> int:
    # A path can hold characters a redirected Windows output can't encode: print those escaped instead of failing
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="backslashreplace")
    p = parser()
    args = p.parse_args(argv)
    if args.command is None:
        p.print_help(sys.stdout)
        return 0
    home = Home(Path.home())
    try:
        # init and join write the settings file, so it doesn't have to be there yet
        settings = load(home, os.environ, args.config, config_can_be_new=args.command in ("init", "join"))
    except SettingsError as e:
        for problem in e.problems:
            print(f"memloft: error: {problem}", file=sys.stderr)
        return 1
    for warning in settings.warnings:
        print(f"memloft: warning: {warning}", file=sys.stderr)
    try:
        if args.command == "init":
            return init(home, settings, args.url, args.config or home.config)
        if args.command == "join":
            return join(home, settings, args.url, args.config or home.config)
        if args.command == "consolidate":
            return consolidate_memories(home, settings)
        if args.command == "status":
            print(status_text(projects_here(home, settings)))
            return 0
    except SettingsError as e:
        for problem in e.problems:
            print(f"memloft: error: {problem}", file=sys.stderr)
        return 1
    except (AskError, consolidate.ConsolidateError, GitError, ManifestError, OSError, setup.SetupError) as e:
        print(f"memloft: error: {e}", file=sys.stderr)
        return 1
    print(config_json(settings) if args.json else config_text(settings, home))
    return 0


def init(home: Home, settings: Settings, url: str, config: Path) -> int:
    check_settings(settings, url)

    def collect() -> Notes:
        notes = gather(home.claude_projects, projects_here(home, settings).found)
        return with_claude_md(notes, home.claude) if settings.sync_claude_md else notes

    notes = setup.init(
        home,
        url,
        config,
        machine=settings.machine_name,
        why_not_private=why_not_private,
        gather=collect,
    )
    print(init_text(notes, url))
    for note in notes.conflicts:
        print(f"memloft: conflict: {note} differs between two checkouts of the project", file=sys.stderr)
    for note, reason in notes.left_out.items():
        print(f"memloft: warning: {note} stays on this machine: {reason}", file=sys.stderr)
    return 3 if notes.conflicts else 0


def join(home: Home, settings: Settings, url: str, config: Path) -> int:
    check_settings(settings, url)
    setup.join(home, url, config, why_not_private=why_not_private)
    print(f"This machine now uses the memory repo {url}. Nothing else changed yet: this version can't sync notes.")
    return 0


def consolidate_memories(home: Home, settings: Settings) -> int:
    def ask() -> Ask:
        command = claude_code.find()
        return lambda prompt: claude_code.ask(command, prompt, ANSWER)

    def say_starting(tasks: list[Task]) -> None:
        names = ", ".join(consolidate.name_of(task.project) for task in tasks)
        print(f"Asking Claude Code about {names}. This can take several minutes.", flush=True)

    done = consolidate.run(
        home,
        settings.repo_url,
        machine=settings.machine_name,
        claude_md=settings.sync_claude_md,
        why_not_private=why_not_private,
        ask=ask,
        pull_requests=github,
        starting=say_starting,
        now=datetime.now(UTC),
    )
    for failure in consolidate.failures(done.proposals.failed):
        print(f"memloft: warning: {failure}", file=sys.stderr)
    if done.link:
        print(f"Opened {done.link}\nReview it and merge it: until then, nothing changes on any machine.")
    elif done.tasks:
        print("Claude Code had no changes to propose.")
    else:
        print("Nothing to consolidate: the memory repo has no conflicts, and no notes that look like duplicates.")
    return 0


def check_settings(settings: Settings, url: str) -> None:
    """Refuse a URL the settings would overrule, as an environment variable does."""
    if settings.repo_url not in (None, url):
        raise setup.SetupError(
            f"the settings name another memory repo, {settings.repo_url}: memloft config shows where that is set"
        )


def init_text(notes: Notes, url: str) -> str:
    claude_md = " and your CLAUDE.md" if notes.has_claude_md else ""
    lines = [f"Set up the memory repo {url} with {notes.count} notes from {notes.projects} projects{claude_md}."]
    if notes.conflicts:
        lines.append(f"{len(notes.conflicts)} more are conflicts. They stay on this machine only, as they are.")
    return "\n".join(lines)


def projects_here(home: Home, settings: Settings) -> Projects:
    """Every project on this machine and its folders, including those a sync would create."""
    for folder in settings.checkout_folders:
        if not folder.is_dir():
            print(f"memloft: warning: checkouts.folders has {folder}, which isn't a folder", file=sys.stderr)
    ignore_case = sys.platform in ("win32", "darwin")
    projects = find_projects(transcripts.folders(home.claude_projects), look, ignore_case=ignore_case)
    paths = (path for folder in settings.checkout_folders for path in find_checkouts(folder))
    checkouts = [Checkout(str(path), remote_url(path)) for path in paths]
    return add_checkouts(projects, checkouts, ignore_case=ignore_case)


def status_text(projects: Projects) -> str:
    found = [(key, folder) for key, folders in projects.found.items() for folder in folders]
    skipped = [(folder, REASONS[reason]) for folder, reason in projects.skipped.items()]
    return "\n\n".join(
        [_table("Projects on this machine", found)] + ([_table("Not synced", skipped)] if skipped else [])
    )


def _table(title: str, rows: list[tuple[str, str]]) -> str:
    if not rows:
        return f"{title}: none"
    width = max(len(first) for first, _ in rows)
    return "\n".join([f"{title}:", *(f"  {first:<{width}}  {second}" for first, second in rows)])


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

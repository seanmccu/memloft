"""The memloft command. Only this module prints or reads the terminal; the rest of the package returns values."""

import argparse
import io
import json
import os
import sys
from pathlib import Path

from memloft import __version__, transcripts
from memloft.checkouts import find_checkouts
from memloft.git import GitError, look, remote_url
from memloft.home import Home
from memloft.projects import Checkout, Projects, Reason, add_checkouts, find_projects
from memloft.settings import Setting, Settings, SettingsError, Source, env_name, load

DESCRIPTION = (
    "Back up the memories Claude Code keeps, sync them across your machines through a private git repo of your own, "
    "and consolidate what each machine learned. So far it only reads its settings and finds your projects: the other "
    "commands come in later releases."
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

    _add_command(commands, "status", "show each project Claude Code has a folder for on this machine")
    config = _add_command(commands, "config", "show the settings and where each came from")
    config.add_argument("--json", action="store_true", help="print one JSON object, for scripts")
    return p


def _add_command(
    commands: "argparse._SubParsersAction[argparse.ArgumentParser]", name: str, about: str
) -> argparse.ArgumentParser:
    p = commands.add_parser(name, help=about, description=f"{about[0].upper()}{about[1:]}. Changes nothing.")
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
        settings = load(home, os.environ, args.config)
    except SettingsError as e:
        for problem in e.problems:
            print(f"memloft: error: {problem}", file=sys.stderr)
        return 1
    for warning in settings.warnings:
        print(f"memloft: warning: {warning}", file=sys.stderr)
    if args.command == "status":
        return status(home, settings)
    print(config_json(settings) if args.json else config_text(settings, home))
    return 0


def status(home: Home, settings: Settings) -> int:
    for folder in settings.checkout_folders:
        if not folder.is_dir():
            print(f"memloft: warning: checkouts.folders has {folder}, which isn't a folder", file=sys.stderr)
    try:
        projects = this_machines_projects(home, settings)
    except (GitError, OSError) as e:
        print(f"memloft: error: {e}", file=sys.stderr)
        return 1
    print(status_text(projects))
    return 0


def this_machines_projects(home: Home, settings: Settings) -> Projects:
    """Every project on this machine and its folders, including those a sync would create."""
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
    if not setting.value:
        return "(none)"
    return setting.value if isinstance(setting.value, str) else ", ".join(setting.value)


def _origin(setting: Setting) -> str:
    return env_name(setting.key) if setting.source is Source.ENVIRONMENT else setting.source

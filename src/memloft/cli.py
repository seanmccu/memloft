"""The memloft command. Only this module prints or reads the terminal; the rest of the package returns values."""

import argparse
import io
import json
import os
import sys
from pathlib import Path

from memloft import __version__
from memloft.home import Home
from memloft.settings import Setting, Settings, SettingsError, Source, env_name, load

DESCRIPTION = (
    "Back up the memories Claude Code keeps, sync them across your machines through a private git repo of your own, "
    "and consolidate what each machine learned. So far it only reads its settings: the other commands come in later "
    "releases."
)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="memloft", description=DESCRIPTION)
    _add_common_options(p, default=None)
    commands = p.add_subparsers(title="commands", dest="command", metavar="<command>")

    about = "show the settings and where each came from"
    config = commands.add_parser("config", help=about, description=f"{about[0].upper()}{about[1:]}. Changes nothing.")
    # SUPPRESS: without the option here, keep what was given before the command
    _add_common_options(config, default=argparse.SUPPRESS)
    config.add_argument("--json", action="store_true", help="print one JSON object, for scripts")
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
    print(config_json(settings) if args.json else config_text(settings, home))
    return 0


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

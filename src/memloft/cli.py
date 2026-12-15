"""The memloft command. Only this module prints or reads the terminal; the rest of the package returns values."""

import argparse
import sys

from memloft import __version__

DESCRIPTION = (
    "Back up the memories Claude Code keeps, sync them across your machines through a private git repo of your own, "
    "and consolidate what each machine learned. Nothing to run yet: the commands come in later releases."
)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="memloft", description=DESCRIPTION)
    p.add_argument("--version", action="version", version=f"memloft {__version__}")
    return p


def main(argv: list[str] | None = None) -> int:
    p = parser()
    p.parse_args(argv)
    # No commands yet: say what memloft is and how to use it
    p.print_help(sys.stdout)
    return 0

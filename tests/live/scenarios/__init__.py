"""The scenarios of the live test, one in each module here. A new one only needs a module: they are found by name.

Each starts from a world where memloft init and join are done, unless it sets that up itself, and runs alone, so that
--only can pick it. Its module's docstring says what it checks, and run --list shows it. With run --github, the memory
repo is on GitHub, and a scenario that takes it away or starts it over does so through the world, which does it in
either place."""

import importlib
import pkgutil
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from machines import Agent, Results, World

# The agents a scenario runs in
EACH = ("copilot-cli", "claude-code")  # each one alone
TOGETHER = ("both",)  # both at once, on one world


@dataclass(frozen=True)
class Scenario:
    # It gets the agents it asked for: one of them, or with TOGETHER, both, Copilot CLI first
    run: Callable[[World, Sequence[Agent], Results], None]
    agents: tuple[str, ...] = EACH
    # The oldest memloft it runs on: a release, such as "0.1.0", or "after 0.1.0" for something no release has yet. The
    # agent can need a later one
    needs: str = "0.1.0"
    set_up: bool = True  # whether it starts after memloft init and join, or does those itself
    github: bool = False  # whether it runs only with the memory repo on GitHub: run --github


class Skip(Exception):
    """What a scenario raises when it finds, once it has started, that it can't run: its message says why. For what its
    needs can't say, such as what the last release on PyPI supports."""


@dataclass(frozen=True)
class Found:
    name: str
    about: str  # what it checks
    scenario: Scenario


def every() -> list[Found]:
    """Every scenario, by name, setup first."""
    found = []
    for module in pkgutil.iter_modules(__path__):
        loaded = importlib.import_module(f"{__name__}.{module.name}")
        about = " ".join((loaded.__doc__ or "").split("\n\n")[0].split())
        found.append(Found(module.name.replace("_", "-"), about, loaded.SCENARIO))
    return sorted(found, key=lambda each: (each.name != "setup", each.name))

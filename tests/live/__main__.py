"""Tests memloft in real coding agents, Copilot CLI and Claude Code, on this machine: this checkout's, or a release, a
branch or a wheel. pytest doesn't run it: it needs the agents and a model that answers.

Each scenario gets two throwaway home folders that play two machines, each with a clone of a test project, and a folder
on the disk as their memory repo, or with --github a private repo on GitHub that the run makes. The user's own files
aren't used. The agents run offline, and each request to the model goes through a logger here.

  uv run --locked python tests/live run                         every scenario, in both agents
  uv run --locked python tests/live run --agent claude-code     in one of them
  uv run --locked python tests/live run --only pull             one scenario
  uv run --locked python tests/live run --memloft 0.1.0         with that release, and so for a branch or a wheel
  uv run --locked python tests/live run --github                against a new private repo on GitHub, which you delete
  uv run --locked python tests/live list                        what each scenario checks
  uv run --locked python tests/live shell                       a shell to do the steps by hand

The steps and how to do this on another computer: .agents/skills/live-test/SKILL.md"""

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

import claude_code
import copilot_cli
import github_repo
import stand_in
from github_repo import GitHub
from machines import (
    THIS_CHECKOUT,
    Agent,
    Memloft,
    ModelLog,
    Results,
    World,
    afterwards,
    install,
    isolated,
    launcher,
    needed,
    where,
)
from scenarios import TOGETHER, Found, Skip, every

AGENTS = ("copilot-cli", "claude-code")
TITLES = {"copilot-cli": "Copilot CLI", "claude-code": "Claude Code"}
# The oldest memloft that syncs each agent
NEEDS = {"copilot-cli": copilot_cli.Copilot.needs, "claude-code": claude_code.Claude.needs}
# The name memloft runs each agent by, from the PATH, as on a user's machine
NAMES = {"copilot-cli": "copilot", "claude-code": "claude"}


def shell(world: World) -> int:
    if sys.platform == "win32":
        prompt = "function prompt { 'TEST> ' }"
        command = [shutil.which("pwsh") or "powershell.exe", "-NoLogo", "-NoProfile", "-NoExit", "-Command", prompt]
    else:
        command = ["bash", "--noprofile", "--norc", "-i"]
    print(
        f"memloft is the first machine, and pc2 is memloft on the other. The memory repo is {world.url}\nexit leaves.",
        flush=True,
    )
    more = {"PS1": "TEST> ", "BASH_SILENCE_DEPRECATION_WARNING": "1", "HISTFILE": os.devnull}
    subprocess.run(command, env=world.env | more, cwd=world.clones[world.pc1])
    return 0


def own_files() -> dict[str, bytes]:
    """The user's own files that the test would change first if it used the wrong home folder, and the versions of
    Copilot CLI in the user's cache, which decide which one the user's copilot runs."""
    names = {*copilot_cli.OWN_FILES, *claude_code.OWN_FILES}
    found = {name: (Path.home() / name).read_bytes() for name in names if (Path.home() / name).is_file()}
    caches = [Path(os.environ.get("LOCALAPPDATA", Path.home())) / "copilot/pkg", Path.home() / ".cache/copilot/pkg"]
    versions = sorted(str(version) for cache in caches for version in cache.glob("*/*"))
    return found | {"Copilot CLI's cache": "\n".join(versions).encode()}


def runs(found: Found, agents: list[str]) -> list[tuple[str, ...]]:
    """The agents a scenario runs in, one run each: alone, or both at once if it needs both and both were chosen."""
    if found.scenario.agents == TOGETHER:
        return [tuple(AGENTS)] if set(agents) == set(AGENTS) else []
    return [(agent,) for agent in agents if agent in found.scenario.agents]


def lacks(memloft: Memloft, found: Found, agents: tuple[str, ...], github: bool) -> str | None:
    """Why a run of a scenario can't run on this memloft, with a repo on GitHub or not, or None if it can."""
    if found.scenario.github and not github:
        return "runs only with --github"
    if why := memloft.lacks(found.scenario.needs):
        return why
    return next((f"{TITLES[agent]} {why}" for agent in agents if (why := memloft.lacks(NEEDS[agent]))), None)


def needs(found: Found) -> str:
    """What memloft a scenario needs, and in which agent it needs a later one."""
    said = [found.scenario.needs]
    agents = AGENTS if found.scenario.agents == TOGETHER else found.scenario.agents
    for agent in agents:
        if needed(NEEDS[agent]) > needed(found.scenario.needs):
            said.append(f"{NEEDS[agent]} in {TITLES[agent]}")
    return ", ".join(said)


class Run:
    """Everything a run of the scenarios shares: the agents' commands, the model and its logger."""

    def __init__(self, commands: dict[str, str], log: ModelLog, model: str, memloft: Memloft, keep: bool) -> None:
        self.commands, self.log, self.model, self.memloft, self.keep = commands, log, model, memloft, keep
        self.github: GitHub | None = None  # the repo on GitHub that each world uses, with --github
        self.agent_env = claude_code.agent_env(log, model) | copilot_cli.agent_env(log.url, model)

    def world(self) -> World:
        world = World(self.agent_env, self.log, self.memloft, self.github)
        # The agents to test, under the names memloft runs them by, ahead of any others on the PATH: also in the shell
        path = [str(world.bin)]
        for agent, command in self.commands.items():
            name, program = NAMES[agent], Path(command).resolve()
            if sys.platform == "win32" and program.stem.lower() == name:
                path.append(str(program.parent))
            elif sys.platform == "win32":
                # A link needs a right that Windows gives only to some users
                launcher(world.bin, name, [str(program)])
            else:
                # Such as claude.exe, the name of Claude Code's program from npm on every system
                (world.bin / name).symlink_to(program)
        world.env["PATH"] = os.pathsep.join([*path, os.environ["PATH"]])
        return world

    def drivers(self, world: World, agents: tuple[str, ...]) -> list[Agent]:
        made: dict[str, Agent] = {}
        if "copilot-cli" in self.commands:
            made["copilot-cli"] = copilot_cli.Copilot(world, self.commands["copilot-cli"])
        if "claude-code" in self.commands:
            made["claude-code"] = claude_code.Claude(world, self.commands["claude-code"])
        return [made[agent] for agent in agents]

    def scenario(self, found: Found, agents: tuple[str, ...]) -> bool:
        """Run a scenario in a world of its own. Returns whether it passed. Raises Skip if it skipped itself."""
        print(f"\n== {found.name}, in {' and '.join(TITLES[agent] for agent in agents)}", flush=True)
        world = self.world()
        results = Results()
        first_request = len(self.log.asked)
        try:
            if found.scenario.set_up:
                world.set_up()
            found.scenario.run(world, self.drivers(world, agents), results)
            afterwards(world, results, self.model, first_request)
        except Skip:
            world.delete()
            raise
        except SystemExit as stopped:
            print(f"FAIL the scenario stopped: {stopped}", flush=True)
            results.failed += 1
        if results.failed or self.keep:
            print(f"     its folder: {world.folder}", flush=True)
        else:
            world.delete()
        return not results.failed


def main() -> int:
    parser = argparse.ArgumentParser(description="Tests this checkout's memloft in real coding agents.")
    parser.add_argument(
        "what",
        choices=("run", "list", "shell"),
        help="run the scenarios, list what each one checks, or open a shell to do the steps by hand",
    )
    parser.add_argument(
        "--agent", choices=(*AGENTS, "all"), default="all", help="the agent to run the scenarios in (default: all)"
    )
    parser.add_argument("--only", action="append", metavar="SCENARIO", help="run only this scenario. Can be repeated")
    parser.add_argument(
        "--model-url",
        default="http://localhost:8000/v1",
        help="the model, at an OpenAI-style API, and for Claude Code at Claude's API too. stand-in: a server in the "
        "test that gives every request a fixed answer",
    )
    parser.add_argument("--model", help="its name. Without it, the first one that the API lists")
    parser.add_argument("--copilot", default="copilot", help="the copilot command, if it isn't on the PATH")
    parser.add_argument("--claude", default="claude", help="the claude command, if it isn't on the PATH")
    parser.add_argument(
        "--memloft",
        metavar="WHAT",
        help="the memloft both machines run, instead of this checkout's: a release from PyPI, such as 0.1.0, a branch, "
        "tag or commit of this repo, or a wheel. A scenario that needs a later one is skipped",
    )
    parser.add_argument("--keep", action="store_true", help="keep each scenario's folder, also if it passed")
    parser.add_argument(
        "--github",
        action="store_true",
        help="use a new private repo on GitHub as the memory repo, with memloft's check that it is private, instead of "
        "a folder. The run makes it with gh's sign-in and names it, and you delete it",
    )
    args = parser.parse_args()
    if isinstance(sys.stdout, io.TextIOWrapper):  # an agent's screen, in a console that can't show all of it
        sys.stdout.reconfigure(errors="backslashreplace")
    scenarios = every()
    if args.what == "list":
        for found in scenarios:
            which = "both at once" if found.scenario.agents == TOGETHER else ", ".join(found.scenario.agents)
            only = "; only with --github" if found.scenario.github else ""
            print(f"{found.name} ({which}; memloft {needs(found)}{only})\n  {found.about}")
        return 0
    if args.only:
        unknown = set(args.only) - {found.name for found in scenarios}
        if unknown:
            raise SystemExit(f"there is no scenario {', '.join(sorted(unknown))}: list shows them")
        scenarios = [found for found in scenarios if found.name in args.only]

    agents = list(AGENTS) if args.agent == "all" else [args.agent]
    # The memloft to test, installed in a folder of its own for this run
    installed = Path(tempfile.mkdtemp(prefix="memloft-live-memloft-", dir=where())) if args.memloft else None
    try:
        memloft = install(args.memloft, installed) if installed else THIS_CHECKOUT
        return test(args, scenarios, agents, memloft)
    finally:
        if installed:
            shutil.rmtree(installed, ignore_errors=True)


def test(args: argparse.Namespace, scenarios: list[Found], agents: list[str], memloft: Memloft) -> int:
    planned = [
        (found, chosen, lacks(memloft, found, chosen, args.github))
        for found in scenarios
        for chosen in runs(found, agents)
    ]
    # Only the agents that something runs in: with 0.1.0, Copilot CLI need not be there
    used = (
        agents
        if args.what == "shell"
        else [agent for agent in agents if any(agent in chosen and not why for _, chosen, why in planned)]
    )
    commands = {}
    for agent in used:
        name, option = (args.claude, "--claude") if agent == "claude-code" else (args.copilot, "--copilot")
        command = shutil.which(name)
        if command is None:
            raise SystemExit(f"there is no {name}: install {TITLES[agent]}, or say where it is with {option}")
        commands[agent] = command
    standing_in = stand_in.StandIn() if args.model_url == "stand-in" else None
    log = ModelLog(standing_in.url if standing_in else args.model_url.rstrip("/"))
    try:
        with urllib.request.urlopen(f"{log.url}/models", timeout=30) as answer:
            model = args.model or json.load(answer)["data"][0]["id"]
    except (OSError, ValueError, LookupError) as e:
        raise SystemExit(f"no model answers at {args.model_url}: {e}") from e

    run = Run(commands, log, model, memloft, args.keep)
    with tempfile.TemporaryDirectory(prefix="memloft-live-version-", ignore_cleanup_errors=True) as home:
        # In a home folder of its own, as the agent would otherwise change the user's: see machines.isolated
        env = os.environ | isolated(Path(home))
        for agent, command in commands.items():
            done = subprocess.run([command, "--version"], capture_output=True, encoding="utf-8", env=env)
            print(f"{TITLES[agent]}: {(done.stdout.strip().splitlines() or ['?'])[0]}")
    print(f"The model: {model} at {args.model_url}")
    print(f"memloft: {memloft.about}", flush=True)
    before = own_files()
    if args.github and (args.what == "shell" or any(not why for _, _, why in planned)):
        run.github = github_repo.make()
    try:
        return scenarios_in(run, planned, args, before, standing_in)
    finally:
        if run.github:
            github_repo.say_how_to_delete(run.github)


def scenarios_in(
    run: Run,
    planned: list[tuple[Found, tuple[str, ...], str | None]],
    args: argparse.Namespace,
    before: dict[str, bytes],
    standing_in: stand_in.StandIn | None,
) -> int:
    """Run what is planned, or the shell, and say how it went."""
    if args.what == "shell":
        world = run.world()
        print(f"The folder: {world.folder}")
        shell(world)
        print(f"Delete {world.folder} once you are done with it.")
        return 0

    failed, skipped = [], []
    for found, chosen, why in planned:
        name = f"{found.name} in {' and '.join(TITLES[agent] for agent in chosen)}"
        if not why:
            try:
                if not run.scenario(found, chosen):
                    failed.append(name)
                continue
            except Skip as itself:
                why = str(itself)
        print(f"\nSKIP {name}: {why}", flush=True)
        skipped.append(f"{name}: {why}")
    if own_files() != before:
        print(
            "FAIL your own files changed during the test: look at ~/.copilot, ~/.claude, ~/.memloft and Copilot CLI's "
            "cache"
        )
        failed.append("your own files")
    if standing_in and standing_in.unknown:
        print(
            f"FAIL the stand-in model was asked what it has no answer to: {', '.join(sorted(set(standing_in.unknown)))}"
        )
        failed.append("the stand-in")
    if skipped:
        print("\nSkipped:" + "".join(f"\n  {each}" for each in skipped))
    print(f"\nFailed: {'; '.join(failed)}" if failed else "\nmemloft passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

"""memloft init refuses a public memory repo on GitHub, and sets up nothing on the machine. It runs only with --github.

The public repo is octocat/Hello-World, GitHub's own example, which the user can't push to, so even a bug in memloft
couldn't put anything there. That memloft consolidate opens a real pull request in a private repo, the consolidate
scenario checks with --github."""

from collections.abc import Sequence
from pathlib import Path

from machines import BOTH_AGENTS, Agent, Results, World

from scenarios import Scenario

PUBLIC = "https://github.com/octocat/Hello-World.git"


def files(world: World, home: Path) -> dict[Path, bytes]:
    """Every file in a machine's home folder but its clone of the project and memloft's logs, and what it holds. Every
    command leaves a log, also one that is refused."""
    apart = (world.clones[home], home / ".memloft/logs")
    return {
        path: path.read_bytes()
        for path in home.rglob("*")
        if path.is_file() and not any(path.is_relative_to(folder) for folder in apart)
    }


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    home = world.pc1
    both = ["--agents", agent.name, "--across-agents", "skills"] if world.memlofts[home].meets(BOTH_AGENTS) else []
    before = files(world, home)
    code, said = world.try_memloft(home, "init", PUBLIC, *both)
    results.check("memloft init refuses a public memory repo, and says it is public", code != 0 and "is public" in said)
    after = files(world, home)
    changed = sorted(
        str(path.relative_to(home)) for path in before.keys() | after.keys() if before.get(path) != after.get(path)
    )
    results.check(
        f"and sets up nothing on the machine: no settings, no copy of the repo, no hooks for {agent.title}", not changed
    )
    if changed:
        print(f"     changed: {', '.join(changed)}")
    if results.failed:
        print(f"     memloft init said, with exit code {code}:\n{said}")


SCENARIO = Scenario(run, set_up=False, github=True)

"""memloft consolidate settles a conflict with the agent and pushes a branch with what it proposes, and says it couldn't
open a pull request, since the memory repo isn't on GitHub. How well the model settles it is reported, not failed.

The setting consolidate.agent names the agent under test, so that memloft asks it and not the other one, which is
installed too. memloft runs the agent's command, which asks the model through the test's logger."""

import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from machines import Agent, Results, World, put

from scenarios import Scenario

# memloft consolidate's question starts with this
QUESTION = "You are consolidating the memories"
BRANCHES = "refs/heads/memloft/consolidate-*"


def consolidate(world: World, home: Path, agent: Agent) -> tuple[int, str]:
    """Run memloft consolidate as one of the machines, asking this agent. Returns its exit code and what it said:
    World.memloft stops at an exit code of 1, which this gives when it can't open the pull request."""
    command = [sys.executable, str(world.shim), "--as", str(home), "consolidate"]
    env = world.env | {"MEMLOFT_CONSOLIDATE_AGENT": agent.name}
    done = subprocess.run(command, env=env, cwd=world.clones[home], capture_output=True, encoding="utf-8")
    return done.returncode, done.stdout + done.stderr


def git(world: World, *arguments: str) -> str:
    """What git says about the memory repo."""
    return subprocess.run(["git", "-C", str(world.repo), *arguments], capture_output=True, encoding="utf-8").stdout


def versions(file: Path) -> dict[str, str]:
    """A file and the second versions of conflicts next to it, by name."""
    return {path.name: path.read_text(encoding="utf-8") for path in file.parent.glob(f"{file.stem}*.md")}


def through_claude_api(body: bytes) -> bool:
    """Whether a request to the model is at Claude's Messages API, as Claude Code asks, which has the system prompt
    apart from the messages. Copilot CLI asks at an OpenAI-style API, which has it as a message."""
    return "system" in json.loads(body)


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    mine, theirs = world.pc1 / agent.instructions, world.pc2 / agent.instructions
    put(theirs, "Use metric units.")
    agent.session(world.pc2, "What is 5 plus 6?")
    put(mine, "Use imperial units.")
    agent.session(world.pc1, "What is 4 plus 4?")
    folder = agent.in_repo.rpartition("/")[0]
    conflicts = [path for path in world.repo_files() if path.startswith(folder) and ".conflict-" in path]
    results.check("the conflict reached the memory repo", bool(conflicts))

    before = versions(mine)
    first_request = len(world.log.bodies)
    code, said = consolidate(world, world.pc1, agent)
    asked = [body for body in world.log.bodies[first_request:] if QUESTION.encode() in body]
    results.check(f"memloft consolidate says it asks {agent.title}", f"Asking {agent.title} about" in said)
    results.check(
        f"{agent.title} asked the model memloft's question",
        bool(asked) and all(through_claude_api(body) == (agent.name == "claude-code") for body in asked),
    )

    branches = git(world, "for-each-ref", "--format=%(refname:short)", BRANCHES).split()
    results.check("it pushed one branch to the memory repo", len(branches) == 1)
    branch = branches[0] if branches else "none"
    files = git(world, "ls-tree", "-r", "--name-only", branch).splitlines()
    settled = git(world, "show", f"{branch}:{agent.in_repo}") if branches else ""
    results.check(
        "the branch has the settled file, and not the conflict",
        bool(settled.strip()) and not (set(conflicts) & set(files)),
    )
    results.check(
        "it says it pushed the branch, and couldn't open a pull request, since the repo isn't on GitHub",
        code == 1
        and f"pushed the changes to the branch {branch}" in said
        and "couldn't open a pull request" in said
        and "isn't on GitHub" in said,
    )
    on_main = git(world, "ls-tree", "-r", "--name-only", "main").splitlines()
    results.check("the memory repo's main branch still has the conflict", set(conflicts) <= set(on_main))
    results.check("nothing changed on the machine", versions(mine) == before)
    if results.failed:
        print(f"     memloft consolidate said, with exit code {code}:\n{said}")
    results.model(
        f"{agent.title} kept both versions' meaning in the settled file",
        all(word in settled.lower() for word in ("metric", "imperial")),
    )


SCENARIO = Scenario(run)

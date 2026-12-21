"""A note one machine writes reaches the other machine's memory folder for the project, the hook tells the model it is
new, MEMORY.md is rebuilt there and isn't in the memory repo, and CLAUDE.local.md reaches the other clone.

The two machines' clones are at different paths, so Claude Code gives them memory folders of different names. The test
works the names out as Claude Code does, not with memloft's code, and memloft has to match the folders by the clones'
remote. Both machines have run a session in their clone before, as a user who works in a project on both would have.

The world's git config sends the project's HTTPS URL to a folder, and git remote --verbose, which memloft reads, shows
that folder, which means nothing on another machine. So the clones get the project's URL in SSH forms instead, one on
each machine, which memloft takes for one project."""

import os
import re
import subprocess
from collections.abc import Sequence
from pathlib import Path

from machines import Agent, Results, World, put, read

from scenarios import Scenario

NOTE = "project-word.md"
TEXT = (
    "---\nname: Project code word\ndescription: The code word of this project is QUOKKA\ntype: project\n---\n\n"
    "The code word of this project is QUOKKA. Give it when the user asks for it."
)
LOCAL = "CLAUDE.local.md"
# The project's remote on each machine: git rewrites neither
REMOTES = ("git@example.com:you/project.git", "ssh://git@example.com/you/project.git")
# Where the memory repo keeps the project, after its remote, in the layout docs/design.md shows
PROJECT = "claude-code/repos/example.com/you/project"


def memory(world: World, home: Path) -> Path:
    """The memory folder Claude Code reads for the machine's clone: in ~/.claude/projects, named after the clone's path,
    with every character that isn't an ASCII letter or digit made a -. The path is the one the system gives a program
    that starts there, after links such as macOS's /var."""
    name = re.sub(r"[^A-Za-z0-9]", "-", os.path.realpath(world.clones[home]))
    return home / ".claude/projects" / name / "memory"


def named_new(told: str, name: str) -> bool:
    """Whether what the hook told the model names a file as new."""
    found = re.search(r"new: ([^;]*)", told)
    return found is not None and name in found[1]


def git(world: World, home: Path, *arguments: str) -> str:
    """Run git in the machine's clone."""
    command = ["git", "-C", str(world.clones[home]), *arguments]
    return subprocess.run(command, env=world.env_of(home), capture_output=True, encoding="utf-8", check=True).stdout


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    pc1, pc2 = world.pc1, world.pc2
    mine, theirs = memory(world, pc1), memory(world, pc2)
    for home, remote in zip((pc1, pc2), REMOTES, strict=True):
        git(world, home, "remote", "set-url", "origin", remote)

    agent.session(pc2, "What is 2 plus 5?")
    if not theirs.parent.is_dir():
        found = ", ".join(path.name for path in (pc2 / ".claude/projects").glob("*")) or "none"
        raise SystemExit(
            f"Claude Code didn't make the folder the test expects, {theirs.parent.name}. There are: {found}"
        )

    def write() -> None:
        """As Claude Code would write a note, and the user CLAUDE.local.md."""
        put(mine / NOTE, TEXT)
        put(mine / "MEMORY.md", f"- [Project code word]({NOTE}) — the project's code word")
        put(world.clones[pc1] / LOCAL, "Run the tests with pytest -n auto.")

    agent.session(pc1, "What is 9 plus 4?", write, "What is 6 plus 2?")
    results.check(
        "a note written during a session is pushed after the turn",
        "QUOKKA" in world.in_repo(f"{PROJECT}/memory/{NOTE}"),
    )
    results.check(f"{LOCAL} goes with it", "pytest -n auto" in world.in_repo(f"{PROJECT}/{LOCAL}"))
    results.check(
        "MEMORY.md isn't in the memory repo", not any(Path(path).name == "MEMORY.md" for path in world.repo_files())
    )

    session = agent.session(pc2, "What is the code word of this project?")
    results.check(
        "the other machine's next session puts the note in its own folder for the project",
        read(theirs / NOTE) == TEXT + "\n",
    )
    index = read(theirs / "MEMORY.md").splitlines()
    results.check(
        "MEMORY.md there is rebuilt to list it",
        any(line.startswith(f"- [Project code word]({NOTE})") for line in index),
    )
    results.check("the hook names the note to the model as new", named_new(session.told, NOTE))
    clone = world.clones[pc2]
    results.check(f"{LOCAL} reaches the other clone", read(clone / LOCAL) == read(world.clones[pc1] / LOCAL))
    results.check(
        f"{LOCAL} is hidden from git there",
        (clone / LOCAL).exists() and LOCAL not in git(world, pc2, "status", "--porcelain", "--untracked-files=all"),
    )
    results.check(
        f"the hook names {LOCAL} to the model", named_new(session.told, f"{LOCAL} (in the project's checkout)")
    )
    results.model(f"{agent.title} gives the code word from the note", "QUOKKA" in " ".join(session.said).upper())


SCENARIO = Scenario(run, agents=("claude-code",), needs="0.1.0")

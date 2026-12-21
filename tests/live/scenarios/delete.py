"""A file deleted on one machine is deleted on the other, and a memory repo that was started over deletes nothing on the
machines.

A skill is deleted between two messages of a session. Then the memory repo is started over as docs/troubleshooting.md
says: an empty repo in its place, and memloft init again on the first machine. Just before that, the first machine
deleted a second skill without a sync, so the new repo lacks a file the other machine had synced. Comparing with its
last sync, the other machine would take it for deleted. It keeps it instead, and says the repo was started over."""

import shutil
import subprocess
from collections.abc import Sequence
from pathlib import Path

from machines import HARBOR, URL, Agent, Results, World, skill

from scenarios import Scenario

GONE, BACK = "pebble-word", "lantern-word"  # the skill deleted in a session, and the one deleted before the restart
STARTED_OVER = "the memory repo was started over"


def has(home: Path, folder: str, name: str) -> bool:
    return (home / folder / name / "SKILL.md").is_file()


def files(home: Path) -> set[Path]:
    """The Markdown files in a machine's agent folders, which is what memloft syncs there."""
    return {path for folder in (".claude", ".copilot", ".agents") for path in (home / folder).rglob("*.md")}


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    pc1, pc2 = world.pc1, world.pc2
    # Whether the machines share skills, which memloft 0.1.0 doesn't: then the skill another agent wrote is in both
    folders = [agent.skills, agent.other_skills] if has(pc1, ".claude/skills", HARBOR) else [agent.skills]

    for name in (GONE, BACK):
        skill(pc1, agent.skills, name, "SAFFRON")
    for home in (pc1, pc2):
        world.memloft(home, "sync")
    there = all(has(pc2, folder, name) for folder in folders for name in (GONE, BACK))
    results.check("the other machine has both skills to start with", there)

    def in_repo(name: str) -> bool:
        return any(f"/{name}/" in path for path in world.repo_files())

    def delete() -> None:
        shutil.rmtree(pc1 / agent.skills / GONE)

    pushed: list[bool] = []  # whether it was deleted in the memory repo, before the session ended
    agent.session(pc1, "What is 2 plus 3?", delete, "What is 4 plus 5?", lambda: pushed.append(not in_repo(GONE)))
    results.check("a skill deleted during a session is deleted in the memory repo after the turn", pushed == [True])
    if len(folders) > 1:
        results.check(f"and in {agent.other_skills} too", not has(pc1, agent.other_skills, GONE))
    session = agent.session(pc2, "What is 6 plus 7?")
    results.check(
        f"the other machine's next session deletes it, in {' and '.join(folders)}",
        not any(has(pc2, folder, GONE) for folder in folders),
    )
    results.check("and keeps the other skill", all(has(pc2, folder, BACK) for folder in folders))
    if agent.name == "claude-code":
        # Claude Code takes up a change to its skills by itself: docs/design.md
        results.check("the hook doesn't name the skill to Claude Code", GONE not in session.told)
    else:
        results.check(
            "the hook tells the model the skill was deleted", f"deleted: ~/{agent.skills}/{GONE}" in session.told
        )

    # The first machine deletes a skill, and before any sync, the memory repo is started over
    shutil.rmtree(pc1 / agent.skills / BACK)
    if len(folders) > 1:
        shutil.rmtree(pc1 / agent.other_skills / BACK)
    before = {home: files(home) for home in (pc1, pc2)}
    world.repo.rename(world.folder / "remote-before.git")  # as good as deleted: memloft never sees it again
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(world.repo)], check=True)
    (pc1 / ".memloft/repo").rename(world.folder / "pc1-repo-before")  # deleted, as the docs say
    world.memloft(pc1, "init", URL)
    results.check("memloft init sets up the new memory repo", bool(world.in_repo(agent.in_repo)))

    session = agent.session(pc2, "What is 8 plus 9?")
    results.check(
        "the other machine's next session says the repo was started over", STARTED_OVER in session.told + session.shown
    )
    if not agent.shows_messages:
        # memloft asks the model to pass it on: docs/design.md
        results.model(f"{agent.title} tells the user", "started over" in " ".join(session.said).lower())
    results.check("and deletes nothing there", before[pc2] <= files(pc2))
    results.check("it puts the skill the new repo lacks back in the repo", in_repo(BACK))
    agent.session(pc1, "What is 1 plus 9?")
    results.check("the first machine's next session deletes nothing there", before[pc1] <= files(pc1))
    results.check(
        "and brings back the skill it deleted before the restart, as nothing can say it was deleted",
        all(has(pc1, folder, BACK) for folder in folders),
    )


SCENARIO = Scenario(run)

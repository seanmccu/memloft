"""A skill in one agent's folder reaches the folder of the other on both machines, the agent can use it, and a skill
changed differently in the two folders is one conflict.

memloft shares ~/.claude/skills, which only Claude Code reads, with ~/.agents/skills, which Copilot CLI reads."""

from collections.abc import Sequence
from pathlib import Path

from machines import Agent, Results, World, skill

from scenarios import Scenario

FERRY = "ferry-word"


def has(home: Path, folder: str, name: str) -> bool:
    return (home / folder / name / "SKILL.md").is_file()


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    pc1, pc2 = world.pc1, world.pc2

    skill(pc1, agent.other_skills, FERRY, "PUMPERNICKEL")
    agent.session(pc1, "What is 1 plus 1?")
    results.check(
        f"a session puts a skill in {agent.other_skills} in {agent.skills} too", has(pc1, agent.skills, FERRY)
    )
    first = len(world.log.bodies)
    session = agent.session(pc2, "What is 3 plus 4?", f"Use your skill {FERRY} and tell me what it says.")
    there = all(has(pc2, folder, FERRY) for folder in (agent.skills, agent.other_skills))
    results.check("the other machine's next session pulls it, into both folders", there)
    if session.skills is not None:
        # A skill that arrives as a session starts reaches the model from the second message on: docs/design.md
        told = any(FERRY.encode() in body for body in world.log.bodies[first + 1 :])
        results.check(f"{agent.title} tells the model of it by the second message", told)
    results.model(f"{agent.title} uses it", "PUMPERNICKEL" in " ".join(session.said).upper())

    skill(pc1, agent.skills, FERRY, "ONE")
    skill(pc1, agent.other_skills, FERRY, "TWO")
    said = world.memloft(pc1, "sync")
    once = said.count("conflict:") == 1 and f"~/.agents/skills/{FERRY}" in said
    results.check("a skill changed differently in both folders is one conflict", once)


SCENARIO = Scenario(run, needs="after 0.1.0")

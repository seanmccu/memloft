"""On one machine, a change in a session of either agent reaches the other agent's next session, and the other machine.

What the two agents share on a machine is skills: memloft keeps ~/.claude/skills, which only Claude Code reads, the same
as ~/.agents/skills, which Copilot CLI reads. A skill is written in one agent's folder between two messages of its
session on the first machine, then the other agent has a session there, and then both have one on the second machine,
the other agent first. Then the same the other way round."""

from collections.abc import Sequence
from pathlib import Path

from machines import Agent, Results, World, read, skill

from scenarios import TOGETHER, Scenario

# Where both folders' skills are in the memory repo, with skills shared: docs/design.md
IN_REPO = "shared/home/skills"


def has(home: Path, folder: str, name: str, word: str) -> bool:
    return word in read(home / folder / name / "SKILL.md")


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    copilot, claude = agents
    across(world, claude, copilot, "relay-word", "QUINCE", results)
    across(world, copilot, claude, "beacon-word", "TAMARIND", results)


def across(world: World, writer: Agent, reader: Agent, name: str, word: str, results: Results) -> None:
    """A skill that writer's session on the first machine gets reaches reader there, and both on the second."""
    pc1, pc2 = world.pc1, world.pc2
    print(f"     a skill written in a {writer.title} session")
    writer.session(pc1, "What is 2 plus 5?", lambda: skill(pc1, writer.skills, name, word), "What is 9 plus 1?")
    results.check("it is pushed after the turn", word in world.in_repo(f"{IN_REPO}/{name}/SKILL.md"))
    # The sync that pushes it also copies it to the other folder, so that the other agent has it from the start
    results.check(f"the same sync puts it in {reader.skills} on {pc1.name}", has(pc1, reader.skills, name, word))
    session = reader.session(pc1, "What is 4 plus 4?", f"Use your skill {name} and tell me what it says.")
    if session.skills is not None:
        results.check(f"{reader.title}'s next session on {pc1.name} has it as it starts", name in session.skills)
    results.model(f"{reader.title} uses it on {pc1.name}", word in " ".join(session.said).upper())

    # The agent that didn't write it has the first session on the second machine, so its hook is the one that pulls
    first = len(world.log.bodies)
    pulled = reader.session(pc2, "What is 6 plus 2?", f"Use your skill {name} and tell me what it says.")
    there = all(has(pc2, folder, name, word) for folder in (reader.skills, reader.other_skills))
    results.check(f"{reader.title}'s next session on {pc2.name} pulls it, into both folders", there)
    if reader.shows_messages:
        # Claude Code takes up a change to a skill itself, from the second message on: memloft doesn't name it
        results.check(f"memloft doesn't name it to {reader.title}", name not in pulled.told)
        told = any(name.encode() in body for body in world.log.bodies[first + 1 :])
        results.check(f"{reader.title} tells the model of it by the second message", told)
    else:
        named = f"new: {world.named(pc2, f'{reader.skills}/{name}/SKILL.md')}" in pulled.told
        results.check(f"memloft names it to {reader.title}'s model, in the folder it reads", named)
    results.model(f"{reader.title} uses it on {pc2.name}", word in " ".join(pulled.said).upper())

    after = writer.session(pc2, "What is 1 plus 7?", f"Use your skill {name} and tell me what it says.")
    if after.skills is not None:
        results.check(f"{writer.title}'s next session on {pc2.name} has it as it starts", name in after.skills)
    results.check(f"nothing about it is left for memloft to tell {writer.title} there", name not in after.told)
    results.model(f"{writer.title} uses it on {pc2.name}", word in " ".join(after.said).upper())


SCENARIO = Scenario(run, agents=TOGETHER, needs="after 0.1.0")

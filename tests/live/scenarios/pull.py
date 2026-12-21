"""A session pulls what the other machine changed, and the hook tells the model.

The other machine changes the agent's instructions before a session of its own, which pushes the change."""

from collections.abc import Sequence

from machines import Agent, Results, World, put, read

from scenarios import Scenario


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    mine, theirs = world.pc1 / agent.instructions, world.pc2 / agent.instructions
    put(theirs, "End every answer with the word PINEAPPLE.")
    agent.session(world.pc2, "What is 5 plus 5?")
    results.check("a session pushes what changed before it", "PINEAPPLE" in world.in_repo(agent.in_repo))
    session = agent.session(world.pc1, "What is 17 times 3?")
    results.check("the other machine's next session pulls it", "PINEAPPLE" in read(mine))
    named = world.named(world.pc1, agent.instructions)
    results.check("the hook names the file to the model", f"changed: {named}" in session.told)
    results.model(f"{agent.title} follows the new instructions", "PINEAPPLE" in " ".join(session.said).upper())


SCENARIO = Scenario(run)

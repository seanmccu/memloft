"""A change made during a session is pushed after the turn, and the other machine's next session gets it.

The change is made between two messages, as an agent or the user would while a session runs."""

from collections.abc import Sequence

from machines import Agent, Results, World, put, read

from scenarios import Scenario


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    mine, theirs = world.pc1 / agent.instructions, world.pc2 / agent.instructions
    agent.session(
        world.pc1, "What is 8 plus 1?", lambda: put(mine, read(mine) + "Call me Captain."), "What is 2 plus 2?"
    )
    results.check("a change made during a session is pushed after the turn", "Captain" in world.in_repo(agent.in_repo))
    session = agent.session(world.pc2, "What is 6 plus 3?")
    results.check("the other machine's next session gets it", "Captain" in read(theirs))
    named = world.named(world.pc2, agent.instructions)
    results.check("the hook names the file to the model", f"changed: {named}" in session.told)


SCENARIO = Scenario(run)

"""Both machines change one file: both versions are kept, memloft says so in the next session, and after memloft sync
has shown it, says no more.

An agent that shows the user what a hook says is told once. One that doesn't, Copilot CLI, gets it for its model in
every session until memloft sync has shown it to the user."""

from collections.abc import Sequence

from machines import Agent, Results, World, put

from scenarios import Scenario

SAID = "waits for consol"


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    mine, theirs = world.pc1 / agent.instructions, world.pc2 / agent.instructions
    put(theirs, "Use metric units.")
    agent.session(world.pc2, "What is 5 plus 6?")
    put(mine, "Use imperial units.")
    first = agent.session(world.pc1, "What is 4 plus 4?")
    results.check("the first session after the conflict says so", SAID in first.told + first.shown)
    results.model(f"{agent.title} tells the user", "conflict" in " ".join(first.said).lower())
    second = agent.session(world.pc1, "What is 3 plus 3?")
    if agent.shows_messages:
        results.check("the next session doesn't say it again", SAID not in second.told + second.shown)
    else:
        results.check("the next session says it again, as the user may not have seen it", SAID in second.told)
    both = sorted(file.read_text(encoding="utf-8").strip() for file in mine.parent.glob(f"{mine.stem}*.md"))
    results.check("both versions are kept", both == ["Use imperial units.", "Use metric units."])
    results.check("memloft sync shows the conflict", SAID in world.memloft(world.pc1, "sync"))
    after = agent.session(world.pc1, "What is 7 plus 7?")
    results.check("after that, the hook says no more about it", "conflict" not in after.told + after.shown)


SCENARIO = Scenario(run)

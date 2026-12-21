"""memloft init and join ask the right questions, add the hooks, and bring the files to the other machine.

Both are run in a terminal, as a user does, and every question gets a yes: sync both agents, and share skills between
them. Then the agent runs a session on the other machine, with the skill another agent wrote. 0.1.0 asks nothing, syncs
only Claude Code and shares no skills, so with it only the rest is checked."""

import re
from collections.abc import Sequence

from machines import BOTH_AGENTS, HARBOR, Agent, Results, World, read
from terminal import Terminal, wait_for

from scenarios import Scenario

QUESTIONS = (r"Sync Copilot CLI too\?", r"Share your skills between them\?")


def answer_yes(terminal: Terminal, name: str) -> None:
    """Answer yes to each question, until the program ends."""
    at = 0

    def asked_or_ended() -> bool:
        return terminal.ended() or "[y/N]" in terminal.text[at:]

    while True:
        wait_for(asked_or_ended, 90, name, terminal)
        if "[y/N]" not in terminal.text[at:]:
            return
        at = len(terminal.text)
        terminal.type("y\r")


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    for home, command in ((world.pc1, "init"), (world.pc2, "join")):
        terminal = Terminal([*world.command(home), command, world.url], world.env, world.clones[home])
        try:
            answer_yes(terminal, f"memloft {command}")
        finally:
            terminal.close()
        hooks = read(home / agent.hooks)
        results.check(f"memloft {command} adds its hooks to {agent.title}", "memloft hooks run" in hooks)
        if not world.memlofts[home].meets(BOTH_AGENTS):
            continue
        asked = all(re.search(question, terminal.text) for question in QUESTIONS)
        results.check(f"memloft {command} asks about Copilot CLI and about sharing skills", asked)
        shared = all((home / folder / HARBOR / "SKILL.md").is_file() for folder in (agent.skills, agent.other_skills))
        results.check(f"after memloft {command}, both skills folders have the skill another agent wrote", shared)
    results.check(
        f"the other machine gets {agent.instructions}", "Keep answers" in read(world.pc2 / agent.instructions)
    )
    session = agent.session(world.pc2, f"Use your skill {HARBOR} and tell me what it says.")
    if session.skills is not None and world.memlofts[world.pc2].meets(BOTH_AGENTS):
        results.check(f"{agent.title} has the shared skill", HARBOR in session.skills)
    results.model(f"{agent.title} uses it", "MARZIPAN" in " ".join(session.said).upper())


SCENARIO = Scenario(run, set_up=False)

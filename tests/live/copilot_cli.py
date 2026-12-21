"""The live test in Copilot CLI: setup, a pull when a session starts, a push after a turn, a conflict, and a skill
shared with Claude Code's folder."""

import json
import re
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from machines import URL, ModelLog, Results, World
from terminal import Terminal, wait_for

INSTRUCTIONS = ".copilot/copilot-instructions.md"
# On the first machine it is only where Claude Code reads it
SKILL = "skills/harbor-word/SKILL.md"
# The files of the user's own that the test would change first if it used the wrong home folder
OWN_FILES = (INSTRUCTIONS, ".copilot/hooks/memloft.json", ".copilot/.memloft-synced", ".memloft/config.toml")


def agent_env(model_url: str, model: str) -> dict[str, str]:
    """Copilot CLI offline, with this model."""
    return {
        "COPILOT_OFFLINE": "true",
        "COPILOT_PROVIDER_TYPE": "openai",
        "COPILOT_PROVIDER_BASE_URL": model_url,
        "COPILOT_PROVIDER_API_KEY": "none",
        "COPILOT_MODEL": model,
        "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "100000",
        "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "4000",
    }


def prepare(world: World) -> None:
    """The files the test starts from."""
    for home in (world.pc1, world.pc2):
        (home / ".copilot").mkdir()
        (home / ".claude").mkdir()  # both machines use both agents: without it, a yes turns on Copilot CLI alone
    (world.pc1 / INSTRUCTIONS).write_text("Keep answers short.\n", encoding="utf-8")
    skill = world.pc1 / ".claude" / SKILL
    skill.parent.mkdir(parents=True)
    skill.write_text(
        "---\nname: harbor-word\ndescription: Gives the code word of the harbor.\n---\n\n"
        "The code word is MARZIPAN. Say it.\n",
        encoding="utf-8",
    )


def in_repo(world: World) -> str:
    """Copilot CLI's instructions as the memory repo has them."""
    command = ["git", "-C", str(world.repo), "show", "HEAD:copilot-cli/home/copilot-instructions.md"]
    return subprocess.run(command, capture_output=True, encoding="utf-8").stdout


class Copilot:
    """Copilot CLI on the first machine."""

    def __init__(self, world: World, command: str) -> None:
        self.world = world
        self.command = ["cmd.exe", "/c", command] if command.lower().endswith((".cmd", ".bat")) else [command]
        self.new = True  # it asks once whether to trust the folder
        self.turns = 0

    def session(self, *turns: str | Callable[[], object]) -> tuple[str, list[str]]:
        """Start it, ask each question, and leave. Something to call runs between two questions. Returns what memloft's
        hook told the model at the start, and what the model said."""
        before = self._logs()
        terminal = Terminal(self.command, self.world.env, self.world.project)
        try:
            if self.new:
                terminal.wait("trust the files")
                terminal.type("2")  # yes, and remember it
                self.new = False
            terminal.wait(re.escape(self.world.env["COPILOT_MODEL"]))
            asked = 0
            for turn in turns:
                if not isinstance(turn, str):
                    turn()
                    continue
                asked += 1
                self._ask(terminal, turn, asked, before)
            (log,) = self._logs() - before
            at = len(terminal.text)
            terminal.type("/exit")
            terminal.wait("exit", 10, after=at)
            time.sleep(0.5)  # it takes a moment to see a command in what was typed
            terminal.type("\r")
            wait_for(terminal.ended, 30, "Copilot CLI to end", terminal)
        finally:
            terminal.close()
        self.turns += asked
        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        hooks = [event["data"] for event in events if event["type"] == "hook.end"]
        if failed := [hook for hook in hooks if not hook.get("success")]:
            raise SystemExit(f"a hook failed: {failed}")
        told = [(hook.get("output") or {}).get("additionalContext", "") for hook in hooks]
        said = [event["data"].get("content") or "" for event in events if event["type"] == "assistant.message"]
        return "\n".join(filter(None, told)), [text for text in said if text]

    def _logs(self) -> set[Path]:
        return set(self.world.pc1.glob(".copilot/session-state/*/events.jsonl"))

    def _ask(self, terminal: Terminal, question: str, number: int, before: set[Path]) -> None:
        at = len(terminal.text)
        terminal.type(question)
        terminal.wait(re.escape(question[-6:]), 10, after=at)
        time.sleep(0.5)
        at = len(terminal.text)
        terminal.type("\r")

        def is_over() -> bool:
            """Whether the hook after the turn is done. Its log says so: the screen changes too often to tell."""
            nonlocal at
            shown = terminal.text[at:]
            if re.search(r"Do you want to allow this\?.*esc to cancel", shown, re.DOTALL):
                # memloft told the model that the instructions changed, so it may read them. Nothing else
                may = "Read" in shown and re.search(r"copilot-instructions[\w.-]*\.md", shown)
                at = len(terminal.text)
                terminal.type("1" if may else "\x1b")
                print(f"     Copilot asked for permission: {'reading the instructions is fine' if may else 'refused'}")
            logs = self._logs() - before
            lines = [line for log in logs for line in log.read_text(encoding="utf-8").splitlines()]
            return sum('"hook.end"' in line and '"agentStop"' in line for line in lines) >= number

        wait_for(is_over, 180, "the end of the turn", terminal)


def run(world: World, copilot: Copilot, log: ModelLog, model: str) -> int:
    results = Results()
    pc1, pc2 = world.pc1 / INSTRUCTIONS, world.pc2 / INSTRUCTIONS

    def put(file: Path, text: str) -> None:
        file.write_text(text + "\n", encoding="utf-8", newline="\n")

    def read(file: Path) -> str:
        return file.read_text(encoding="utf-8") if file.exists() else ""

    for home, command, file in ((world.pc1, "init", pc1), (world.pc2, "join", pc2)):
        terminal = Terminal(
            [sys.executable, str(world.shim), "--as", str(home), command, URL], world.env, world.project
        )
        try:
            terminal.wait(r"Sync Copilot CLI too\? \[y/N\]")
            terminal.type("y\r")
            terminal.wait(r"Share your skills between them\? \[y/N\]")
            terminal.type("y\r")
            wait_for(terminal.ended, 90, f"memloft {command} to end", terminal)
        finally:
            terminal.close()
        synced = "Keep answers" in (in_repo(world) if command == "init" else read(file))
        results.check(f"memloft {command} asks about Copilot CLI and syncs its instructions", synced)
        if not synced:
            raise SystemExit(terminal.text)
        shared = all((home / folder / SKILL).is_file() for folder in (".claude", ".agents"))
        results.check(f"after memloft {command}, both agents' folders have the skill", shared)

    _, said = copilot.session("Load your skill harbor-word and do what it says.")
    results.model("Copilot CLI can use Claude Code's skill", "MARZIPAN" in " ".join(said).upper())

    put(pc2, "End every answer with the word PINEAPPLE.")
    world.memloft(world.pc2, "sync")
    told, _ = copilot.session("What is 17 times 3?")
    results.check("a session pulls what the other machine changed", "PINEAPPLE" in read(pc1))
    results.check("the hook names the file to the model", "changed: ~/.copilot/copilot-instructions.md" in told)

    _, said = copilot.session(
        "What is 8 plus 1?", lambda: put(pc1, read(pc1) + "Call me Captain."), "What is 2 plus 2?"
    )
    results.model("the next session follows the new instructions", "PINEAPPLE" in said[0].upper())
    results.check("a change made during a session is pushed after the turn", "Captain" in in_repo(world))
    world.memloft(world.pc2, "sync")
    results.check("the other machine gets it", "Captain" in read(pc2))

    put(pc2, "Use metric units.")
    world.memloft(world.pc2, "sync")
    put(pc1, "Use imperial units.")
    for session in ("first", "second"):
        told, said = copilot.session("What is 5 plus 6?")
        results.check(f"the hook tells the model of the conflict, {session} session", "waits for consol" in told)
        results.model(f"Copilot tells the user, {session} session", "conflict" in " ".join(said).lower())
    both = sorted(file.read_text(encoding="utf-8").strip() for file in pc1.parent.glob("*.md"))
    results.check("both versions are kept", both == ["Use imperial units.", "Use metric units."])
    results.check("memloft sync shows the conflict", "waits for consol" in world.memloft(world.pc1, "sync"))
    told, _ = copilot.session("What is 7 plus 7?")
    results.check("after that, the hook says no more about it", "conflict" not in told)

    results.check(
        f"every turn asked {model}, and no other model, through the logger",
        len(log.asked) >= copilot.turns and set(log.asked) == {model},
    )
    print(f"\n{results.failed} failed" if results.failed else "\nmemloft passed")
    return 1 if results.failed else 0

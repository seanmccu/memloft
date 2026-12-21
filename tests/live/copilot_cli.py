"""Copilot CLI as either machine, for the live test. It runs in a terminal of its own, as a user sees it, and asks the
model at an OpenAI-style API through the logger."""

import json
import re
import time
from pathlib import Path

from machines import Session, Turn, World, hooks_said
from terminal import Terminal, wait_for

# The files of the user's own that the test would change first if it used the wrong home folder
OWN_FILES = (
    ".copilot/copilot-instructions.md",
    ".copilot/hooks/memloft.json",
    ".copilot/.memloft-synced",
    ".memloft/config.toml",
)


def agent_env(model_url: str, model: str) -> dict[str, str]:
    """Copilot CLI offline, with this model."""
    return {
        "COPILOT_OFFLINE": "true",
        # Run the program the test names, not a newer version it finds in its cache
        "COPILOT_AUTO_UPDATE": "false",
        "COPILOT_PROVIDER_TYPE": "openai",
        "COPILOT_PROVIDER_BASE_URL": model_url,
        "COPILOT_PROVIDER_API_KEY": "none",
        "COPILOT_MODEL": model,
        "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "100000",
        "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "4000",
    }


class Copilot:
    name = "copilot-cli"
    title = "Copilot CLI"
    instructions = ".copilot/copilot-instructions.md"
    in_repo = "copilot-cli/home/copilot-instructions.md"
    hooks = ".copilot/hooks/memloft.json"
    skills = ".agents/skills"
    other_skills = ".claude/skills"
    needs = "after 0.1.0"  # the oldest memloft that syncs it
    shows_messages = False

    def __init__(self, world: World, command: str) -> None:
        self.world = world
        self.command = ["cmd.exe", "/c", command] if command.lower().endswith((".cmd", ".bat")) else [command]
        self.trusted: set[Path] = set()  # it asks once on each machine whether to trust the folder

    def session(self, home: Path, *turns: Turn) -> Session:
        before = self._logs(home)
        since = len(self.world.answers())
        self._cancelled = 0  # turns that ended without the hook after them
        terminal = Terminal(self.command, self.world.env_of(home), self.world.clones[home])
        try:
            if home not in self.trusted:
                terminal.wait("trust the files")
                terminal.type("2")  # yes, and remember it
                self.trusted.add(home)
            terminal.wait(re.escape(self.world.env["COPILOT_MODEL"]))
            asked = 0
            for turn in turns:
                if not isinstance(turn, str):
                    turn()
                    continue
                asked += 1
                self._ask(terminal, home, turn, asked, before)
            (log,) = self._logs(home) - before
            at = len(terminal.text)
            terminal.type("/exit")
            terminal.wait("exit", 10, after=at)
            time.sleep(0.5)  # it takes a moment to see a command in what was typed
            terminal.type("\r")
            wait_for(terminal.ended, 30, "Copilot CLI to end", terminal)
        finally:
            terminal.close()
        self.world.sessions += 1
        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        hooks = [event["data"] for event in events if event["type"] == "hook.end"]
        if failed := [hook for hook in hooks if not hook.get("success")]:
            raise SystemExit(f"a hook failed: {failed}")
        said = [event["data"].get("content") or "" for event in events if event["type"] == "assistant.message"]
        told, shown = hooks_said(self.world, home, since)
        return Session(told, shown, [text for text in said if text], None)

    @staticmethod
    def _logs(home: Path) -> set[Path]:
        return set(home.glob(".copilot/session-state/*/events.jsonl"))

    def _ask(self, terminal: Terminal, home: Path, question: str, number: int, before: set[Path]) -> None:
        at = len(terminal.text)
        terminal.type(question)
        terminal.wait(re.escape(question[-6:]), 10, after=at)
        time.sleep(0.5)
        at = len(terminal.text)
        terminal.type("\r")

        refused = False

        def is_over() -> bool:
            """Whether the hook after the turn is done. Its log says so: the screen changes too often to tell."""
            nonlocal at, refused
            shown = terminal.text[at:]
            if refused and "Operation cancelled" in shown:
                self._cancelled += 1  # a refusal ends the turn, and no hook runs after it
                self.world.cancelled += 1
                return True
            if re.search(r"Do you want to (allow this|run this command)\?.*esc to cancel", shown, re.DOTALL):
                # memloft told the model that the instructions changed, and a message asks it to use a skill, so it may
                # read those, with its tool or a shell command. Nothing else
                reads = re.search(r"\b(Read|Get-Content|cat|type)\b", shown)
                may = reads and re.search(r"copilot-instructions[\w.-]*\.md|SKILL\.md", shown)
                at = len(terminal.text)
                refused = not may
                terminal.type("1" if may else "\x1b")
                print(f"     Copilot asked for permission: {'to read, which is fine' if may else 'refused'}")
            logs = self._logs(home) - before
            lines = [line for log in logs for line in log.read_text(encoding="utf-8").splitlines()]
            return sum('"hook.end"' in line and '"agentStop"' in line for line in lines) >= number - self._cancelled

        wait_for(is_over, 180, "the end of the turn", terminal)

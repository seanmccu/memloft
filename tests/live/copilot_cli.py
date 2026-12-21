"""Copilot CLI as either machine, for the live test. It runs in a terminal of its own, as a user sees it, and asks the
model at an OpenAI-style API through the logger."""

import json
import re
import time
from pathlib import Path
from typing import Any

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
        seen: dict[str, float] = {}  # each request for permission, and when the test first saw it
        answered: set[str] = set()

        def is_over() -> bool:
            """Whether the hook after the turn is done. Its log says so: the screen changes too often to tell."""
            nonlocal refused
            if refused and "Operation cancelled" in terminal.text[at:]:
                self._cancelled += 1  # a refusal ends the turn, and no hook runs after it
                self.world.cancelled += 1
                return True
            events = self._events(home, before)
            done = {event["data"]["requestId"] for event in events if event["type"] == "permission.completed"}
            waiting = [
                event["data"]
                for event in events
                if event["type"] == "permission.requested" and event["data"]["requestId"] not in done | answered
            ]
            # The log, not the screen, says which requests wait. A model can make several at once, and Copilot CLI
            # shows them one after another, redrawing only the lines that change, so the next one's question doesn't
            # appear on the screen again. Oldest first, once it has had a moment to be shown
            if waiting:
                request = waiting[0]
                key = request["requestId"]
                if time.monotonic() - seen.setdefault(key, time.monotonic()) >= 1:
                    may = self._may(request["permissionRequest"])
                    refused = refused or not may
                    terminal.type("1" if may else "\x1b")
                    answered.add(key)
                    what = request["permissionRequest"].get("intention", "?")
                    print(f"     Copilot asked for permission: {what}, {'which is fine' if may else 'refused'}")
            stops = [event for event in events if event["type"] == "hook.end"]
            return sum(1 for event in stops if event["data"].get("hookType") == "agentStop") >= number - self._cancelled

        wait_for(is_over, 180, "the end of the turn", terminal)

    def _may(self, request: dict[str, object]) -> bool:
        """memloft told the model that the instructions changed, and a message asks it to use a skill, so it may read
        those, with its tool or a shell command, in the test's own folder. Nothing else: a model can take ~ for another
        folder, which is the user's own."""
        text = json.dumps(request)
        reads = request.get("kind") == "read" or re.search(r"\b(Get-Content|cat|type)\b", text)
        wanted = re.search(r"copilot-instructions[\w.-]*\.md|SKILL\.md", text)
        path = request.get("path")
        inside = not isinstance(path, str) or Path(path).resolve().is_relative_to(self.world.folder.resolve())
        return bool(reads and wanted and inside)

    def _events(self, home: Path, before: set[Path]) -> list[dict[str, Any]]:
        """The events of this session so far. Copilot CLI may be writing the last line."""
        events = []
        for log in self._logs(home) - before:
            for line in log.read_text(encoding="utf-8").splitlines():
                try:
                    events.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
        return events

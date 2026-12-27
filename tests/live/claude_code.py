"""Claude Code as either machine, for the live test.

It runs as claude -p, which needs no terminal, and asks the model at Claude's API through the logger, so no Claude
account is used."""

import json
import queue
import subprocess
import threading
import time
from pathlib import Path

from machines import ModelLog, Session, Turn, World, hooks_said

# The files of the user's own that the test would change first if it used the wrong home folder
OWN_FILES = (".claude/settings.json", ".claude/.memloft-synced", ".memloft/config.toml")


def agent_env(log: ModelLog, model: str) -> dict[str, str]:
    """Claude Code with this model for everything, and nothing it would do on its own besides."""
    return {
        "ANTHROPIC_BASE_URL": log.url.removesuffix("/v1"),
        "ANTHROPIC_API_KEY": "none",
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
    }


class Claude:
    name = "claude-code"
    title = "Claude Code"
    instructions = ".claude/CLAUDE.md"
    in_repo = "claude-code/home/CLAUDE.md"
    hooks = ".claude/settings.json"
    skills = ".claude/skills"
    other_skills = ".agents/skills"
    needs = "0.1.0"  # the oldest memloft that syncs it
    shows_messages = True

    def __init__(self, world: World, command: str) -> None:
        self.world = world
        self.command = ["cmd.exe", "/c", command] if command.lower().endswith((".cmd", ".bat")) else [command]

    def session(self, home: Path, *turns: Turn) -> Session:
        """Each message is sent once the answer to the one before has come."""
        command = [*self.command, "-p", "--verbose", "--input-format", "stream-json", "--output-format", "stream-json"]
        command += ["--model", self.world.env["ANTHROPIC_MODEL"]]
        since = len(self.world.answers())
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=self.world.env_of(home),
            cwd=self.world.clones[home],
            encoding="utf-8",
        )
        assert process.stdin and process.stdout and process.stderr
        lines: queue.Queue[str | None] = queue.Queue()
        errors: list[str] = []

        def read() -> None:
            assert process.stdout
            for line in process.stdout:
                lines.put(line)
            lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        threading.Thread(target=lambda: errors.extend(process.stderr or []), daemon=True).start()
        events: list[dict[str, object]] = []

        def answered() -> None:
            end = time.monotonic() + 900
            while True:
                try:
                    line = lines.get(timeout=max(end - time.monotonic(), 0.1))
                except queue.Empty:
                    process.kill()
                    raise SystemExit("Claude Code didn't answer in 15 minutes") from None
                if line is None:
                    raise SystemExit(f"Claude Code ended before it answered:\n{''.join(errors)[-1500:]}")
                if line.startswith("{"):
                    events.append(json.loads(line))
                    if events[-1].get("type") == "result":
                        return

        try:
            for turn in turns:
                if not isinstance(turn, str):
                    turn()
                    continue
                message = {"type": "user", "message": {"role": "user", "content": turn}}
                process.stdin.write(json.dumps(message) + "\n")
                process.stdin.flush()
                answered()
            process.stdin.close()
            process.wait(120)
        finally:
            if process.poll() is None:
                process.kill()
        self.world.sessions += 1
        start = next((event for event in events if event.get("subtype") == "init"), {})
        listed = [*start.get("skills", []), *start.get("slash_commands", [])]  # type: ignore[misc]
        said = [str(event.get("result") or "") for event in events if event.get("type") == "result"]
        told, shown = hooks_said(self.world, home, since)
        return Session(told, shown, said, [str(name) for name in listed])

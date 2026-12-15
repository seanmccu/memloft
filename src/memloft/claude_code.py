"""Asking Claude Code a question, through the claude command the user has installed and signed in."""

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Mapping
from typing import Any

from memloft.proposals import AskError

TIMEOUT_SECONDS = 30 * 60

# Claude gets no tools, so all it can do is answer, whatever the text it is given says. Without the user's hooks and
# instructions (--safe-mode) and without a transcript, the question leaves nothing in ~/.claude.
OPTIONS = (
    "--print",
    "--output-format=json",
    "--tools=",
    "--strict-mcp-config",
    "--safe-mode",
    "--disable-slash-commands",
    "--no-session-persistence",
)


def find() -> str:
    """The claude command's path."""
    command = shutil.which("claude")
    if command is None:
        raise AskError("this needs Claude Code's claude command, which isn't installed or isn't on the PATH")
    return command


def ask(command: str, prompt: str, schema: Mapping[str, Any]) -> Any:
    """Claude Code's answer to the prompt, as JSON that fits the schema."""
    # In an empty folder: Claude Code tells Claude about the one it runs in
    with tempfile.TemporaryDirectory(prefix="memloft-") as folder:
        try:
            done = subprocess.run(
                [command, *OPTIONS, "--json-schema", json.dumps(schema)],
                input=prompt.encode(),
                capture_output=True,
                cwd=folder,
                # Set when memloft runs inside a Claude Code session
                env={name: value for name, value in os.environ.items() if name != "CLAUDECODE"},
                timeout=TIMEOUT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as e:
            raise AskError(f"Claude Code didn't answer within {TIMEOUT_SECONDS // 60} minutes") from e
        except OSError as e:
            raise AskError(f"can't run {command}: {e.strerror or e}") from e
    try:
        answer = json.loads(done.stdout)
        failed, said, found = answer["is_error"], answer.get("result"), answer.get("structured_output")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        said = done.stderr.decode("utf-8", "replace").strip()
        raise AskError(f"Claude Code failed: {said or f'exit code {done.returncode}'}") from e
    if failed or found is None:
        raise AskError(f"Claude Code failed: {said or answer.get('subtype') or 'it gave no answer'}")
    return found

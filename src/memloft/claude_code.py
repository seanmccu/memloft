"""Asking Claude Code a question, through its claude command."""

import json
from collections.abc import Mapping
from typing import Any

from memloft import asking, log
from memloft.agents import CLAUDE_CODE
from memloft.proposals import AskError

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
    return asking.find(CLAUDE_CODE)


def ask(command: str, prompt: str, schema: Mapping[str, Any]) -> Any:
    """Claude Code's answer to the prompt, as JSON that fits the schema."""
    # CLAUDECODE is set when memloft runs inside a Claude Code session
    done = asking.run(
        CLAUDE_CODE, [command, *OPTIONS, "--json-schema", json.dumps(schema)], prompt, without=("CLAUDECODE",)
    )
    try:
        answer = json.loads(done.stdout)
        failed, said, found = answer["is_error"], answer.get("result"), answer.get("structured_output")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise AskError(f"Claude Code failed: {asking.why(done)}") from e
    if failed or found is None:
        log.hide(str(said or ""))  # it can quote a note
        raise AskError(f"Claude Code failed: {said or answer.get('subtype') or 'it gave no answer'}")
    return found

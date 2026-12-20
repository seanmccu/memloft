"""Asking Copilot CLI a question, through its copilot command."""

import json
from collections.abc import Mapping
from typing import Any

from memloft import asking
from memloft.agents import COPILOT_CLI
from memloft.proposals import AskError

# The model gets no tools, so all it can do is answer, whatever the text it is given says. Copilot CLI has no option for
# "none": it offers the tools that are named, and nothing is called this. An empty list offers all of them.
OPTIONS = (
    "--silent",
    "--no-color",
    "--available-tools=none",
    "--deny-tool=shell",
    "--deny-tool=write",
    "--disable-builtin-mcps",
    "--no-custom-instructions",
    "--no-ask-user",
    "--no-auto-update",
    # It keeps every session on the machine. This one isn't copied to the user's GitHub account, and has a name the user
    # can find it by
    "--sync-session=off",
    "--name=memloft consolidate",
    # Without this it doesn't read SETTINGS
    "--trust-folder",
)

# A repository's settings, in the folder it runs in. No option turns off the user's hooks, memloft's among them
SETTINGS = {".github/copilot/settings.json": json.dumps({"disableAllHooks": True})}

# It can't hold a model to a schema, and one in six answers in the trials had something wrong with it
TRIES = 3

FORMAT = """
Answer with one JSON object and nothing else: no text before or after it, and no code fence. It has to fit this JSON \
Schema:

{schema}
"""

AGAIN = """
You were asked this before, and your answer wasn't one JSON object that fits the schema. Answer with only that object.
"""


def find() -> str:
    """The copilot command's path."""
    return asking.find(COPILOT_CLI, "copilot")


def ask(command: str, prompt: str, schema: Mapping[str, Any]) -> Any:
    """Copilot CLI's answer to the prompt: a JSON object with what the schema requires."""
    question = prompt + FORMAT.format(schema=json.dumps(schema))
    for number in range(TRIES):
        done = asking.run(COPILOT_CLI, [command, *OPTIONS], question + (AGAIN if number else ""), files=SETTINGS)
        if done.returncode:
            raise AskError(f"Copilot CLI failed: {asking.why(done)}")
        found = _objects(done.stdout.decode("utf-8", "replace"), schema["required"])
        if len(found) == 1:
            return found[0]
    raise AskError(f"Copilot CLI gave no answer memloft can read, in {TRIES} tries")


def _objects(text: str, required: list[str]) -> list[Any]:
    """Every JSON object in the text that has what is required, also with other text around it."""
    decoder = json.JSONDecoder()
    found = []
    start = text.find("{")
    while start >= 0:
        end = start + 1
        try:
            value, after = decoder.raw_decode(text, start)
        except ValueError:
            pass
        else:
            if all(name in value for name in required):
                found.append(value)
                end = after
        start = text.find("{", end)
    return found

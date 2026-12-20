"""Running the claude command, with a script in its place that answers what a test tells it to."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from memloft import claude_code
from memloft.proposals import ANSWER, AskError

SCRIPT = """\
import json, os, pathlib, sys
here = pathlib.Path(__file__).parent
seen = {
    "arguments": sys.argv[1:],
    "prompt": sys.stdin.buffer.read().decode("utf-8"),
    "folder": os.listdir("."),
    "nested": "CLAUDECODE" in os.environ,
}
(here / "seen.json").write_text(json.dumps(seen))
sys.stderr.write("it broke")
sys.stdout.write((here / "answer").read_text())
sys.exit(1)
"""


def fake(folder: Path, answer: str) -> str:
    (folder / "fake.py").write_text(SCRIPT)
    (folder / "answer").write_text(answer)
    if os.name == "nt":
        # npm installs claude as a .cmd file too
        command = folder / "claude.cmd"
        command.write_text(f'@"{sys.executable}" "{folder / "fake.py"}" %*\n')
    else:
        command = folder / "claude"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "fake.py"}" "$@"\n')
        command.chmod(0o755)
    return str(command)


def test_claude_gets_the_prompt_and_no_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLAUDECODE", "1")
    answer: dict[str, Any] = {"changes": []}
    command = fake(tmp_path, json.dumps({"is_error": False, "result": "", "structured_output": answer}))
    assert claude_code.ask(command, "café\nline two", ANSWER) == answer
    seen = json.loads((tmp_path / "seen.json").read_text())
    assert seen["prompt"] == "café\nline two"
    assert seen["folder"] == [] and not seen["nested"]
    assert {"--print", "--tools=", "--safe-mode", "--strict-mcp-config"} <= set(seen["arguments"])
    assert json.loads(seen["arguments"][-1]) == ANSWER


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ('{"is_error": true, "result": "Failed to authenticate"}', "Failed to authenticate"),
        (
            '{"is_error": false, "subtype": "error_max_structured_output_retries"}',
            "error_max_structured_output_retries",
        ),
        ("", "it broke"),
        ("[]", "it broke"),
    ],
)
def test_a_failure_says_why(tmp_path: Path, answer: str, said: str) -> None:
    with pytest.raises(AskError, match=f"Claude Code failed: {said}"):
        claude_code.ask(fake(tmp_path, answer), "x", ANSWER)


def test_without_claude_it_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(AskError, match="its claude command isn't installed.*consolidate.agent"):
        claude_code.find()


def test_a_command_that_cant_run_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(AskError, match="can't run"):
        claude_code.ask(str(tmp_path / "missing"), "x", ANSWER)

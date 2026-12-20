"""Running the copilot command, with a script in its place that gives the answers a test tells it to."""

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from memloft import copilot_cli
from memloft.proposals import ANSWER, AskError

# It leaves a process in the folder it runs in, as a tool server the user has set up can
SCRIPT = """\
import json, pathlib, subprocess, sys
here = pathlib.Path(__file__).parent
number = len(list(here.glob("seen-*")))
seen = {
    "arguments": sys.argv[1:],
    "prompt": sys.stdin.buffer.read().decode("utf-8"),
    "files": {p.as_posix(): p.read_text() for p in pathlib.Path(".").rglob("*") if p.is_file()},
}
(here / f"seen-{number}").write_text(json.dumps(seen))
nothing = subprocess.DEVNULL
subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2)"], stdin=nothing, stdout=nothing, stderr=nothing)
answers = json.loads((here / "answers").read_text())
sys.stderr.write("it broke")
sys.stdout.buffer.write(answers[number].encode("utf-8"))
sys.exit(answers[number] == "")
"""

CHANGES: dict[str, Any] = {"changes": [{"path": "a.md", "content": 'café {"x": 1}', "reason": "why"}]}
TEXT = json.dumps(CHANGES, ensure_ascii=False)


def fake(folder: Path, *answers: str) -> str:
    (folder / "fake.py").write_text(SCRIPT)
    (folder / "answers").write_text(json.dumps(answers))
    if os.name == "nt":
        command = folder / "copilot.cmd"
        command.write_text(f'@"{sys.executable}" "{folder / "fake.py"}" %*\n')
    else:
        command = folder / "copilot"
        command.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{folder / "fake.py"}" "$@"\n')
        command.chmod(0o755)
    return str(command)


def seen(folder: Path) -> list[dict[str, Any]]:
    return [json.loads(path.read_text()) for path in sorted(folder.glob("seen-*"))]


def test_copilot_gets_the_prompt_and_no_tools_and_runs_no_hooks(tmp_path: Path) -> None:
    long = "café\n" * 20_000  # more than fits on a command line
    assert copilot_cli.ask(fake(tmp_path, TEXT), long, ANSWER) == CHANGES
    (run,) = seen(tmp_path)
    assert run["prompt"].startswith(long) and json.dumps(ANSWER) in run["prompt"]
    assert run["files"] == {".github/copilot/settings.json": '{"disableAllHooks": true}'}
    wanted = {"--available-tools=none", "--no-custom-instructions", "--sync-session=off", "--trust-folder"}
    assert wanted <= set(run["arguments"])


@pytest.mark.parametrize("around", ["I'll settle {{this}}.\n\n{}\n", "```json\n{}\n```", "{}\n"])
def test_text_around_the_answer_is_left_out(tmp_path: Path, around: str) -> None:
    text = around.replace("{}", TEXT, 1)
    assert copilot_cli.ask(fake(tmp_path, text), "x", ANSWER) == CHANGES
    assert len(seen(tmp_path)) == 1


@pytest.mark.parametrize("unusable", ["Done.", '{"path": "a.md"}', TEXT[:-5], f"{TEXT}\n{TEXT}"])
def test_an_answer_that_cant_be_read_is_asked_for_again(tmp_path: Path, unusable: str) -> None:
    assert copilot_cli.ask(fake(tmp_path, unusable, TEXT), "x", ANSWER) == CHANGES
    first, second = seen(tmp_path)
    assert second["prompt"] == first["prompt"] + copilot_cli.AGAIN


def test_it_gives_up_after_three_tries(tmp_path: Path) -> None:
    with pytest.raises(AskError, match="no answer memloft can read, in 3 tries"):
        copilot_cli.ask(fake(tmp_path, "no", "no", "no"), "x", ANSWER)


def test_a_failure_says_why_and_isnt_tried_again(tmp_path: Path) -> None:
    with pytest.raises(AskError, match="Copilot CLI failed: it broke"):
        copilot_cli.ask(fake(tmp_path, ""), "x", ANSWER)
    assert len(seen(tmp_path)) == 1


def test_without_copilot_it_says_what_to_do(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(AskError, match=r"its copilot command isn't installed.*consolidate\.agent"):
        copilot_cli.find()

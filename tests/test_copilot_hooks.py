import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from memloft import claude_hooks
from memloft.agents import COPILOT_CLI
from memloft.claude_hooks import HooksError
from memloft.copilot_hooks import install, installed, remove

RUN = "memloft hooks run --agent copilot-cli"


@pytest.fixture
def file(tmp_path: Path) -> Path:
    return tmp_path / ".copilot" / "hooks" / "memloft.json"


def write(file: Path, doc: Any) -> bytes:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps(doc, indent=4) + "\n", encoding="utf-8", newline="\n")
    return file.read_bytes()


def test_the_command_names_the_agent() -> None:
    assert claude_hooks.command(None, COPILOT_CLI) == RUN
    assert claude_hooks.command(Path("my.toml"), COPILOT_CLI).startswith(f"{RUN} --config ")
    assert claude_hooks.command(None, replace(COPILOT_CLI, named_in_hooks=False)) == "memloft hooks run"


def test_install_writes_a_file_and_remove_deletes_it(file: Path) -> None:
    assert installed(file) == {"SessionStart": False, "Stop": False}
    assert not remove(file)
    assert install(file, RUN)
    hook = {"type": "command", "command": RUN, "timeoutSec": 60}
    assert json.loads(file.read_bytes()) == {"version": 1, "hooks": {"SessionStart": [hook], "Stop": [hook]}}
    assert installed(file) == {"SessionStart": True, "Stop": True}
    assert not install(file, RUN)
    assert remove(file)
    assert not file.exists() and file.parent.exists()


def test_installing_again_keeps_the_users_timeout_but_not_another_command(file: Path) -> None:
    install(file, RUN)
    doc = json.loads(file.read_bytes())
    doc["hooks"]["Stop"][0]["timeoutSec"] = 5
    before = write(file, doc)
    assert not install(file, RUN)
    assert file.read_bytes() == before
    assert install(file, f"{RUN} --config /other.toml")
    hooks = json.loads(file.read_bytes())["hooks"]
    assert [[hook["command"] for hook in entries] for entries in hooks.values()] == [
        [f"{RUN} --config /other.toml"],
        [f"{RUN} --config /other.toml"],
    ]


def test_what_the_user_added_to_the_file_stays(file: Path) -> None:
    theirs = {"version": 1, "hooks": {"Stop": [{"type": "command", "bash": "say done"}], "preCompact": []}}
    before = write(file, theirs)
    assert install(file, RUN)
    assert len(json.loads(file.read_bytes())["hooks"]["Stop"]) == 2
    assert remove(file)
    assert file.read_bytes() == before


@pytest.mark.parametrize("text", ["{", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}'])
def test_a_file_memloft_cant_read_stays_as_it_is(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True)
    file.write_text(text)
    for change in (lambda: install(file, RUN), lambda: remove(file), lambda: installed(file)):
        with pytest.raises(HooksError, match=r"memloft\.json"):
            change()
    assert file.read_text() == text

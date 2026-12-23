import os
import shlex
from dataclasses import replace
from pathlib import Path

import pytest

from memloft.agents import CLAUDE_CODE, COPILOT_CLI
from memloft.hook_files import command

RUN = "memloft hooks run"


def test_the_command_names_the_agent() -> None:
    assert command(None, COPILOT_CLI) == f"{RUN} --agent copilot-cli"
    assert command(Path("my.toml"), COPILOT_CLI).startswith(f"{RUN} --agent copilot-cli --config ")
    assert command(None, replace(COPILOT_CLI, named_in_hooks=False)) == RUN


def test_the_command_names_the_settings_file_by_its_full_path() -> None:
    assert command(None, CLAUDE_CODE) == RUN
    path = Path(os.path.abspath("my settings.toml"))
    words = shlex.split(command(Path("my settings.toml"), CLAUDE_CODE))
    assert words[:4] == ["memloft", "hooks", "run", "--config"]
    assert [Path(word) for word in words[4:]] == [path]


@pytest.mark.skipif(os.name != "nt", reason="PowerShell and Git Bash are what Windows has")
def test_on_windows_the_command_means_the_same_in_both_shells() -> None:
    assert command(Path("C:\\a b\\$x.toml"), CLAUDE_CODE) == f"{RUN} --config 'C:/a b/$x.toml'"
    assert command(Path("C:\\it's\\x.toml"), CLAUDE_CODE) == f'{RUN} --config "C:/it\'s/x.toml"'

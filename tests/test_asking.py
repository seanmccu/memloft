"""Running an agent's command: its time limit ends what it started, on every system."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from memloft import asking
from memloft.agents import CLAUDE_CODE
from memloft.proposals import AskError

# It sleeps longer than the limit, as an agent that got stuck would, and says which process it is
SLEEPER = """\
import os, pathlib, sys, time
pathlib.Path(sys.argv[1]).write_text(str(os.getpid()))
time.sleep(25)
"""


def running_on_windows(pid: int) -> bool:
    done = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
    return str(pid) in done.stdout


@pytest.mark.skipif(sys.platform != "win32", reason="npm installs the agents as .cmd files on Windows")
def test_on_windows_the_limit_ends_the_cmd_and_the_agent_behind_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text(SLEEPER, encoding="utf-8")
    pids = tmp_path / "pid"
    command = tmp_path / "claude.cmd"
    command.write_text(f'@"{sys.executable}" "{sleeper}" "{pids}" %*\n', encoding="utf-8")
    monkeypatch.setattr(asking, "TIMEOUT_SECONDS", 5)
    started = time.monotonic()
    with pytest.raises(AskError, match="didn't answer within"):
        asking.run(CLAUDE_CODE, [str(command)], "x")
    # The program memloft starts is cmd.exe: stopping it alone would wait for the agent behind it to finish
    assert time.monotonic() - started < 15
    assert not running_on_windows(int(pids.read_text(encoding="utf-8")))

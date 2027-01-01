"""Running an agent's command: its time limit, and Ctrl-C, end what it started, on every system."""

import os
import signal
import subprocess
import sys
import threading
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


def alive(pid: int) -> bool:
    """Whether the process is still running. A zombie counts as gone, since nothing it held is open."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    stat = Path(f"/proc/{pid}/stat")
    return not stat.exists() or stat.read_text().split()[2] != "Z"


def wait_until_gone(pid: int, seconds: float = 10) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not alive(pid):
            return True
        time.sleep(0.1)
    return False


def posix_agent(tmp_path: Path) -> tuple[str, Path]:
    """A command as npm installs it off Windows: a shell script that starts the agent and waits for it, so the agent
    is a grandchild of memloft."""
    sleeper = tmp_path / "sleeper.py"
    sleeper.write_text(SLEEPER, encoding="utf-8")
    pids = tmp_path / "pid"
    command = tmp_path / "claude"
    command.write_text(f'#!/bin/sh\n"{sys.executable}" "{sleeper}" "{pids}" "$@"\nexit $?\n', encoding="utf-8")
    command.chmod(0o755)
    return str(command), pids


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


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has the .cmd test above")
def test_the_limit_ends_the_wrapper_and_the_agent_behind_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    command, pids = posix_agent(tmp_path)
    monkeypatch.setattr(asking, "TIMEOUT_SECONDS", 5)
    started = time.monotonic()
    with pytest.raises(AskError, match="didn't answer within"):
        asking.run(CLAUDE_CODE, [command], "x")
    # Stopping the shell alone would leave the agent behind it running, and its output open
    assert time.monotonic() - started < 15
    assert wait_until_gone(int(pids.read_text(encoding="utf-8")))


@pytest.mark.skipif(sys.platform == "win32", reason="only POSIX sends SIGINT to a process this way")
def test_ctrl_c_ends_the_agent_too(tmp_path: Path) -> None:
    command, pids = posix_agent(tmp_path)

    def interrupt_when_started() -> None:
        deadline = time.monotonic() + 10
        while not pids.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        os.kill(os.getpid(), signal.SIGINT)

    sender = threading.Thread(target=interrupt_when_started, daemon=True)
    sender.start()
    with pytest.raises(KeyboardInterrupt):
        asking.run(CLAUDE_CODE, [command], "x")
    sender.join(timeout=10)
    # The agent is in a session of its own, so the terminal's SIGINT doesn't reach it
    assert wait_until_gone(int(pids.read_text(encoding="utf-8")))

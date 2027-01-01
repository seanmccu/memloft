"""Stopping a program with everything it started, so that none of it keeps running or keeps its output open."""

import os
import signal
import subprocess
import sys
import time
from contextlib import suppress

from memloft import log


def stop(process: "subprocess.Popen[bytes]") -> None:
    """Stop a program and the programs it started, such as git-remote-https or ssh, or the agent behind a .cmd file,
    which would otherwise keep running, and keep its output open."""
    if sys.platform == "win32":
        command = ["taskkill", "/F", "/T", "/PID", str(process.pid)]
        started = time.monotonic()
        done = subprocess.run(command, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log.ran(command, f"exit {done.returncode}", started)
    else:
        # The group can be gone already, if the program ended or its exit was collected just before this, and that is
        # no reason to hide why it was stopped
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    try:
        process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()

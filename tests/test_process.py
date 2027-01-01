"""Stopping a program that started others, and one that ended on its own first."""

import subprocess
import sys

from memloft.process import stop


def test_stopping_a_program_that_already_ended_raises_nothing() -> None:
    """It can end between the timeout and the stop, as when a child keeps its output open. That mustn't hide why it
    was stopped."""
    process = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    process.wait()
    stop(process)

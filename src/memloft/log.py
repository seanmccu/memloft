"""What memloft's log says, and what never gets in it. A module logs through logging.getLogger(__name__).

The log can go with a bug report, so it holds no secret and none of the text of a note. Never log what a program is
given on standard input, the values of its environment, or what it prints. Which file changed may be in it."""

import logging
import re
import shlex
import time
from collections.abc import Sequence

FORMAT = "%(asctime)s %(levelname)s %(message)s"  # the time is this computer's
# How much of a command is shown. The question to an agent has a JSON schema in it, which is longer
SHOWN = 1000

# What signs in to a host in a URL. In an HTTPS one, a user name alone can be a token
SIGN_IN = re.compile(r"(?<=://)[^/?#\s]*@")

LOGGER = logging.getLogger("memloft")  # every module's logger is below it
# Without a handler, Python prints warnings on standard error, and a hook prints nothing there
LOGGER.addHandler(logging.NullHandler())

_log = logging.getLogger(__name__)
_hidden: list[str] = []


def hide(text: str) -> None:
    """Keep a text out of the log, wherever a line or a traceback has it, such as an agent's own words: they can quote a
    note."""
    if text.strip():
        _hidden.append(text)


class Formatter(logging.Formatter):
    """Every line of the log goes through this, with its traceback. *** is in place of what may not be shown."""

    def __init__(self) -> None:
        super().__init__(FORMAT)

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for hidden in _hidden:
            text = text.replace(hidden, "***")
        return SIGN_IN.sub("***@", text)


def ran(command: Sequence[str], result: str, started: float) -> None:
    """A line for a program that was run. started is what time.monotonic() said before."""
    line = " ".join(shlex.join(command).split())
    shown = line if len(line) <= SHOWN else f"{line[:SHOWN]}..."
    _log.debug(f"ran {shown}: {result} after {time.monotonic() - started:.1f} s")

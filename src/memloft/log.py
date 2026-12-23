"""memloft's log: where its lines go, what they say, and what never gets in them. A module logs through
logging.getLogger(__name__), and only cli.py starts a RunLog: nothing else adds a handler.

Each run writes a file of its own, since hooks run side by side and logging doesn't support two processes with one file.

The log can go with a bug report, so it holds no secret and none of the text of a note. Never log what a program is
given on standard input, the values of its environment, or what it prints. Which file changed may be in it."""

import logging
import os
import re
import shlex
import time
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import TextIO

FORMAT = "%(asctime)s %(levelname)s %(message)s"  # the time is this computer's
HOOK = "hooks-run"  # what a hook's log is named after
KEEP = 10  # how many logs of each command stay, with this run's
# Hooks run after every turn, which can be 200 times a day, and nobody watches them: this is about 10 days of that
KEEP_HOOKS = 2000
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


def _is_new(record: logging.LogRecord) -> bool:
    """Whether the screen doesn't have this line already, because it was printed."""
    return not getattr(record, "printed", False)


class RunLog:
    """The log of one run, from start to close."""

    def __init__(self) -> None:
        self.started = False
        self.path: Path | None = None  # the file, once started, unless it can't be written
        self.problem = ""  # why it can't
        self._handlers: list[logging.Handler] = []

    def start(self, folder: Path, command: str, *, trace: TextIO | None = None) -> None:
        """trace is where the lines are shown too as they happen, if anywhere."""
        self.started = True
        # A log that can't be written, as on a full disk, is no reason to print anything, least of all in a hook
        logging.raiseExceptions = False
        LOGGER.setLevel(logging.DEBUG)
        if trace is not None:
            shown = logging.StreamHandler(trace)
            shown.addFilter(_is_new)
            self._add(shown)
        path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{command}-{os.getpid()}.log"
        try:
            # memloft's own folder too, if this is the first command here. Only the user may look in it
            folder.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            folder.mkdir(mode=0o700, exist_ok=True)
            _remove_old(folder, command)
            self._add(logging.FileHandler(path, encoding="utf-8", errors="backslashreplace"))
        except OSError as e:
            self.problem = f"can't write a log to {path}: {e.strerror or e}"
            return
        self.path = path

    def _add(self, handler: logging.Handler) -> None:
        handler.setFormatter(Formatter())
        LOGGER.addHandler(handler)
        self._handlers.append(handler)

    def close(self) -> None:
        for handler in self._handlers:
            LOGGER.removeHandler(handler)
            with suppress(OSError):
                handler.close()


def _remove_old(folder: Path, command: str) -> None:
    """Delete the command's logs but the newest, before the next one is made: that one can look older, after the clock
    went back. Their names start with their time, always as long, so that status isn't taken for hooks-status."""
    logs = sorted(folder.glob(f"{'?' * 15}-{command}-*.log"), reverse=True)
    for path in logs[(KEEP_HOOKS if command == HOOK else KEEP) - 1 :]:
        with suppress(OSError):  # another run was first, or on Windows, that log's run hasn't ended
            path.unlink()


def ran(command: Sequence[str], result: str, started: float) -> None:
    """A line for a program that was run. started is what time.monotonic() said before."""
    line = " ".join(shlex.join(command).split())
    shown = line if len(line) <= SHOWN else f"{line[:SHOWN]}..."
    _log.debug(f"ran {shown}: {result} after {time.monotonic() - started:.1f} s")

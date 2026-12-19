"""Shows in a terminal what memloft is doing, so that it doesn't look like it hangs: one line that changes, and that is
gone once the work is done."""

import contextlib
import os
import threading
import time
from collections.abc import Callable, Iterator
from typing import TextIO

# A command that is done sooner shows nothing
DELAY_SECONDS = 1.0
REDRAW_SECONDS = 0.2
# For a terminal that doesn't say how wide it is
WIDTH = 80

# Told what is done next: one of these steps, or another
Step = Callable[[str], None]
CHECKING = "checking that the memory repo is private"
CLONING = "cloning the memory repo"
FETCHING = "fetching the memory repo"
PUSHING = "pushing to the memory repo"


class Progress:
    """The line, for one command. Its time counts from when this is made.

    The line is only there inside show(). Whoever prints in there does that inside hidden(), or the two mix."""

    def __init__(self, terminal: TextIO | None) -> None:
        """Without a terminal, it shows nothing."""
        self._terminal = terminal
        self._start = time.monotonic()
        self._step = ""
        self._drawn = ""
        # One thread keeps the time going while another works and prints. hidden() can be used inside hidden().
        self._lock = threading.RLock()

    @contextlib.contextmanager
    def show(self, step: str) -> Iterator[None]:
        """Show the line until the work inside is done, starting with this step."""
        if self._terminal is None:
            yield
            return
        done = threading.Event()
        clock = threading.Thread(target=self._keep_drawing, args=(done,), daemon=True)
        self.step(step)
        clock.start()
        try:
            yield
        finally:
            done.set()
            clock.join()
            self._draw("")

    def step(self, step: str) -> None:
        """Say what is done from now on."""
        with self._lock:
            self._step = step
            if self._seconds() >= DELAY_SECONDS:
                self._draw(self._line())

    @contextlib.contextmanager
    def hidden(self) -> Iterator[None]:
        """Take the line away while something else is printed."""
        with self._lock:
            self._draw("")
            yield

    def _keep_drawing(self, done: threading.Event) -> None:
        wait = DELAY_SECONDS - self._seconds()
        while not done.wait(max(wait, 0)):
            with self._lock:
                self._draw(self._line())
            wait = REDRAW_SECONDS

    def _seconds(self) -> float:
        return time.monotonic() - self._start

    def _line(self) -> str:
        return f"memloft: {self._step}... {duration(self._seconds())}"

    def _draw(self, line: str) -> None:
        if self._terminal is None:
            return
        # A line that fills the last column can wrap, and then the next one doesn't cover it
        line = line[: _width(self._terminal) - 1]
        if line == self._drawn:
            return
        # Spaces cover what is left of a longer line. Not every Windows console knows the code that clears one.
        blank = " " * (len(self._drawn) - len(line))
        with contextlib.suppress(OSError):  # a terminal that is gone is no reason to stop the work
            self._terminal.write(f"\r{line}{blank}" if line else f"\r{blank}\r")
            self._terminal.flush()
        self._drawn = line


def duration(seconds: float) -> str:
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m {rest}s" if minutes else f"{rest}s"


def _width(terminal: TextIO) -> int:
    try:
        return os.get_terminal_size(terminal.fileno()).columns or WIDTH
    except OSError:
        return WIDTH

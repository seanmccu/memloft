import re
import threading

import pytest
from conftest import Terminal

from memloft import progress
from memloft.progress import Progress, duration


@pytest.fixture
def at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress, "DELAY_SECONDS", 0)


class Watched(Terminal):
    """A terminal that says when something was written to it."""

    def __init__(self) -> None:
        super().__init__()
        self.written = threading.Event()

    def write(self, text: str) -> int:
        count = super().write(text)
        self.written.set()
        return count


def test_work_that_is_done_soon_shows_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress, "DELAY_SECONDS", 3600)
    terminal = Terminal()
    line = Progress(terminal)
    with line.show("fetching"):
        line.step("pushing")
    assert terminal.getvalue() == ""


def test_a_step_that_takes_long_appears_by_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress, "DELAY_SECONDS", 0.05)
    terminal = Watched()
    with Progress(terminal).show("fetching"):
        assert terminal.written.wait(10)
        assert re.fullmatch(r"memloft: fetching\.\.\. \d+s", terminal.screen())
    assert terminal.screen() == ""


def test_the_time_goes_on_during_one_step(at_once: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress, "REDRAW_SECONDS", 0.01)
    terminal = Watched()
    line = Progress(terminal)
    with line.show("fetching"):
        with line.hidden():
            terminal.written.clear()
            line._start -= 72
        assert terminal.written.wait(10)
        with line.hidden():
            pass
    assert re.search(r"\rmemloft: fetching\.\.\. 1m \d+s", terminal.getvalue())


def test_a_shorter_step_covers_a_longer_one_and_nothing_stays(at_once: None) -> None:
    terminal = Terminal()
    line = Progress(terminal)
    with line.show("looking for an earlier consolidation"):
        line.step("merging")
        assert re.fullmatch(r"memloft: merging\.\.\. \d+s", terminal.screen())
    assert terminal.steps() == ["looking for an earlier consolidation", "merging"]
    assert terminal.screen() == ""


def test_it_is_gone_after_an_error_too(at_once: None) -> None:
    terminal = Terminal()
    with pytest.raises(KeyboardInterrupt), Progress(terminal).show("fetching"):
        raise KeyboardInterrupt
    assert terminal.steps() == ["fetching"]
    assert terminal.screen() == ""


def test_what_is_printed_while_it_is_hidden_gets_a_line_of_its_own(at_once: None) -> None:
    terminal = Terminal()
    line = Progress(terminal)
    with line.show("a long first step"):
        with line.hidden():
            print("news", file=terminal)
        line.step("next")
        assert re.fullmatch(r"news\nmemloft: next\.\.\. \d+s", terminal.screen())


def test_a_line_never_wraps(at_once: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(progress, "_width", lambda _: 20)
    terminal = Terminal()
    with Progress(terminal).show("fetching the memory repo"):
        assert terminal.screen() == "memloft: fetching t"


def test_a_terminal_that_is_gone_doesnt_stop_the_work(at_once: None) -> None:
    class Gone(Terminal):
        def write(self, text: str) -> int:
            raise OSError("gone")

    line = Progress(Gone())
    with line.show("fetching"):
        line.step("pushing")


@pytest.mark.parametrize(("seconds", "shown"), [(0.9, "0s"), (59.9, "59s"), (60, "1m 0s"), (754, "12m 34s")])
def test_the_time(seconds: float, shown: str) -> None:
    assert duration(seconds) == shown

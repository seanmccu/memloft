import subprocess
import sys
import threading
from pathlib import Path

from memloft.lock import hold


def test_a_second_one_waits_for_the_first(tmp_path: Path) -> None:
    order: list[str] = []
    waiting = threading.Event()

    def second() -> None:
        with hold(tmp_path / "lock", waiting.set):
            order.append("second")

    thread = threading.Thread(target=second)
    with hold(tmp_path / "lock"):
        thread.start()
        assert waiting.wait(10)
        order.append("first")
    thread.join(10)
    assert order == ["first", "second"]


def test_it_is_free_again_after_an_error_and_after_a_crash(tmp_path: Path) -> None:
    def fail() -> None:
        raise AssertionError("still locked")

    path = tmp_path / "lock"
    try:
        with hold(path):
            raise KeyError
    except KeyError:
        pass
    crash = "import os, pathlib, sys; from memloft.lock import hold\nwith hold(pathlib.Path(sys.argv[1])): os._exit(9)"
    assert subprocess.run([sys.executable, "-c", crash, str(path)]).returncode == 9
    with hold(path, fail):
        pass

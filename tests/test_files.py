import sys
from pathlib import Path

import pytest

from memloft.files import any_length


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows limits a path's length")
@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (r"C:\Users\you", r"\\?\C:\Users\you"),
        ("C:/Users/you/../me", r"\\?\C:\Users\me"),
        (r"\\server\share\you", r"\\?\UNC\server\share\you"),
        (r"\\?\C:\Users\you", r"\\?\C:\Users\you"),
    ],
)
def test_any_length_on_windows(path: str, expected: str) -> None:
    assert str(any_length(Path(path))) == expected


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has a form of its own for long paths")
def test_any_length_elsewhere_is_the_same_path() -> None:
    assert any_length(Path("/home/you")) == Path("/home/you")

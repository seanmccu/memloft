import pytest

from app import greet
from app.cli import main


def test_greets_by_name() -> None:
    assert greet(" Ada ") == "Hello, Ada!"


def test_an_empty_name_is_refused() -> None:
    with pytest.raises(ValueError):
        greet("  ")


def test_the_command_prints_the_greeting(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["Ada"]) == 0
    assert capsys.readouterr().out == "Hello, Ada!\n"

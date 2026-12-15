import json
from importlib.metadata import version
from pathlib import Path

import pytest

from memloft import __version__
from memloft.cli import main


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty home folder, with none of this machine's own memloft settings."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("MEMLOFT_REPO_URL", raising=False)
    monkeypatch.delenv("MEMLOFT_CHECKOUTS_FOLDERS", raising=False)
    return tmp_path


def write_config(home: Path, text: str) -> Path:
    path = home / ".memloft" / "config.toml"
    path.parent.mkdir()
    path.write_text(text, encoding="utf-8")
    return path


def test_the_version_is_the_installed_packages() -> None:
    assert __version__ == version("memloft")


def test_version_prints_the_name_and_version(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out == f"memloft {__version__}\n"


def test_help_says_what_memloft_is(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--help"])
    assert stop.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("usage: memloft")
    assert "Claude Code" in out


def test_no_arguments_prints_the_help(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 0
    assert capsys.readouterr().out.startswith("usage: memloft")


def test_an_unknown_option_is_refused(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as stop:
        main(["--no-such-option"])
    assert stop.value.code == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_config_shows_each_value_and_where_it_came_from(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = write_config(home, '[checkouts]\nfolders = ["~/git", "~/work"]\n')
    monkeypatch.setenv("MEMLOFT_REPO_URL", "git@example.com:you/memories.git")
    assert main(["config"]) == 0
    assert capsys.readouterr().out == (
        f"Settings file: {path}\n"
        "\n"
        "repo.url           git@example.com:you/memories.git  MEMLOFT_REPO_URL\n"
        "checkouts.folders  ~/git, ~/work                     file\n"
    )


def test_config_without_a_settings_file_says_where_it_looked(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config"]) == 0
    out = capsys.readouterr().out
    assert f"Settings file: none ({home / '.memloft' / 'config.toml'} doesn't exist)" in out
    assert "repo.url           (none)  default" in out


def test_config_json(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_config(home, '[checkouts]\nfolders = ["~/café"]\n')
    assert main(["config", "--json"]) == 0
    out = capsys.readouterr().out
    assert out.isascii()  # so it is UTF-8 whatever encoding the terminal or pipe uses
    assert json.loads(out) == {
        "file": str(path),
        "settings": [
            {"key": "repo.url", "value": None, "source": "default"},
            {"key": "checkouts.folders", "value": ["~/café"], "source": "file"},
        ],
    }


def test_the_config_option_works_before_and_after_the_command(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    other = home / "other.toml"
    other.write_text("", encoding="utf-8")
    for argv in (["--config", str(other), "config", "--json"], ["config", "--json", "--config", str(other)]):
        assert main(argv) == 0
        assert json.loads(capsys.readouterr().out)["file"] == str(other)


def test_an_error_goes_to_stderr_and_exits_with_1(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_config(home, "[repo]\nurl = 1\n")
    assert main(["config", "--json"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert err == f"memloft: error: {path}: repo.url must be text, in quotes\n"


def test_a_warning_goes_to_stderr_and_memloft_carries_on(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = write_config(home, '[repo]\nulr = "x"\n')
    assert main(["config", "--json"]) == 0
    out, err = capsys.readouterr()
    assert json.loads(out)["file"] == str(path)
    assert err == f"memloft: warning: {path}: repo.ulr isn't a setting memloft knows\n"

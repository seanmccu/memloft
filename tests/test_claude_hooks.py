import json
import os
import shlex
from pathlib import Path
from typing import Any

import pytest

from memloft.agents import CLAUDE_CODE
from memloft.claude_hooks import HooksError, command, install, installed, remove

RUN = "memloft hooks run"
# A user's own settings, with hooks on an event memloft uses too
THEIRS: dict[str, Any] = {
    "model": "opus",
    "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "say done"}]}],
        "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "check"}]}],
        "SessionEnd": [],
    },
    "permissions": {"allow": ["Bash(ls:*)", "é"]},
}


@pytest.fixture
def file(tmp_path: Path) -> Path:
    return tmp_path / ".claude" / "settings.json"


def write(file: Path, doc: Any, **layout: Any) -> bytes:
    file.parent.mkdir(exist_ok=True)
    file.write_bytes((json.dumps(doc, ensure_ascii=False, **({"indent": 2} | layout)) + "\n").encode())
    return file.read_bytes()


def test_no_hook_runs_when_a_message_is_sent(file: Path) -> None:
    install(file, RUN)
    assert set(json.loads(file.read_bytes())["hooks"]) == {"SessionStart", "Stop"}


def test_remove_takes_out_an_older_memlofts_hook_on_every_message(file: Path) -> None:
    write(file, {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": RUN, "timeout": 30}]}]}})
    assert set(installed(file)) == {"SessionStart", "Stop"}
    assert remove(file)
    assert json.loads(file.read_bytes()) == {}


def test_install_adds_a_hook_for_each_event_and_changes_nothing_else(file: Path) -> None:
    write(file, THEIRS)
    assert install(file, RUN)
    doc = json.loads(file.read_bytes())
    for event, timeout in CLAUDE_CODE.hooks.items():
        ours = {"hooks": [{"type": "command", "command": RUN, "timeout": timeout}]}
        assert doc["hooks"].pop(event) == [*THEIRS["hooks"].get(event, []), ours]
    others = {event: groups for event, groups in THEIRS["hooks"].items() if event not in CLAUDE_CODE.hooks}
    assert doc == {**THEIRS, "hooks": others}


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
@pytest.mark.parametrize("indent", [2, 4, "\t"])
@pytest.mark.parametrize("start", [b"", b"\xef\xbb\xbf"])
def test_remove_gives_back_the_same_bytes(file: Path, newline: str, indent: int | str, start: bytes) -> None:
    before = start + write(file, THEIRS, indent=indent).replace(b"\n", newline.encode())
    file.write_bytes(before)
    assert install(file, RUN)
    assert remove(file)
    assert file.read_bytes() == before


def test_installing_twice_changes_nothing(file: Path) -> None:
    assert install(file, RUN)
    doc = json.loads(file.read_bytes())
    doc["hooks"]["Stop"][0]["hooks"][0]["timeout"] = 5  # the user's own choice
    before = write(file, doc, indent=None)
    assert not install(file, RUN)
    assert file.read_bytes() == before


def test_installing_with_another_settings_file_replaces_the_hooks(file: Path) -> None:
    install(file, RUN)
    assert install(file, f"{RUN} --config /other.toml")
    hooks = json.loads(file.read_bytes())["hooks"]
    assert [h["command"] for groups in hooks.values() for g in groups for h in g["hooks"]] == [
        f"{RUN} --config /other.toml"
    ] * len(CLAUDE_CODE.hooks)


def test_remove_leaves_a_hook_in_the_same_group_and_finds_every_spelling(file: Path) -> None:
    own = ["memloft hooks run", '"C:/bin/memloft.exe" --config "a b.toml" hooks run', "/bin/memloft hooks run --quiet"]
    others = ["say memloft", "memloft sync"]
    handlers = [{"type": "command", "command": text} for text in own + others]
    write(file, {"hooks": {"Stop": [{"hooks": handlers}], "PostToolUse": [{"hooks": handlers[:1]}]}})
    assert remove(file)
    assert json.loads(file.read_bytes()) == {"hooks": {"Stop": [{"hooks": handlers[3:]}]}}


def test_remove_without_hooks_changes_nothing(file: Path) -> None:
    assert not remove(file)
    assert not file.exists()
    before = write(file, THEIRS, indent=None)
    assert not remove(file)
    assert file.read_bytes() == before


def test_installed_says_which_hooks_are_there(file: Path) -> None:
    assert set(installed(file).values()) == {False}
    install(file, RUN)
    assert installed(file) == dict.fromkeys(CLAUDE_CODE.hooks, True)
    doc = json.loads(file.read_bytes())
    del doc["hooks"]["Stop"]
    write(file, doc)
    assert installed(file) == {"SessionStart": True, "Stop": False}


@pytest.mark.parametrize("text", ["{", "", "[]", '{"hooks": []}', '{"hooks": {"Stop": {}}}', '{"a": "\xff"}'])
def test_a_file_memloft_cant_read_stays_as_it_is(file: Path, text: str) -> None:
    file.parent.mkdir()
    file.write_bytes(text.encode("latin-1"))
    for change in (lambda: install(file, RUN), lambda: remove(file), lambda: installed(file)):
        with pytest.raises(HooksError, match="settings.json"):
            change()
    assert file.read_bytes() == text.encode("latin-1")


def test_a_settings_file_that_is_a_link_stays_one(file: Path, tmp_path: Path) -> None:
    real = tmp_path / "dotfiles.json"
    real.write_text("{}")
    file.parent.mkdir()
    try:
        file.symlink_to(real)
    except OSError:
        pytest.skip("this Windows user can't make links")
    assert install(file, RUN)
    assert file.is_symlink()
    assert RUN in real.read_text()


def test_the_command_names_the_settings_file_by_its_full_path() -> None:
    assert command(None) == RUN
    path = Path(os.path.abspath("my settings.toml"))
    words = shlex.split(command(Path("my settings.toml")))
    assert words[:4] == ["memloft", "hooks", "run", "--config"]
    assert [Path(word) for word in words[4:]] == [path]


@pytest.mark.skipif(os.name != "nt", reason="PowerShell and Git Bash are what Windows has")
def test_on_windows_the_command_means_the_same_in_both_shells() -> None:
    assert command(Path("C:\\a b\\$x.toml")) == f"{RUN} --config 'C:/a b/$x.toml'"
    assert command(Path("C:\\it's\\x.toml")) == f'{RUN} --config "C:/it\'s/x.toml"'

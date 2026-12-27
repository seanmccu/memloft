"""Whole syncs of Copilot CLI's files, and of the skills it shares with other agents, between two machines."""

import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import URL, Machine
from test_machine_sync import last_message
from test_skills import contents, link, put

from memloft import files, machine_sync
from memloft.git import GitError
from memloft.machine_sync import MARK, File
from memloft.notes import LINK
from memloft.skills import MORE_FILES
from memloft.versions import conflict_name
from memloft.working_copy import git

FILES = {
    ".copilot/copilot-instructions.md": b"be brief\n",
    ".copilot/instructions/style.instructions.md": b"use tabs\n",
    ".copilot/instructions/code/python.instructions.md": b"use types\n",
    ".copilot/skills/release/SKILL.md": b"tag it\n",
    ".agents/skills/release/SKILL.md": b"tag it twice\n",
}


@pytest.fixture
def machines(first: Machine, second: Machine) -> tuple[Machine, Machine]:
    """Two machines that use Copilot CLI and have it on."""
    one, two = first, second
    for machine in (one, two):
        (machine.home.user / ".copilot").mkdir()
        machine.scope = replace(machine.scope, agents=("claude-code", "copilot-cli"))
    return one, two


def write(machine: Machine, files: dict[str, bytes]) -> None:
    for name, text in files.items():
        put(machine.home.user, name, text)


def found(machine: Machine) -> dict[str, bytes]:
    """The files of Copilot CLI, and the shared ones, without memloft's marks."""
    return {
        name: text
        for name, text in contents(machine.home.user).items()
        if name.startswith((".copilot/", ".agents/")) and not name.endswith(MARK)
    }


def stored(machine: Machine) -> set[str]:
    copy = machine_sync.open_repo(machine.home, URL)
    copy.pull()
    return set(git(copy.path, "ls-files").split())


def test_they_reach_the_other_machine_and_so_do_changes_and_deletions(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, FILES)
    put(first.home.user, ".copilot/config.json", b"{}")
    put(first.home.claude, "skills/release/SKILL.md", b"Claude Code's\n")
    assert {str(change.file) for change in first.state().waiting} == {
        *(f"~/{name}" for name in FILES),
        "~/.claude/skills/release/SKILL.md",
    }
    first.sync()
    assert last_message(first) == "Sync copilot-instructions.md, 2 instructions files and 3 skills"
    arrived = second.sync().changes
    assert {str(change.file) for change in arrived} >= {f"~/{name}" for name in FILES}
    assert found(second) == FILES
    assert (second.home.claude / "skills/release/SKILL.md").read_bytes() == b"Claude Code's\n"

    changed = FILES | {".copilot/copilot-instructions.md": b"be kind\n", ".agents/skills/release/SKILL.md": b"ask\n"}
    del changed[".copilot/skills/release/SKILL.md"], changed[".copilot/instructions/style.instructions.md"]
    write(second, changed)
    (second.home.user / ".copilot/skills/release/SKILL.md").unlink()
    (second.home.user / ".copilot/instructions/style.instructions.md").unlink()
    second.sync()
    first.sync()
    assert found(first) == changed | {".copilot/config.json": b"{}"}
    assert found(second) == changed


def test_a_new_folder_in_the_memory_repo_comes_with_its_gitattributes(machines: tuple[Machine, Machine]) -> None:
    first, _ = machines
    assert not any(name.startswith(("copilot-cli/", "shared/")) for name in stored(first))
    write(first, FILES)
    first.sync()
    copy = machine_sync.open_repo(first.home, URL)
    added = set(git(copy.path, "show", "--name-only", "--format=", "HEAD").split())
    assert added == {
        "shared/.gitattributes",
        "shared/home/skills/release/SKILL.md",
        "copilot-cli/.gitattributes",
        "copilot-cli/home/copilot-instructions.md",
        "copilot-cli/home/instructions/code/python.instructions.md",
        "copilot-cli/home/instructions/style.instructions.md",
        "copilot-cli/home/skills/release/SKILL.md",
    }


def test_a_conflict_keeps_both_versions_where_copilot_cli_doesnt_load_the_second(
    machines: tuple[Machine, Machine],
) -> None:
    first, second = machines
    write(first, FILES)
    first.sync()
    second.sync()
    name = ".copilot/instructions/style.instructions.md"
    write(first, {name: b"use spaces\n"})
    write(second, {name: b"use both\n"})
    first.sync()
    conflict = File(None, "instructions/style.instructions.md", "~/.copilot")
    assert second.sync().conflicts == second.state().conflicts == (conflict,)
    other = conflict_name("style.instructions.md", b"use both\n")
    assert other.startswith("style.instructions.conflict-")  # Copilot CLI loads only *.instructions.md
    assert first.sync().conflicts == (conflict,)
    for machine in machines:
        assert found(machine)[name] == b"use spaces\n"
        assert found(machine)[f".copilot/instructions/{other}"] == b"use both\n"


def test_nothing_is_synced_or_made_until_it_is_on_and_used_here(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, FILES)
    on, first.scope = first.scope, replace(first.scope, agents=("claude-code",))
    first.sync()
    assert not any(name.startswith(("copilot-cli/", "shared/")) for name in stored(first))
    assert found(first) == FILES and not list(first.home.user.glob(f"*/{MARK}"))

    first.scope = on
    first.sync()
    (second.home.user / ".copilot").rmdir()
    for _ in range(2):
        assert (second.state().waiting, second.look_ahead().edits, second.sync().changes) == ((), (), ())
    assert not (second.home.user / ".copilot").exists() and not (second.home.user / ".agents").exists()
    (second.home.user / ".copilot").mkdir()
    second.sync()
    assert found(second) == FILES


def test_the_users_instructions_stay_if_they_arent_to_be_synced(machines: tuple[Machine, Machine]) -> None:
    first, _ = machines
    write(first, FILES)
    first.scope = replace(first.scope, instructions=False)
    first.sync()
    assert not any(name.startswith(("copilot-cli/", "shared/")) for name in stored(first))


def remove_all(machine: Machine) -> None:
    for folder in (".copilot", ".agents"):
        shutil.rmtree(machine.home.user / folder)


def test_a_folder_that_was_made_again_gets_its_files_back(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, FILES)
    first.sync()
    second.sync()
    remove_all(second)
    put(second.home.user, ".copilot/config.json", b"{}")  # Copilot CLI starts over
    write(second, {".copilot/copilot-instructions.md": b"written since\n"})
    put(second.home.user, ".agents/skills/new/SKILL.md", b"new\n")

    assert not any(edit.after is None for edit in second.look_ahead().edits)
    report = second.sync()
    assert [str(file) for file in report.conflicts] == ["~/.copilot/copilot-instructions.md"]
    kept = conflict_name("copilot-instructions.md", b"written since\n")
    expected = FILES | {f".copilot/{kept}": b"written since\n", ".agents/skills/new/SKILL.md": b"new\n"}
    assert found(second) == expected | {".copilot/config.json": b"{}"}
    first.sync()
    assert found(first) == expected

    # From here on, deleting a file is the user's choice again
    (second.home.user / ".copilot/skills/release/SKILL.md").unlink()
    second.sync()
    first.sync()
    assert ".copilot/skills/release/SKILL.md" not in found(first)


def test_a_folder_that_was_made_again_loses_nothing_if_the_sync_is_cut_off_or_the_push_fails(
    machines: tuple[Machine, Machine], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = machines
    write(first, FILES)
    first.sync()
    second.sync()
    remove_all(second)
    put(second.home.user, ".copilot/skills/new/SKILL.md", b"new\n")
    replace_file = files.replace

    def cut_off(path: Path, content: bytes) -> None:
        if path.name == "style.instructions.md":
            raise OSError("the disk is full")
        replace_file(path, content)

    with monkeypatch.context() as m:
        m.setattr(files, "replace", cut_off)
        with pytest.raises(OSError, match="the disk is full"):
            second.sync()
    assert not (second.home.user / ".copilot" / MARK).exists()
    with pytest.raises(GitError, match="it is public"):
        second.sync(lambda _: "it is public")
    second.sync()
    first.sync()
    assert found(first) == found(second) == FILES | {".copilot/skills/new/SKILL.md": b"new\n"}


def test_a_mark_that_cant_be_left_doesnt_fail_the_sync(
    machines: tuple[Machine, Machine], monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = machines
    write(first, FILES)
    replace_file = files.replace

    def refuse_the_mark(path: Path, content: bytes) -> None:
        if path.name == MARK:
            raise PermissionError("read-only")
        replace_file(path, content)

    with monkeypatch.context() as m:
        m.setattr(files, "replace", refuse_the_mark)
        assert len(first.sync().changes) == len(FILES)
        assert first.sync().changes == ()
    second.sync()
    assert found(second) == FILES


def test_what_cant_be_synced_is_named_with_its_folder(machines: tuple[Machine, Machine], tmp_path: Path) -> None:
    first, _ = machines
    put(first.home.user, ".agents/skills/deploy/SKILL.md", b"run it\n")
    put(first.home.user, ".agents/skills/deploy/run.sh", b"true\n")
    (tmp_path / "dotfiles").mkdir()
    link(first.home.user / ".copilot" / "instructions", tmp_path / "dotfiles")
    left_out = {
        File(None, "skills/deploy", "~/.agents"): MORE_FILES,
        File(None, "instructions", "~/.copilot"): LINK,
    }
    assert first.state().left_out == first.sync().left_out == left_out

"""This repo's own agent skills have their pointers, and the check finds each way they can be wrong."""

from pathlib import Path

import pytest
from check_skills import ROOT, fix_pointers, skill_problems

SKILL = "---\nname: do-it\ndescription: Do it. Use when asked.\n---\n\n# Steps\n\n1. Do it.\n"
REAL = ".agents/skills/do-it/SKILL.md"
POINTER = ".claude/skills/do-it/SKILL.md"


def test_this_repos_skills_match_their_pointers() -> None:
    assert skill_problems(ROOT) == []


def test_a_repo_without_skills_passes(tmp_path: Path) -> None:
    assert skill_problems(tmp_path) == []
    assert fix_pointers(tmp_path) == []


def test_fix_writes_a_pointer_that_passes(tmp_path: Path) -> None:
    pointer = _skill(tmp_path)
    assert pointer.read_bytes().decode() == (
        "---\nname: do-it\ndescription: Do it. Use when asked.\n---\n\n"
        "Read `.agents/skills/do-it/SKILL.md` from the top of the repo and follow it.\n"
        "Links in that file are relative to its own folder.\n"
    )
    assert skill_problems(tmp_path) == []
    assert fix_pointers(tmp_path) == []


def test_a_pointer_with_windows_line_endings_passes(tmp_path: Path) -> None:
    pointer = _skill(tmp_path)
    pointer.write_bytes(pointer.read_bytes().replace(b"\n", b"\r\n"))
    assert skill_problems(tmp_path) == []
    assert fix_pointers(tmp_path) == []


def test_a_skill_needs_a_pointer(tmp_path: Path) -> None:
    _skill(tmp_path).unlink()
    [problem] = skill_problems(tmp_path)
    assert f"{POINTER}: the pointer to {REAL} is missing" in problem
    assert fix_pointers(tmp_path) == [POINTER]
    assert skill_problems(tmp_path) == []


def test_a_pointer_needs_a_skill(tmp_path: Path) -> None:
    pointer = _skill(tmp_path)
    (tmp_path / REAL).unlink()
    (tmp_path / REAL).parent.rmdir()
    [problem] = skill_problems(tmp_path)
    assert "there is no skill .agents/skills/do-it" in problem
    assert fix_pointers(tmp_path) == []
    assert pointer.exists()


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("name: do-it", "name: other", "its name isn't the one in"),
        ("description: Do it.", "description: Do that.", "its description isn't the one in"),
        ("Use when asked.", "Use when asked.\n  Or not.", "its description isn't the one in"),
        ("and follow it.", "and follow it. Or don't.", "its text isn't the fixed one"),
        ("---\nname", "name", "has no settings"),
    ],
)
def test_a_pointer_that_differs_fails_until_fix_writes_it(tmp_path: Path, old: str, new: str, expected: str) -> None:
    pointer = _skill(tmp_path)
    good = pointer.read_text(encoding="utf-8")
    pointer.write_text(good.replace(old, new), encoding="utf-8")
    [problem] = skill_problems(tmp_path)
    assert expected in problem
    assert fix_pointers(tmp_path) == [POINTER]
    assert pointer.read_text(encoding="utf-8") == good


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (SKILL.replace("name: do-it", "name: other"), "its name has to be its folder's, do-it"),
        (SKILL.replace("name: do-it\n", ""), "has no name"),
        (SKILL.replace(" Do it. Use when asked.", ""), "has no description"),
        ("# Steps\n", "doesn't start with its settings"),
    ],
)
def test_a_skill_that_is_wrong_itself_fails_and_gets_no_pointer(tmp_path: Path, content: str, expected: str) -> None:
    pointer = _skill(tmp_path, content)
    assert expected in skill_problems(tmp_path)[0]
    assert not pointer.exists()


def test_a_pointers_own_settings_are_allowed_and_kept(tmp_path: Path) -> None:
    pointer = _skill(tmp_path)
    own = pointer.read_text(encoding="utf-8").replace("asked.\n---", "asked.\ndisable-model-invocation: true\n---")
    pointer.write_text(own, encoding="utf-8")
    assert skill_problems(tmp_path) == []
    assert fix_pointers(tmp_path) == []
    (tmp_path / REAL).write_text(SKILL.replace("Do it. Use", "Do it all. Use"), encoding="utf-8")
    assert len(skill_problems(tmp_path)) == 1
    assert fix_pointers(tmp_path) == [POINTER]
    assert pointer.read_text(encoding="utf-8") == own.replace("Do it.", "Do it all.")


def _skill(root: Path, content: str = SKILL) -> Path:
    """Writes a skill, and its pointer as --fix does. Returns the pointer."""
    real = root / REAL
    real.parent.mkdir(parents=True)
    real.write_text(content, encoding="utf-8")
    fix_pointers(root)
    return root / POINTER

import pytest

from memloft.agents import Folder
from memloft.allowlist import allowed


@pytest.mark.parametrize(
    "path",
    [
        "projects/C--Users-you-git-app/memory/build-steps.md",
        "CLAUDE.md",
        "CLAUDE.conflict-1f0c5a7e9b21.md",
        "skills/release/SKILL.md",
        "skills/release/SKILL.conflict-1f0c5a7e9b21.md",
        "rules/style.md",
        "rules/style.conflict-1f0c5a7e9b21.md",
        "rules/code/python/style.md",
        "rules/memory.md",
        "rules/code/MEMORY.md",
    ],
)
def test_what_is_synced_is_allowed(path: str) -> None:
    assert allowed(path)


@pytest.mark.parametrize(
    "path",
    [
        ".credentials.json",
        "settings.json",
        "settings.local.json",
        "projects/app/settings.json",
        "CLAUDE.local.md",
        "CLAUDE.conflict-notes.md",
        "deeper/CLAUDE.md",
        "skills/SKILL.md",
        "skills/release/notes.md",
        "skills/release/scripts/run.sh",
        "skills/synced/release/SKILL.md",
        "rules",
        "rules/notes.txt",
        "rules/style.MD",  # Claude Code doesn't load it either
        "rules/../CLAUDE.md",
        "deeper/rules/style.md",
        "projects/CLAUDE.md",
        "history.jsonl",
        "projects/app/0a1b2c.jsonl",
        "projects/app/notes.md",
        "projects/app/memory/MEMORY.md",
        "projects/app/memory/memory.md",  # the index too, where upper and lower case are the same
        "projects/app/memory/notes.txt",
        "projects/app/memory/deeper/note.md",
        "projects/../memory/note.md",
        "something-new/app/memory/note.md",
        "",
    ],
)
def test_everything_else_is_not(path: str) -> None:
    assert not allowed(path)


def test_each_folder_has_an_allowlist_of_its_own() -> None:
    other = Folder("other", ".other", ("OTHER.md", "projects/*.md"))
    assert allowed("OTHER.md", other)
    assert not allowed("OTHER.md")
    assert not allowed("CLAUDE.md", other)
    assert allowed("projects/MEMORY.md", other)  # only Claude Code makes an index of that name

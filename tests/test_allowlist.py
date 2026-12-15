import pytest

from memloft.allowlist import allowed


@pytest.mark.parametrize(
    "path",
    [
        "projects/C--Users-you-git-app/memory/build-steps.md",
        "settings.json",
        "CLAUDE.md",
        "CLAUDE.conflict-1f0c5a7e9b21.md",
    ],
)
def test_what_is_synced_is_allowed(path: str) -> None:
    assert allowed(path)


@pytest.mark.parametrize(
    "path",
    [
        ".credentials.json",
        "CLAUDE.local.md",
        "CLAUDE.conflict-notes.md",
        "deeper/CLAUDE.md",
        "projects/CLAUDE.md",
        "settings.local.json",
        "projects/app/settings.json",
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

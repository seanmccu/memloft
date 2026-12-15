import pytest

from memloft.allowlist import allowed


def test_a_note_in_a_projects_memory_is_allowed() -> None:
    assert allowed("projects/C--Users-you-git-app/memory/build-steps.md")


@pytest.mark.parametrize(
    "path",
    [
        ".credentials.json",
        "CLAUDE.md",
        "settings.json",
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

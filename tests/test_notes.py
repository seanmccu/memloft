from pathlib import Path

import pytest

from memloft.notes import gather, look_alikes, with_claude_md


def write(projects: Path, folder: str, name: str, data: bytes) -> None:
    path = projects / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_only_notes_are_gathered_with_linux_line_endings(tmp_path: Path) -> None:
    write(tmp_path, "app", "memory/build.md", b"line\r\nline\n\xff")
    write(tmp_path, "app", "memory/MEMORY.md", b"index")
    write(tmp_path, "app", "memory/other.json", b"{}")
    write(tmp_path, "app", "memory/sub/deep.md", b"deep")
    write(tmp_path, "app", "session.jsonl", b"{}")
    write(tmp_path, "unplaced", "memory/private.md", b"stays here")
    notes = gather(tmp_path, {"github.com/you/app": ["app"], "github.com/you/new": ["no-memory-yet"]})
    assert notes.files == {"claude-code/repos/github.com/you/app/memory/build.md": b"line\nline\n\xff"}
    assert (notes.projects, notes.conflicts, notes.left_out) == (1, (), {})


def test_two_checkouts_share_one_project(tmp_path: Path) -> None:
    write(tmp_path, "app", "memory/same.md", b"same\r\n")
    write(tmp_path, "app2", "memory/same.md", b"same\n")
    write(tmp_path, "app", "memory/differs.md", b"one")
    write(tmp_path, "app2", "memory/differs.md", b"two")
    write(tmp_path, "app2", "memory/only.md", b"only")
    notes = gather(tmp_path, {"host/app": ["app", "app2"]})
    assert notes.files == {
        "claude-code/repos/host/app/memory/same.md": b"same\n",
        "claude-code/repos/host/app/memory/only.md": b"only",
    }
    assert notes.conflicts == ("claude-code/repos/host/app/memory/differs.md",)


def test_a_link_is_not_followed(tmp_path: Path) -> None:
    write(tmp_path, "app", "memory/build.md", b"build")
    (tmp_path / "credentials").write_bytes(b"secret")
    try:
        (tmp_path / "app/memory/link.md").symlink_to(tmp_path / "credentials")
    except OSError:
        pytest.skip("this user can't make symbolic links")
    notes = gather(tmp_path, {"host/app": ["app"]})
    assert list(notes.files) == ["claude-code/repos/host/app/memory/build.md"]
    assert notes.left_out == {"claude-code/repos/host/app/memory/link.md": "not a regular file"}


def test_names_that_look_alike_in_two_checkouts_are_left_out(tmp_path: Path) -> None:
    write(tmp_path, "app", "memory/Build.md", b"one")
    write(tmp_path, "app2", "memory/build.md", b"two")
    notes = gather(tmp_path, {"host/app": ["app", "app2"], "host/other": ["app2"]})
    assert notes.files == {"claude-code/repos/host/other/memory/build.md": b"two"}
    assert len(notes.left_out) == 2 and notes.conflicts == ()


def test_claude_md_is_added_and_nothing_else_in_the_folder(tmp_path: Path) -> None:
    write(tmp_path, "projects/app", "memory/build.md", b"build")
    for name in ("CLAUDE.md", "CLAUDE.conflict-1f0c5a7e9b21.md", "settings.json", ".credentials.json", "mine.md"):
        write(tmp_path, ".", name, name.encode())
    notes = with_claude_md(gather(tmp_path / "projects", {"host/app": ["app"]}), tmp_path)
    assert notes.files == {
        "claude-code/repos/host/app/memory/build.md": b"build",
        "claude-code/home/CLAUDE.md": b"CLAUDE.md",
        "claude-code/home/CLAUDE.conflict-1f0c5a7e9b21.md": b"CLAUDE.conflict-1f0c5a7e9b21.md",
    }
    assert (notes.count, notes.projects, notes.has_claude_md) == (1, 1, True)


def test_without_a_claude_md_there_is_none_to_add(tmp_path: Path) -> None:
    notes = gather(tmp_path / "projects", {})
    assert with_claude_md(notes, tmp_path) == notes
    assert not notes.has_claude_md


def test_a_claude_md_that_is_a_link_is_left_out(tmp_path: Path) -> None:
    write(tmp_path, "dotfiles", "CLAUDE.md", b"rules")
    try:
        (tmp_path / "CLAUDE.md").symlink_to(tmp_path / "dotfiles" / "CLAUDE.md")
    except OSError:
        pytest.skip("this user can't make symbolic links")
    notes = with_claude_md(gather(tmp_path / "projects", {}), tmp_path)
    assert (notes.files, notes.left_out) == ({}, {"claude-code/home/CLAUDE.md": "not a regular file"})


def test_names_look_alike_if_a_folder_in_them_does() -> None:
    assert look_alikes(["a/b/c.md", "a/b/d.md", "A.md"]) == set()
    assert look_alikes(["a/b/c.md", "a/B/d.md", "a/c.md"]) == {"a/b/c.md", "a/B/d.md"}

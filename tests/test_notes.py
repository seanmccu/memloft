from pathlib import Path

import pytest

from memloft.notes import gather, stored_projects
from memloft.sharing import copy_name, tag


def write(projects: Path, folder: str, name: str, data: bytes) -> None:
    path = projects / folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def test_only_notes_are_gathered_byte_for_byte(tmp_path: Path) -> None:
    write(tmp_path, "app", "memory/build.md", b"line\r\nline\n\xff")
    write(tmp_path, "app", "memory/MEMORY.md", b"index")
    write(tmp_path, "app", "memory/other.json", b"{}")
    write(tmp_path, "app", "memory/sub/deep.md", b"deep")
    write(tmp_path, "app", "session.jsonl", b"{}")
    write(tmp_path, "unplaced", "memory/private.md", b"stays here")
    notes = gather(tmp_path, {"github.com/you/app": ["app"], "github.com/you/new": ["no-memory-yet"]})
    assert notes.files == {"claude-code/repos/github.com/you/app/memory/build.md": b"line\r\nline\n\xff"}
    assert (notes.projects, notes.conflicts, notes.left_out) == (1, (), {})


def test_two_checkouts_share_one_project(tmp_path: Path) -> None:
    write(tmp_path, "app", "memory/same.md", b"same")
    write(tmp_path, "app2", "memory/same.md", b"same")
    write(tmp_path, "app", "memory/differs.md", b"one")
    write(tmp_path, "app2", "memory/differs.md", b"two")
    write(tmp_path, "app2", "memory/only.md", b"only")
    notes = gather(tmp_path, {"host/app": ["app", "app2"]})
    assert notes.files == {
        "claude-code/repos/host/app/memory/same.md": b"same",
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


def test_a_copy_of_another_projects_note_is_left_out(tmp_path: Path) -> None:
    copy = copy_name("build.md", tag("host/app"))
    write(tmp_path, "site", f"memory/{copy}", b"build")
    notes = gather(tmp_path, {"host/site": ["site"]})
    assert notes.files == {} and list(notes.left_out) == [f"claude-code/repos/host/site/memory/{copy}"]


def test_projects_stored_in_the_repo_are_found_at_any_depth(tmp_path: Path) -> None:
    for project in ("github.com/you/app", "gitlab.com/group/sub/site", "github.com/you/memory"):
        write(tmp_path / "claude-code/repos", project, "memory/build.md", b"build")
    write(tmp_path / "claude-code/repos", "github.com/you/no-notes", "CLAUDE.local.md", b"mine")
    assert sorted(stored_projects(tmp_path)) == [
        "github.com/you/app",
        "github.com/you/memory",
        "gitlab.com/group/sub/site",
    ]
    assert list(stored_projects(tmp_path / "missing")) == []

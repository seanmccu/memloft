import subprocess
import sys
from pathlib import Path

from conftest import locked

from memloft.checkouts import find_checkouts


def make(root: Path, *paths: str) -> None:
    """Folders that look like checkouts."""
    for path in paths:
        (root / path / ".git").mkdir(parents=True)


def test_checkouts_are_found_at_any_level_down_to_the_limit(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    make(root, "app", "github.com/you/lib", "gitlab.com/group/team/tool", "a/b/c/d/too-deep")
    (root / "notes").mkdir()
    (root / "file.txt").touch()
    assert list(find_checkouts(root)) == [
        root / "app",
        root / "github.com" / "you" / "lib",
        root / "gitlab.com" / "group" / "team" / "tool",
    ]


def test_the_folder_itself_can_be_a_checkout(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    make(root, ".", "inside")
    assert list(find_checkouts(root)) == [root]


def test_worktrees_and_hidden_folders_are_left_out(tmp_path: Path) -> None:
    make(tmp_path, ".cache/app")
    (tmp_path / "worktree").mkdir()
    (tmp_path / "worktree" / ".git").write_text("gitdir: elsewhere", encoding="utf-8")
    assert list(find_checkouts(tmp_path)) == []


def test_a_folder_that_is_missing_has_no_checkouts(tmp_path: Path) -> None:
    assert list(find_checkouts(tmp_path / "missing")) == []


def test_a_folder_that_isnt_ours_to_read_is_no_checkout(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    make(root, "app", "private", "tool")
    with locked(root / "private"):
        assert list(find_checkouts(root)) == [root / "app", root / "tool"]
        for folder in (root / "private", root / "private" / ".git"):
            assert list(find_checkouts(folder)) == []


def test_a_link_is_followed_only_if_it_was_asked_for(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    make(root, "real/app")
    (root / "git").mkdir()
    link = root / "git" / "link"
    if sys.platform == "win32":  # a junction, since making a symlink takes a permission
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(root / "real")], check=True, capture_output=True)
    else:
        link.symlink_to(root / "real", target_is_directory=True)
    assert list(find_checkouts(root / "git")) == []
    assert list(find_checkouts(link)) == [root / "real" / "app"]  # the path Claude Code names its folder after

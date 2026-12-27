import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import locked

from memloft.git import Finder, GitError, NoAnswer, hide, look, run, tracked
from memloft.projects import Checkout, Location, Reason

URL = "https://github.com/you/app.git"


def git(folder: Path, *arguments: str) -> None:
    subprocess.run(["git", "-C", str(folder), *arguments], check=True, capture_output=True)


@pytest.fixture(autouse=True)
def only_the_tests_git_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # where the user's own git/ignore is, with Claude Code's line
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))


@pytest.fixture
def app(tmp_path: Path) -> Path:
    """A checkout with a commit and a remote."""
    checkout = tmp_path.resolve() / "app"
    checkout.mkdir()
    git(checkout, "init")
    git(checkout, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "--allow-empty", "-m", "start")
    git(checkout, "remote", "add", "origin", URL)
    return checkout


def test_a_command_that_gets_no_answer_is_stopped(tmp_path: Path, silent: str, logged: Callable[[], str]) -> None:
    start = time.monotonic()
    with pytest.raises(NoAnswer, match="^git ls-remote got no answer within 1 seconds$"):
        run(tmp_path, ["ls-remote", silent], timeout=1)
    # Stopped with git-remote-http, which it started: otherwise its output would stay open, and this would wait for it
    assert time.monotonic() - start < 10
    assert f"ls-remote {silent}: no answer after " in logged()


def test_a_command_that_answers_in_time_is_not_stopped(app: Path) -> None:
    assert run(app, ["rev-parse", "--is-inside-work-tree"], timeout=30).stdout.strip() == b"true"


def test_a_checkout(app: Path) -> None:
    assert look(str(app)) == Location(True, Checkout(str(app), URL))


def test_a_subfolder_belongs_to_the_checkout_around_it(app: Path) -> None:
    (app / "src" / "app").mkdir(parents=True)
    assert look(str(app / "src" / "app")) == Location(True, Checkout(str(app), URL), Reason.SUBFOLDER)


def test_a_worktree_belongs_to_the_main_checkout(app: Path) -> None:
    worktree = app.parent / "worktree"
    git(app, "worktree", "add", str(worktree))
    (worktree / "src").mkdir()
    for path in (worktree, worktree / "src"):
        assert look(str(path)) == Location(True, Checkout(str(app), URL), Reason.WORKTREE)


def test_a_worktree_of_a_bare_repo_belongs_to_the_repo(app: Path) -> None:
    bare, worktree = app.parent / "bare.git", app.parent / "worktree"
    git(app, "clone", "--bare", str(app), str(bare))
    git(bare, "worktree", "add", str(worktree))
    assert look(str(worktree)) == Location(True, Checkout(str(bare), str(app)), Reason.WORKTREE)


def test_a_deleted_worktree_still_says_where_the_checkout_around_it_is(app: Path) -> None:
    (app / ".claude").mkdir()
    location = look(str(app / ".claude" / "worktrees" / "gone"))
    assert (location.exists, location.checkout) == (False, Checkout(str(app), URL))


def test_a_folder_outside_any_checkout(tmp_path: Path) -> None:
    assert look(str(tmp_path)) == Location(True, None)
    assert look(str(tmp_path / "gone")) == Location(False, None)


def test_a_path_in_a_folder_that_isnt_ours_to_read_belongs_to_no_checkout(app: Path) -> None:
    with locked(app):
        assert look(str(app / ".git" / "gone")) == Location(False, None)


def test_the_only_remote_is_used_whatever_its_name(app: Path) -> None:
    git(app, "remote", "rename", "origin", "github")
    assert look(str(app)).checkout == Checkout(str(app), URL)


def test_origin_is_used_when_there_are_several_remotes(app: Path) -> None:
    git(app, "remote", "add", "another", "https://example.com/another")
    assert look(str(app)).checkout == Checkout(str(app), URL)


def test_several_remotes_without_origin_are_no_remote(app: Path) -> None:
    git(app, "remote", "rename", "origin", "github")
    git(app, "remote", "add", "another", "https://example.com/another")
    assert look(str(app)).checkout == Checkout(str(app), None)


def test_a_partial_clones_remote_is_found(app: Path) -> None:
    git(app, "config", "remote.origin.promisor", "true")
    git(app, "config", "remote.origin.partialclonefilter", "blob:none")  # git remote --verbose adds it to the line
    assert look(str(app)).checkout == Checkout(str(app), URL)


def test_a_remote_is_the_url_git_would_use(app: Path) -> None:
    git(app, "config", "url.https://github.com/.insteadOf", "gh:")
    git(app, "config", "url.git@github.com:.pushInsteadOf", "https://github.com/")
    git(app, "remote", "set-url", "origin", "gh:you/app.git")
    assert look(str(app)).checkout == Checkout(str(app), URL)


def test_many_paths_at_once_each_get_their_own_answer(app: Path, tmp_path: Path) -> None:
    other, worktree, gone = app.parent / "other", app.parent / "worktree", app.parent / "app" / "gone"
    git(app, "worktree", "add", str(worktree))
    other.mkdir()
    git(other, "init")
    assert Finder().look(map(str, (app, worktree, gone, other, tmp_path))) == {
        str(app): Location(True, Checkout(str(app), URL)),
        str(worktree): Location(True, Checkout(str(app), URL), Reason.WORKTREE),
        str(gone): Location(False, Checkout(str(app), URL)),
        str(other): Location(True, Checkout(str(other), None)),
        str(tmp_path): Location(True, None),
    }


def test_a_git_hooks_variables_dont_change_the_answer(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_DIR", str(app.parent / "elsewhere"))
    assert look(str(app)) == Location(True, Checkout(str(app), URL))


def test_git_is_run_so_that_it_cant_ask_anything(app: Path) -> None:
    git(app, "config", "alias.asked", "!cat; echo $GIT_TERMINAL_PROMPT $GCM_INTERACTIVE $SSH_ASKPASS_REQUIRE")
    assert run(app, ["asked"]).stdout.split() == [b"0", b"never", b"never"]
    assert run(app, ["asked"], b"given ").stdout.split()[0] == b"given"


def test_without_git_it_says_so(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*arguments: object, **options: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "Popen", missing)
    with pytest.raises(GitError, match="git isn't installed"):
        look(str(tmp_path))


LOCAL, SETTINGS = "CLAUDE.local.md", ".claude/settings.local.json"


def test_a_file_git_has_is_tracked_whatever_its_case(app: Path) -> None:
    (app / ".claude").mkdir()
    (app / LOCAL).write_text("mine")
    (app / ".claude" / "Settings.local.json").write_text("{}")
    assert tracked(app, [LOCAL, SETTINGS]) == set()
    git(app, "add", ".claude")
    assert tracked(app, [LOCAL, SETTINGS]) == {SETTINGS}


def test_tracked_asks_the_checkout_even_inside_a_git_hook(app: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (app / LOCAL).write_text("the project's")
    git(app, "add", "--force", LOCAL)
    monkeypatch.setenv("GIT_INDEX_FILE", str(app.parent / "index"))  # git commit -a sets this for its hooks
    assert tracked(app, [LOCAL]) == {LOCAL}


def test_a_bare_repo_or_a_folder_outside_git_has_no_files_to_track(app: Path) -> None:
    bare = app.parent / "bare.git"
    git(app, "clone", "--bare", str(app), str(bare))
    assert tracked(bare, [LOCAL]) is None
    assert tracked(app.parent, [LOCAL]) is None


def status(checkout: Path) -> str:
    command = ["git", "-C", str(checkout), "status", "--porcelain", "--untracked-files=all"]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def test_a_hidden_file_isnt_offered_to_commit(app: Path) -> None:
    exclude = app / ".git" / "info" / "exclude"
    exclude.parent.mkdir(exist_ok=True)
    exclude.write_bytes(b"mine")  # no newline at the end
    (app / ".claude").mkdir()
    for name in (LOCAL, SETTINGS):
        (app / name).write_text("{}")
        hide(app, name)
        hide(app, name)
    assert status(app) == ""
    assert exclude.read_bytes() == b"mine\n/CLAUDE.local.md\n/.claude/settings.local.json\n"


def test_a_file_that_is_ignored_already_needs_no_hiding(app: Path) -> None:
    exclude = app / ".git" / "info" / "exclude"
    before = exclude.read_bytes() if exclude.exists() else None
    (app / ".gitignore").write_text("*.local.md\n")
    hide(app, LOCAL)
    assert (exclude.read_bytes() if exclude.exists() else None) == before

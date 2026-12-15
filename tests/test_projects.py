from collections.abc import Mapping

import pytest

from memloft.projects import Checkout, Location, Projects, Reason, find_projects, folder_name, is_folder_of, project_key

APP = "https://github.com/you/app.git"
KEY = "github.com/you/app"


def found(
    folders: Mapping[str, list[str]], locations: Mapping[str, Location] | None = None, ignore_case: bool = False
) -> Projects:
    return find_projects(folders, (locations or {}).__getitem__, ignore_case=ignore_case)


@pytest.mark.parametrize(
    ("path", "name"),
    [
        (r"C:\Users\you\git\app", "C--Users-you-git-app"),
        ("C:/Users/you/git/app", "C--Users-you-git-app"),  # as git prints it
        ("/home/you/git/my_app.v2", "-home-you-git-my-app-v2"),
        ("/Users/you/git/app", "-Users-you-git-app"),
        ("/mnt/c/Users/you/git/app", "-mnt-c-Users-you-git-app"),
        ("C:\\caf\u00e9-\u00fc", "C--caf---"),
        ("C:\\e\U0001f600x", "C--e--x"),
        ("/Users/you/re\u0301sume\u0301", "-Users-you-r-sum-"),  # decomposed, as macOS can give it
    ],
)
def test_a_folder_is_named_after_its_path(path: str, name: str) -> None:
    assert folder_name(path) == name


def test_a_long_name_matches_up_to_where_claude_code_cuts_it() -> None:
    path = "/home/you/" + "b" * 250
    folder = folder_name(path)[:200] + "-86bhao"
    assert is_folder_of(folder, path, ignore_case=False)
    assert not is_folder_of(folder, "/home/me/" + "b" * 250, ignore_case=False)
    assert not is_folder_of(folder, path[:200], ignore_case=False)


def test_case_counts_only_where_paths_differ_by_it() -> None:
    assert is_folder_of("c--Users-you-app", r"C:\Users\you\app", ignore_case=True)
    assert not is_folder_of("-home-you-plain", "/home/you/Plain", ignore_case=False)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/you/app.git",
        "https://github.com/you/app",
        "https://github.com/you/app/",
        "https://you:secret@github.com/you/app.git",
        "git@github.com:you/app.git",
        "github.com:you/app",
        "git@github.com:/you/app.git",
        "ssh://git@github.com/you/app.git",
        "ssh://git@github.com:22/you/app.git",
        "git://github.com/you/app.git",
        "https://GitHub.com/You/App.git",
    ],
)
def test_every_way_to_write_a_remote_gives_the_same_key(url: str) -> None:
    assert project_key(url) == KEY


def test_a_key_keeps_every_level_of_groups() -> None:
    assert project_key("git@gitlab.com:group/team/app.git") == "gitlab.com/group/team/app"


@pytest.mark.parametrize(
    "url",
    [
        r"C:\repos\app.git",
        "C:/repos/app.git",
        r"\\server\repos\app.git",
        "/srv/git/app.git",
        "/srv/a:b/app.git",
        "../app",
        "file:///srv/git/app.git",
        "file://server/git/app.git",
        "https://github.com",
        "https://github.com/../../app",
        "git@github.com:../app",
        r"git@github.com:you\..\app",
        "https://[github.com/you/app",
        "",
    ],
)
def test_a_remote_that_means_nothing_elsewhere_has_no_key(url: str) -> None:
    assert project_key(url) is None


@pytest.mark.parametrize(
    ("folder", "path"),
    [
        ("C--Users-you-git-app", r"C:\Users\you\git\app"),
        ("-Users-you-git-app", "/Users/you/git/app"),
        ("-home-you-git-app", "/home/you/git/app"),
    ],
)
def test_a_folder_belongs_to_its_checkouts_project(folder: str, path: str) -> None:
    assert found({folder: [path]}, {path: Location(True, Checkout(path, APP))}) == Projects({KEY: [folder]}, {})


def test_a_session_that_started_elsewhere_doesnt_decide_the_project() -> None:
    # Claude Code can move a session to another folder: its transcript then starts with the old path
    location = Location(True, Checkout("/git/app", APP))
    assert found({"-git-app": ["/git/other", "/git/app"]}, {"/git/app": location}).found == {KEY: ["-git-app"]}


def test_two_clones_of_a_project_share_its_key() -> None:
    locations = {
        "/a/app": Location(True, Checkout("/a/app", APP)),
        "/b/app": Location(True, Checkout("/b/app", "git@github.com:you/app.git")),
    }
    assert found({"-b-app": ["/b/app"], "-a-app": ["/a/app"]}, locations).found == {KEY: ["-a-app", "-b-app"]}


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        (Location(False, None), Reason.CHECKOUT_GONE),
        (Location(False, Checkout("/git", APP), Reason.SUBFOLDER), Reason.CHECKOUT_GONE),
        (Location(True, None), Reason.NO_REMOTE),  # not a git checkout
        (Location(True, Checkout("/git/app", None)), Reason.NO_REMOTE),
        (Location(True, Checkout("/git/app", "/srv/app.git")), Reason.NO_REMOTE),
        (Location(True, Checkout("/git/main", APP), Reason.WORKTREE), Reason.WORKTREE),
        (Location(True, Checkout("/git", APP), Reason.SUBFOLDER), Reason.SUBFOLDER),
    ],
)
def test_a_folder_that_isnt_synced_has_a_reason(location: Location, reason: Reason) -> None:
    assert found({"-git-app": ["/git/app"]}, {"/git/app": location}) == Projects({}, {"-git-app": reason})


@pytest.mark.parametrize("paths", [[], ["/git/other"]])
def test_a_folder_none_of_its_paths_match_is_unknown(paths: list[str]) -> None:
    assert found({"-git-app": paths}).skipped == {"-git-app": Reason.CHECKOUT_UNKNOWN}


@pytest.mark.parametrize("exists", [True, False])
def test_a_checkout_used_only_through_worktrees_is_found_from_them(exists: bool) -> None:
    worktree = "/git/app/.claude/worktrees/x"
    folders = {"-git-app": [], "-git-app--claude-worktrees-x": [worktree]}
    projects = found(folders, {worktree: Location(exists, Checkout("/git/app", APP), Reason.WORKTREE)})
    assert projects.found == {KEY: ["-git-app"]}
    assert list(projects.skipped) == ["-git-app--claude-worktrees-x"]


def test_a_checkout_found_from_a_worktree_can_still_have_no_remote() -> None:
    folders = {"-git-app": [], "-tmp-x": ["/tmp/x"]}
    projects = found(folders, {"/tmp/x": Location(True, Checkout("/git/app", None), Reason.WORKTREE)})
    assert projects.skipped == {"-git-app": Reason.NO_REMOTE, "-tmp-x": Reason.WORKTREE}

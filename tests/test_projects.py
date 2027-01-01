from collections.abc import Mapping

import pytest

from memloft.projects import (
    Checkout,
    Location,
    Projects,
    Reason,
    add_checkouts,
    find_projects,
    folder_name,
    full_folder_name,
    is_folder_of,
    project_key,
    set_apart,
)

APP = "https://github.com/you/app.git"
KEY = "github.com/you/app"


def found(
    folders: Mapping[str, list[str]], locations: Mapping[str, Location] | None = None, ignore_case: bool = False
) -> Projects:
    known = locations or {}
    return find_projects(folders, lambda paths: {path: known[path] for path in paths}, ignore_case=ignore_case)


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
    expected = Projects({KEY: [folder]}, {}, {folder: path})
    assert found({folder: [path]}, {path: Location(True, Checkout(path, APP))}) == expected


def test_a_session_that_started_elsewhere_doesnt_decide_the_project() -> None:
    # Claude Code can move a session to another folder: its transcript then starts with the old path
    location = Location(True, Checkout("/git/app", APP))
    assert found({"-git-app": ["/git/other", "/git/app"]}, {"/git/app": location}).found == {KEY: ["-git-app"]}


def test_a_folder_that_two_projects_checkouts_give_one_name_is_left_alone() -> None:
    locations = {
        "/git/my-app": Location(True, Checkout("/git/my-app", APP)),
        "/git/my_app": Location(True, Checkout("/git/my_app", "git@github.com:you/other.git")),
    }
    projects = found({"-git-my-app": ["/git/my_app", "/git/my-app"]}, locations)
    assert projects == Projects({}, {"-git-my-app": Reason.SHARED})


@pytest.mark.parametrize("part", [Reason.SUBFOLDER, Reason.WORKTREE])
@pytest.mark.parametrize("reverse", [True, False])
def test_a_folder_shared_with_another_projects_subfolder_or_worktree_is_left_alone(part: Reason, reverse: bool) -> None:
    locations = {
        "/git/my_app": Location(True, Checkout("/git/my_app", APP)),
        "/git/my-app": Location(True, Checkout("/git/other", "git@github.com:you/other.git"), part),
    }
    paths = ["/git/my_app", "/git/my-app"]
    assert found({"-git-my-app": paths[::-1] if reverse else paths}, locations) == Projects(
        {}, {"-git-my-app": Reason.SHARED}
    )


def test_a_folder_shared_with_a_checkout_that_cant_sync_is_left_alone() -> None:
    locations = {
        "/git/my_app": Location(True, Checkout("/git/my_app", APP)),
        "/git/my-app": Location(True, Checkout("/git/my-app", None)),
    }
    for paths in (["/git/my_app", "/git/my-app"], ["/git/my-app", "/git/my_app"]):
        assert found({"-git-my-app": paths}, locations) == Projects({}, {"-git-my-app": Reason.SHARED})


def test_a_path_whose_checkout_is_gone_doesnt_share_the_folder_with_another_projects() -> None:
    # The old path of a session that moved is no longer a checkout, so only the app claims the folder
    locations = {
        "/git/my-app": Location(True, Checkout("/git/my-app", APP)),
        "/git/my_app": Location(False, Checkout("/git/other", "git@github.com:you/other.git")),
    }
    projects = found({"-git-my-app": ["/git/my-app", "/git/my_app"]}, locations)
    assert projects == Projects({KEY: ["-git-my-app"]}, {}, {"-git-my-app": "/git/my-app"})


def test_a_folder_that_two_checkouts_of_one_project_give_one_name_stays() -> None:
    locations = {
        "/git/my-app": Location(True, Checkout("/git/my-app", APP)),
        "/git/my_app": Location(True, Checkout("/git/my_app", "git@github.com:you/app.git")),
    }
    assert found({"-git-my-app": ["/git/my-app", "/git/my_app"]}, locations).found == {KEY: ["-git-my-app"]}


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
        (Location(True, Checkout("/git/app", "https://github.com/you/aux")), Reason.INVALID_NAME),
        (Location(True, Checkout("/git/app", "https://github.com/con/app.git")), Reason.INVALID_NAME),
        (Location(True, Checkout("/git/app", "git@github.com:you/nul.js")), Reason.INVALID_NAME),
        (Location(True, Checkout("/git/app", "https://example.com/you/app.")), Reason.INVALID_NAME),
        # git takes "you" for the host
        (Location(True, Checkout("/git/app", "you:secret@github.com:you/app")), Reason.INVALID_NAME),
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
    assert projects.checkouts == {"-git-app": "/git/app"}
    assert list(projects.skipped) == ["-git-app--claude-worktrees-x"]


def test_a_checkout_found_from_a_worktree_can_still_have_no_remote() -> None:
    folders = {"-git-app": [], "-tmp-x": ["/tmp/x"]}
    projects = found(folders, {"/tmp/x": Location(True, Checkout("/git/app", None), Reason.WORKTREE)})
    assert projects.skipped == {"-git-app": Reason.NO_REMOTE, "-tmp-x": Reason.WORKTREE}


def test_a_long_name_is_cut_and_ends_in_claude_codes_hash() -> None:
    # What Claude Code 2.1.325 named the folder of this path on Windows
    b = "b" * 60
    path = rf"C:\Users\Public\memloft-probe\{b}\{b}\{b}-" + "\u00e9"
    assert full_folder_name(path) == folder_name(path)[:200] + "-ur90nd"
    assert full_folder_name("/home/you/app") == "-home-you-app"


def test_a_checkout_claude_code_has_not_opened_gets_the_folder_it_will_use() -> None:
    before = Projects(
        {KEY: ["-home-you-app"]}, {"-home-you-old": Reason.CHECKOUT_GONE}, {"-home-you-app": "/home/you/app"}
    )
    checkouts = [Checkout("/home/you/app2", APP), Checkout("/home/you/lib", "git@github.com:you/lib.git")]
    assert add_checkouts(before, checkouts, ignore_case=False) == Projects(
        {KEY: ["-home-you-app", "-home-you-app2"], "github.com/you/lib": ["-home-you-lib"]},
        before.skipped,
        {"-home-you-app": "/home/you/app", "-home-you-app2": "/home/you/app2", "-home-you-lib": "/home/you/lib"},
    )


@pytest.mark.parametrize(
    ("folder", "path"),
    [
        ("c--Users-you-app", r"C:\Users\you\app"),
        (folder_name("/home/" + "b" * 250)[:200] + "-another", "/home/" + "b" * 250),
    ],
)
def test_a_folder_that_exists_is_used_rather_than_the_name_worked_out(folder: str, path: str) -> None:
    unknown = Projects({}, {folder: Reason.CHECKOUT_UNKNOWN})
    expected = Projects({KEY: [folder]}, {}, {folder: path})
    assert add_checkouts(unknown, [Checkout(path, APP)], ignore_case=True) == expected


@pytest.mark.parametrize(
    "before",
    [
        Projects({KEY: ["-home-you-my-app"]}, {}),
        Projects({"github.com/you/other": ["-home-you-my-app"]}, {}),
        Projects({}, {"-home-you-my-app": Reason.CHECKOUT_GONE}),
    ],
)
def test_a_folder_whose_transcripts_say_whose_it_is_stays_as_it_is(before: Projects) -> None:
    assert add_checkouts(before, [Checkout("/home/you/my-app", APP)], ignore_case=False) == before


@pytest.mark.parametrize("other", ["https://github.com/you/other.git", None])
def test_one_name_for_two_projects_is_neither_ones(other: str | None) -> None:
    checkouts = [Checkout("/home/you/my-app", APP), Checkout("/home/you/my_app", other)]
    for before in (Projects({}, {}), Projects({}, {"-home-you-my-app": Reason.CHECKOUT_UNKNOWN})):
        assert add_checkouts(before, checkouts, ignore_case=False) == before


@pytest.mark.parametrize("remote", [None, "https://github.com/you/aux"])
def test_a_checkout_that_cant_sync_gets_no_folder(remote: str | None) -> None:
    none = Projects({}, {})
    assert add_checkouts(none, [Checkout("/home/you/app", remote)], ignore_case=False) == none


def test_folders_whose_notes_are_in_the_cloud_are_set_apart() -> None:
    before = Projects({KEY: ["a", "b"], "host.com/you/other": ["c"]}, {"z": Reason.WORKTREE}, {"a": "/a", "b": "/b"})
    after = set_apart(before, {"b", "c"})
    assert after.found == {KEY: ["a"]}
    assert after.in_cloud == {KEY: ["b"], "host.com/you/other": ["c"]}
    assert after.skipped == {"b": Reason.CLOUD_MEMORY, "c": Reason.CLOUD_MEMORY, "z": Reason.WORKTREE}
    assert after.checkouts == before.checkouts
    assert set_apart(before, set()) == before

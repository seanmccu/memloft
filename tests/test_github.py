import subprocess
from typing import Any

import pytest

from memloft import github
from memloft.github import PullRequestError

URL = "git@github.com:you/memories.git"


class Gh:
    """In place of the gh command: keeps what it was asked, and answers the same to everything."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.calls: list[tuple[list[str], bytes]] = []
        self.says = b""
        self.fails_at = ""
        monkeypatch.setattr(subprocess, "run", self.run)

    def run(self, command: list[str], *, input: bytes, **_: Any) -> "subprocess.CompletedProcess[bytes]":
        self.calls.append((command, input))
        failed = self.fails_at in command
        return subprocess.CompletedProcess(command, int(failed), self.says, b"no such repo\n" if failed else b"")


@pytest.fixture
def gh(monkeypatch: pytest.MonkeyPatch) -> Gh:
    return Gh(monkeypatch)


def test_open_pull_requests_by_branch(gh: Gh) -> None:
    gh.says = b"a/b\thttps://github.com/you/memories/pull/1\nc\thttps://github.com/you/memories/pull/2\n"
    assert github.open_pull_requests(URL) == {
        "a/b": "https://github.com/you/memories/pull/1",
        "c": "https://github.com/you/memories/pull/2",
    }
    assert gh.calls[0][0] == ["gh", "auth", "status", "--hostname", "github.com"]
    assert gh.calls[1][0][-2:] == ["--repo", "https://github.com/you/memories"]
    gh.says = b""
    assert github.open_pull_requests(URL) == {}


def test_a_pull_request_is_opened_and_never_merged(gh: Gh) -> None:
    gh.says = b"Warning: 1 uncommitted change\nhttps://github.com/you/memories/pull/3\n"
    assert github.create(URL, "b", "main", "Title", "café") == "https://github.com/you/memories/pull/3"
    command, text = gh.calls[-1]
    assert command[1:3] == ["pr", "create"] and text == "café".encode()
    assert {"--head=b", "--base=main", "--title=Title"} <= set(command)
    assert not any("merge" in argument for command, _ in gh.calls for argument in command)


def test_a_host_gh_isnt_signed_in_to_is_sent_nothing(gh: Gh) -> None:
    gh.fails_at = "auth"
    with pytest.raises(PullRequestError, match="isn't signed in to gitlab.com"):
        github.create("https://gitlab.com/you/memories.git", "b", "main", "Title", "text")
    assert len(gh.calls) == 1


def test_a_failure_says_what_gh_said(gh: Gh) -> None:
    gh.fails_at = "pr"
    with pytest.raises(PullRequestError, match="gh failed: no such repo$"):
        github.open_pull_requests(URL)


def test_without_gh_it_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(*_: object, **__: object) -> None:
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(PullRequestError, match="isn't installed"):
        github.open_pull_requests(URL)


def test_a_repo_that_isnt_on_the_web_has_no_pull_requests() -> None:
    with pytest.raises(PullRequestError, match="isn't on GitHub"):
        github.open_pull_requests("/srv/memories.git")

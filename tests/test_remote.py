from email.message import Message
from io import BytesIO
from urllib.error import HTTPError, URLError
from urllib.request import Request

import pytest

from memloft import remote
from memloft.remote import READABLE, has_credentials, url_problem, web_address, why_not_private

URL = "git@github.com:you/memories.git"


@pytest.mark.parametrize(
    ("url", "address"),
    [
        ("https://github.com/you/memories.git", "https://github.com/you/memories.git"),
        ("https://git.example.com:8443/you/memories/", "https://git.example.com:8443/you/memories"),
        ("git@github.com:you/memories.git", "https://github.com/you/memories.git"),
        ("github.com:you/memories", "https://github.com/you/memories"),
        ("ssh://git@git.example.com:2222/you/memories.git", "https://git.example.com/you/memories.git"),
        ("ssh://git@[::1]/you/memories", "https://[::1]/you/memories"),
    ],
)
def test_https_and_ssh_urls_are_taken(url: str, address: str) -> None:
    assert url_problem(url) is None
    assert web_address(url) == address


@pytest.mark.parametrize(
    "url",
    [
        "",
        "http://github.com/you/memories",
        "git://github.com/you/memories",
        "file:///srv/memories.git",
        "/srv/memories.git",
        "C:/memories.git",
        "C:\\memories.git",
        "ext::sh -c whoami",
        "https://github.com",
        "https://github.com/you/memories?token=secret",
        "git@github.com:you/memories\nx",
        "git@github.com:you/memories?x",
        "me@example.com@github.com:you/memories",
        "@github.com:you/memories",
        "--upload-pack=x",
        "git@[::1]:you/memories",
    ],
)
def test_other_urls_are_refused(url: str) -> None:
    assert url_problem(url) == "the memory repo's URL has to be an HTTPS or SSH one"


@pytest.mark.parametrize(
    "url",
    [
        "https://you:secret@github.com/you/m",
        "https://secret@github.com/you/m",
        "ssh://git:secret@github.com/you/m",
        "you:secret@github.com:you/m",
        "you:secret@github.com/you/m",
        "you:sec/ret@github.com:you/m",
        "me@example.com:secret@github.com:you/m",
    ],
)
def test_a_url_with_a_secret_is_refused_without_showing_it(url: str) -> None:
    assert has_credentials(url)
    problem = url_problem(url)
    assert problem and "secret" not in problem


@pytest.mark.parametrize(
    "url", ["[git@git.example.com:2222]:you/m.git", "[git.example.com:2222]:you/m.git", "git@[git.example.com]:you/m"]
)
def test_a_url_with_brackets_is_refused(url: str) -> None:
    assert "ssh://" in (url_problem(url) or "")


@pytest.mark.parametrize(
    "url", [URL, "ssh://git@github.com/you/m", "https://github.com/you/m@2", "git@github.com:you/m@2"]
)
def test_a_url_without_a_secret_is_not_taken_for_one(url: str) -> None:
    assert not has_credentials(url)


class Answer(BytesIO):
    def __init__(self, content_type: str) -> None:
        super().__init__()
        self.status = 200
        self.headers = Message()
        self.headers["Content-Type"] = content_type


def answer_with(monkeypatch: pytest.MonkeyPatch, answer: Answer | Exception) -> list[Request]:
    asked: list[Request] = []

    def urlopen(request: Request, timeout: float) -> Answer:
        asked.append(request)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(remote, "urlopen", urlopen)
    return asked


def status(code: int) -> HTTPError:
    return HTTPError("https://github.com", code, "", Message(), None)


def test_a_repo_that_asks_a_stranger_to_sign_in_is_private(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = answer_with(monkeypatch, status(401))
    assert why_not_private(URL) is None
    assert asked[0].full_url == "https://github.com/you/memories.git/info/refs?service=git-upload-pack"
    assert not asked[0].has_header("Authorization")


def test_a_repo_a_stranger_can_read_is_public(monkeypatch: pytest.MonkeyPatch) -> None:
    answer_with(monkeypatch, Answer(READABLE))
    assert "is public" in (why_not_private(URL) or "")


@pytest.mark.parametrize(
    "answer",
    [status(403), status(404), status(500), Answer("text/html"), URLError("no such host"), TimeoutError("timed out")],
)
def test_any_other_answer_doesnt_count_as_private(monkeypatch: pytest.MonkeyPatch, answer: Answer | Exception) -> None:
    answer_with(monkeypatch, answer)
    assert "can't tell" in (why_not_private(URL) or "")


@pytest.mark.parametrize(
    "url", ["/srv/memories.git", "[git@git.example.com:2222]:you/m.git", "you:secret@github.com:you/m"]
)
def test_a_url_with_no_web_address_doesnt_count_as_private(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    asked = answer_with(monkeypatch, status(401))
    problem = why_not_private(url)
    assert problem and "can't tell" in problem and "secret" not in problem
    assert not asked

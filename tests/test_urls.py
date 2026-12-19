import pytest

from memloft.urls import ShortForm, short_form


@pytest.mark.parametrize(
    ("url", "parts"),
    [
        ("git@github.com:you/app.git", ("git", "github.com", "you/app.git")),
        ("github.com:you/app", (None, "github.com", "you/app")),
        ("me@example.com@github.com:you/app", ("me@example.com", "github.com", "you/app")),
        ("github.com:you@x:y", (None, "github.com", "you@x:y")),
        # git takes the first colon for the end of the host here too, so it would ask a host called you
        ("you:secret@github.com:you/app", (None, "you", "secret@github.com:you/app")),
    ],
)
def test_the_short_form_is_read_as_git_reads_it(url: str, parts: tuple[str | None, str, str]) -> None:
    assert short_form(url) == ShortForm(*parts)


@pytest.mark.parametrize(
    "url",
    [
        "https://github.com/you/app",
        "ssh://git@github.com/you/app",
        "C:/repos/app",
        r"C:\repos\app",
        "ext::sh -c whoami",
        "/srv/a:b/app",
        "../app",
        "github.com:",
        "",
    ],
)
def test_anything_else_isnt_the_short_form(url: str) -> None:
    assert short_form(url) is None

"""The links in the docs. PyPI shows the README too, and there only full URLs work."""

import re
from pathlib import Path
from urllib.parse import unquote

import pytest

ROOT = Path(__file__).resolve().parents[1]
ON_GITHUB = "https://github.com/seanmccu/memloft/blob/main/"
PAGES = sorted([*ROOT.glob("*.md"), *ROOT.glob("docs/*.md")])

LINK = re.compile(r"\]\(([^()\s]+)\)")
FENCE = re.compile(r"^( *)(`{3,})[^\n]*\n.*?^\1\2 *$", re.MULTILINE | re.DOTALL)


def prose(page: Path) -> str:
    """A page without its code blocks."""
    return FENCE.sub("", page.read_text(encoding="utf-8"))


def anchors(page: Path) -> set[str]:
    """What a link can name after the #: GitHub's name for each heading."""
    titles = re.findall(r"^#+ (.+)$", prose(page), re.MULTILINE)
    # A link in a heading counts as its text
    plain = (re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", title) for title in titles)
    return {re.sub(r"[^\w\- ]", "", title.strip().lower()).replace(" ", "-") for title in plain}


def problem(page: Path, link: str) -> str | None:
    """Why a link to this repo doesn't work. None if it does, or leads somewhere else."""
    if link.startswith(ON_GITHUB):
        path, _, anchor = link.removeprefix(ON_GITHUB).partition("#")
        target = ROOT / unquote(path)
    elif "://" in link:
        return None
    else:
        path, _, anchor = link.partition("#")
        target = page.parent / unquote(path) if path else page
        if path and page.name == "README.md":
            return "PyPI needs the full URL"
    if not target.exists():
        return "no such file"
    if anchor and anchor not in anchors(target):
        return "no such heading"
    return None


@pytest.mark.parametrize("page", PAGES, ids=lambda page: page.relative_to(ROOT).as_posix())
def test_every_link_to_this_repo_works(page: Path) -> None:
    links = LINK.findall(re.sub(r"`[^`\n]+`", "", prose(page)))
    assert {link: why for link in links if (why := problem(page, link))} == {}


@pytest.mark.parametrize(
    ("link", "why"),
    [
        ("docs/cli.md", "PyPI needs the full URL"),
        (f"{ON_GITHUB}docs/no-such-page.md", "no such file"),
        (f"{ON_GITHUB}docs/cli.md#no-such-heading", "no such heading"),
        ("#no-such-heading", "no such heading"),
        (f"{ON_GITHUB}docs/cli.md#exit-codes", None),
        ("#getting-started", None),
        ("https://example.com/no-such-page", None),
    ],
)
def test_a_link_that_doesnt_work_is_found(link: str, why: str | None) -> None:
    assert problem(ROOT / "README.md", link) == why

"""Reads the URLs git takes for a remote that Python's urlsplit doesn't know."""

import re
from typing import NamedTuple

# As git reads it, the first colon ends the host, so a user name can't hold one. One letter before the colon is a
# Windows drive, and two colons name one of git's helpers, such as ext::
SHORT_FORM = re.compile(r"(?:([^/\\:]*)@)?([^/\\:@]{2,}):(?!:)(.+)")


class ShortForm(NamedTuple):
    user: str | None
    host: str
    path: str


def short_form(url: str) -> ShortForm | None:
    """The parts of SSH's short form of a URL, user@host:path. None for anything else."""
    match = None if "://" in url else SHORT_FORM.fullmatch(url)
    return ShortForm(*match.groups()) if match else None

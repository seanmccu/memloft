"""The memory repo's URL: whether memloft takes it, and whether the repo behind it is private."""

import logging
import re
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen

from memloft.urls import ShortForm, short_form

TIMEOUT_SECONDS = 20
# What a git server answers with, and only if it lets the one asking read the repo
READABLE = "application/x-git-upload-pack-advertisement"

_log = logging.getLogger(__name__)


def url_problem(url: str) -> str | None:
    """Why memloft doesn't take this URL for a memory repo, or None if it does. Never quotes the URL, which may hold a
    secret."""
    if has_credentials(url):
        return "the URL has a user name, password or token in it: take it out, and let git sign in as it usually does"
    short = short_form(url)
    if short and _has_brackets(short):
        return "memloft doesn't take a URL with [ ] in it: write it as ssh://<user>@<host>:<port>/<path>"
    if web_address(url) is None:
        return "the memory repo's URL has to be an HTTPS or SSH one"
    return None


def has_credentials(url: str) -> bool:
    """Whether the URL carries a secret, or could: an HTTPS user name can be a token. An SSH one can't."""
    if "://" not in url:
        short = short_form(url)
        return short is not None and _has_password(short)
    scheme, _, rest = url.partition("://")
    user, at, _ = re.split(r"[/?#]", rest, maxsplit=1)[0].rpartition("@")
    return bool(at) and (":" in user or scheme.lower() != "ssh")


def _has_password(short: ShortForm) -> bool:
    """Whether it was meant as user:password@host. git ends the host at the first colon, so the password is in the
    path."""
    return re.match(r"[^/]*@|.*@[^/]*:", short.path) is not None


def _has_brackets(short: ShortForm) -> bool:
    """Whether it can be git's [user@host:port]:path, where the host doesn't end at the first colon."""
    return re.search(r"[\[\]]", f"{short.user or ''}{short.host}") is not None


def web_address(url: str) -> str | None:
    """The repo's HTTPS address, for an HTTPS or SSH URL, without a user name. None for any other URL."""
    if "://" in url:
        try:
            parts = urlsplit(url)
            host, port = parts.hostname, parts.port
        except ValueError:
            return None
        if parts.scheme not in ("https", "ssh") or parts.query or parts.fragment:
            return None
        path = parts.path
        if host and ":" in host:
            host = f"[{host}]"
        if host and port and parts.scheme == "https":  # an SSH port says nothing about the HTTPS one
            host = f"{host}:{port}"
    else:
        short = short_form(url)
        if short is None:
            return None
        user, host, path = short
        # Stricter than git, which takes almost anything here
        if (
            _has_password(short)
            or _has_brackets(short)
            or (user is not None and not re.fullmatch(r"[^\s@]+", user))
            or re.search(r"\s", host)
            or re.search("[?#]", path)
        ):
            return None
    path = path.strip("/")
    if not host or not path or re.search(r"[\x00-\x20\x7f]", url):
        return None
    return f"https://{host}/{quote(path, safe='/~%')}"


def why_not_private(url: str) -> str | None:
    """None if the repo is private. Otherwise what is wrong: anyone can read it, or there is no telling.

    It asks the way a stranger's git would, with no sign-in. Only an answer of 401, "sign in first", counts as private.
    A repo that isn't there gets that answer too, but then git can't clone or push to it either."""
    address = web_address(url)
    if address is None:
        return f"memloft can't tell whether the memory repo is private: {url_problem(url)}"
    place = f"{address}/info/refs"
    request = Request(f"{place}?service=git-upload-pack", headers={"User-Agent": "git/2 (memloft)"})
    started, result = time.monotonic(), "no answer"
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as answer:
            result = f"HTTP {answer.status}"
            if answer.headers.get_content_type() == READABLE:
                return f"{address} is public: anyone could read your memories. Make it private first"
            reason = "it answered with something other than a git repo"
    except HTTPError as e:
        result = f"HTTP {e.code}"
        if e.code == 401:
            return None
        reason = f"it answered with HTTP {e.code}"
    except (OSError, HTTPException, ValueError) as e:
        reason = str(e)
    finally:
        _log.debug(f"GET {place}: {result} after {time.monotonic() - started:.1f} s")
    return f"memloft can't tell whether the memory repo is private, so it won't use it. It asked {address}: {reason}"

"""Pull requests in the memory repo, through GitHub's gh command. memloft opens them and never merges one."""

import os
import subprocess
import time
from urllib.parse import urlsplit

from memloft import log
from memloft.remote import web_address


class PullRequestError(Exception):
    """gh can't be used for this repo."""


def open_pull_requests(url: str) -> dict[str, str]:
    """The branch and the link of each open pull request in the repo at this URL."""
    listed = _gh(url, "pr", "list", "--state=open", "--limit=1000", "--json=headRefName,url", "--template", _ROWS)
    return dict(line.split("\t") for line in listed.splitlines())


# One line each, so that nothing has to guess what gh's JSON holds
_ROWS = '{{range .}}{{.headRefName}}{{"\\t"}}{{.url}}{{"\\n"}}{{end}}'


def create(url: str, branch: str, base: str, title: str, text: str) -> str:
    """Open a pull request for a branch that is pushed already. Returns its link."""
    said = _gh(
        url, "pr", "create", f"--head={branch}", f"--base={base}", f"--title={title}", "--body-file=-", stdin=text
    )
    return said.splitlines()[-1] if said else ""


def _gh(url: str, *arguments: str, stdin: str = "") -> str:
    address = web_address(url)
    if address is None:
        raise PullRequestError("the memory repo isn't on GitHub")
    host = urlsplit(address).netloc
    # Asked first, because gh sends its question to any host it is given
    _run("auth", "status", "--hostname", host, failure=f"gh isn't signed in to {host}")
    return _run(*arguments, "--repo", address.removesuffix(".git"), stdin=stdin)


def _run(*arguments: str, stdin: str = "", failure: str | None = None) -> str:
    command = ["gh", *arguments]
    started = time.monotonic()
    try:
        done = subprocess.run(
            command,
            input=stdin.encode(),
            capture_output=True,
            env={**os.environ, "GH_PROMPT_DISABLED": "1", "NO_COLOR": "1"},
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as e:
        log.ran(command, "not found", started)
        raise PullRequestError("GitHub's gh command isn't installed, or isn't on the PATH") from e
    log.ran(command, f"exit {done.returncode}", started)
    if done.returncode:
        raise PullRequestError(failure or f"gh failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    return done.stdout.decode("utf-8", "replace").strip()

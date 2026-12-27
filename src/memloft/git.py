"""Runs git, and reads what it says about the paths sessions started in."""

import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from memloft import files, log
from memloft.projects import Checkout, Location, Reason

# Set inside a git hook, where they would point git at the hook's repo instead of the folder asked about
HOOK_VARIABLES = {
    "GIT_DIR",
    "GIT_WORK_TREE",
    "GIT_COMMON_DIR",
    "GIT_INDEX_FILE",
    "GIT_OBJECT_DIRECTORY",
    "GIT_NAMESPACE",
    "GIT_PREFIX",
}

# How many git commands run side by side
AT_A_TIME = 8

# A line of git remote --verbose. A partial clone has its filter in brackets at the end.
FETCH_URL = re.compile(r"([^\t]+)\t(.+) \(fetch\)(?: \[.*\])?")


class GitError(Exception):
    """git can't be run."""


class NoAnswer(GitError):
    """git got no answer in time from another computer, such as the memory repo's."""


# How long a git command that reaches the memory repo may take. A fetch or push of memories, which are small text
# files, takes a few seconds. Without a limit, a repo address that doesn't answer, as on a network that drops what it
# can't send, would stall each session start until the agent stops its hook, after a minute.
NETWORK_SECONDS = 20


class Finder:
    """Finds the checkouts around paths. Starting git is slow, above all on Windows, so it runs for several paths at a
    time, and each checkout is asked for its remote only once."""

    def __init__(self) -> None:
        self._remotes: dict[str, str | None] = {}

    def look(self, paths: Iterable[str]) -> dict[str, Location]:
        """What is at each path. If it is gone, the checkout around it is still found: a deleted worktree inside a
        checkout says where that checkout is."""
        nearest = {path: _nearest_folder(path) for path in paths}
        folders = list(dict.fromkeys(folder for folder in nearest.values() if folder))
        roots = dict(zip(folders, _several(_root, folders), strict=True))
        remotes = self.remotes({found[0]: folder for folder, found in roots.items() if found})

        def location(path: str, folder: str | None) -> Location:
            exists = folder == path
            found = roots[folder] if folder else None
            if found is None:
                return Location(exists, None)
            root, part = found
            return Location(exists, Checkout(root, remotes[root]), part)

        return {path: location(path, folder) for path, folder in nearest.items()}

    def remotes(self, checkouts: Mapping[str, str]) -> dict[str, str | None]:
        """The URL of each main checkout's remote. checkouts holds their paths, and for each a folder that belongs to
        it, where git is asked."""
        new = [root for root in checkouts if root not in self._remotes]
        urls = _several(_remote_url, [checkouts[root] for root in new])
        self._remotes.update(zip(new, urls, strict=True))
        return {root: self._remotes[root] for root in checkouts}


def look(path: str) -> Location:
    """What is at one path."""
    return Finder().look([path])[path]


def _several[T](ask: Callable[[str], T], folders: Sequence[str]) -> list[T]:
    """What ask says about each folder, asked about several at a time."""
    with ThreadPoolExecutor(AT_A_TIME) as pool:
        return list(pool.map(ask, folders))


def _nearest_folder(path: str) -> str | None:
    """The path itself if it is a folder, or else the nearest folder around it."""
    if os.path.isdir(path):
        return path
    # Not Path.is_dir: before Python 3.14, it raises PermissionError inside a folder that isn't the user's to read
    return next((str(parent) for parent in Path(path).parents if os.path.isdir(parent)), None)


def _root(folder: str) -> tuple[str, Reason | None] | None:
    """The path of the main checkout a folder belongs to, and which part of it the folder is, if not the root."""
    here = Path(folder)
    answer = _git(here, "rev-parse", "--git-dir", "--git-common-dir", "--show-cdup")
    if answer is None:
        return None
    # In a bare repo there is no third line
    git_dir, common_dir, up = [*answer.split("\n"), ""][:3]
    common = Path(os.path.normpath(here / common_dir))
    if not os.path.samefile(here / git_dir, common):
        return str(common.parent if common.name == ".git" else common), Reason.WORKTREE
    return os.path.normpath(here / up), Reason.SUBFOLDER if up else None


def _remote_url(folder: str) -> str | None:
    """The URL of origin, or of the only remote. With several and no origin, nothing says which one is the project."""
    # One line for fetching and one for pushing, each a name, a tab, the URL and which of the two it is
    lines = (_git(Path(folder), "remote", "--verbose") or "").split("\n")
    urls = {match[1]: match[2] for line in lines if (match := FETCH_URL.fullmatch(line))}
    return urls.get("origin") or (next(iter(urls.values())) if len(urls) == 1 else None)


def tracked(checkout: Path, names: Iterable[str]) -> set[str] | None:
    """Which of these files git has in its index, so the project's own commits carry them. None if checkout isn't one
    with files in it, such as a bare repo."""
    names = list(names)
    # icase: where upper and lower case are the same, a committed claude.local.md is the same file
    answer = _git(checkout, "ls-files", "-z", "--", *(f":(top,icase,literal){name}" for name in names))
    if answer is None or _git(checkout, "rev-parse", "--is-inside-work-tree") != "true":
        return None
    listed = {path.casefold() for path in answer.split("\0")}
    return {name for name in names if name.casefold() in listed}


def hide(checkout: Path, name: str, pattern: str | None = None) -> None:
    """Keep git add from taking a file memloft is about to create: unless the project or the user ignores it already,
    list it, or the pattern it is one of, in the checkout's own .git/info/exclude, which is never committed."""
    if _git(checkout, "check-ignore", "--quiet", "--", name) is not None:
        return
    answer = _git(checkout, "rev-parse", "--git-path", "info/exclude")
    if answer is None:
        raise GitError(f"git can't say where {checkout} keeps its list of ignored files")
    path = checkout / answer
    old = path.read_bytes() if path.exists() else b""
    newline = b"" if not old or old.endswith(b"\n") else b"\n"
    files.replace(path, old + newline + f"/{pattern or name}\n".encode())


def run(
    folder: Path,
    arguments: Sequence[str],
    stdin: bytes = b"",
    environ: Mapping[str, str] = {},
    timeout: float | None = None,
) -> "subprocess.CompletedProcess[bytes]":
    """Run a git command in a folder, whatever it answers. Every git command memloft runs goes through here. It never
    stops to ask for a password: the user's git has to be signed in already.

    A command that takes longer than timeout seconds is stopped, with what it started, and raises NoAnswer."""
    env = {name: value for name, value in os.environ.items() if name not in HOOK_VARIABLES}
    env |= {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "SSH_ASKPASS_REQUIRE": "never", **environ}
    command = ["git", "-C", str(folder), *arguments]
    started = time.monotonic()
    try:
        process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            # Away from the terminal, where ssh would ask for a passphrase. In a group of its own, too, so that what
            # it starts can be stopped with it
            start_new_session=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as e:
        log.ran(command, "not found", started)
        raise GitError("git isn't installed, or isn't on the PATH") from e
    with process:
        try:
            stdout, stderr = process.communicate(stdin, timeout=timeout)
        except subprocess.TimeoutExpired:
            log.ran(command, "no answer", started)
            _stop(process)
            raise NoAnswer(f"git {arguments[0]} got no answer within {timeout:g} seconds") from None
    log.ran(command, f"exit {process.returncode}", started)
    return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)


def _stop(process: "subprocess.Popen[bytes]") -> None:
    """Stop a git command and the programs it started, such as git-remote-https or ssh, which would otherwise keep
    running, and keep its output open."""
    if sys.platform == "win32":
        command = ["taskkill", "/F", "/T", "/PID", str(process.pid)]
        started = time.monotonic()
        done = subprocess.run(command, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log.ran(command, f"exit {done.returncode}", started)
    else:
        os.killpg(process.pid, signal.SIGKILL)
    try:
        process.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()


def _git(folder: Path, *arguments: str) -> str | None:
    """What a git command prints, or None if it fails, as it does outside a checkout."""
    done = run(folder, arguments)
    return os.fsdecode(done.stdout).rstrip("\r\n") if done.returncode == 0 else None

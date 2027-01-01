import io
import itertools
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

import pytest

from memloft import files, lock, log, machine_sync, setup
from memloft.agents import CLAUDE
from memloft.home import Home
from memloft.machine_sync import Outlook, Report, Scope, State
from memloft.manifest import Manifest
from memloft.notes import gather
from memloft.sync import Result, sync_own_file, sync_project
from memloft.trees import Tree
from memloft.working_copy import WorkingCopy, git

URL = "https://example.com/you/memories.git"
APP = "github.com/you/app"
NOW = datetime(2026, 12, 14, 18, 30, tzinfo=UTC)

# What a later memloft could keep in the memory repo, by the rules in docs/design.md ("Adding to the layout"). This one
# knows none of it. The second versions and the notes that are the same are what it would act on if it did.
LATER = {
    path: b"from a later memloft\r\n" + path.encode() + b"\n"
    for path in (
        "codex/home/AGENTS.md",
        "codex/home/AGENTS.conflict-0123456789ab.md",
        "codex/repos/github.com/you/app/memory/build.md",
        "codex/repos/github.com/you/app/memory/build.conflict-0123456789ab.md",
        "later-agents/home/skills/release/SKILL.md",
        "later-agents/home/skills/release/run.sh",
        "claude-code/home/agent-memory/reviewer/MEMORY.md",
        "claude-code/home/agent-memory/reviewer/style.md",
        "claude-code/home/agent-memory/reviewer/style.conflict-0123456789ab.md",
        "claude-code/repos/github.com/you/app/agent-memory-local/reviewer/build.md",
        "claude-code/repos/github.com/you/app/instances/reviewer/notes/build.md",
        "claude-code/repos/github.com/you/app/instances/reviewer/notes/build.conflict-0123456789ab.md",
        "claude-code/repos/github.com/you/app/instances/reviewer/settings.json",
    )
} | {f"{agent}/.gitattributes": b"* -text\n" for agent in ("codex", "later-agents")}


class Terminal(io.StringIO):
    """A terminal that remembers what was written to it."""

    def isatty(self) -> bool:
        return True

    def steps(self) -> list[str]:
        """What memloft showed it was doing, without the time, and each step once."""
        shown = re.findall(r"\rmemloft: ([^\r\n]*)\.\.\. (?:\d+m )?\d+s", self.getvalue())
        return [step for at, step in enumerate(shown) if at == 0 or step != shown[at - 1]]

    def screen(self) -> str:
        """What is left to see: after a \\r, new text goes over the old."""
        lines = []
        for written in self.getvalue().split("\n"):
            line = ""
            for text in written.split("\r"):
                line = text + line[len(text) :]
            lines.append(line.rstrip())
        return "\n".join(lines).rstrip("\n")


@pytest.fixture(autouse=True)
def nothing_hidden(monkeypatch: pytest.MonkeyPatch) -> None:
    """What one test keeps out of the log is nothing to the next."""
    monkeypatch.setattr(log, "_hidden", [])


@pytest.fixture(autouse=True)
def only_the_tests_git_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """git reads none of the user's own settings, and stops looking for a checkout at the test's folder."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))  # where the user's own git/ignore is, with Claude Code's line
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))


@pytest.fixture
def logged() -> Iterator[Callable[[], str]]:
    """What memloft has logged so far in this test, as its log has it."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(log.Formatter())
    logger = logging.getLogger("memloft")
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    yield stream.getvalue
    logger.removeHandler(handler)
    logger.setLevel(logging.NOTSET)


@pytest.fixture
def silent() -> Iterator[str]:
    """The URL of a repo on a computer that takes the connection and then never answers, as a network can that drops
    what it can't send."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        yield f"http://127.0.0.1:{server.getsockname()[1]}/memories.git"


@contextmanager
def locked(folder: Path) -> Iterator[None]:
    """Make this a folder that the user may not look into, for as long as the test needs it. It can't be empty. Skips
    the test for a user who can look into every folder, such as root."""
    inside = next(folder.iterdir())
    _lock(folder, on=True)
    try:
        if os.path.exists(inside):
            pytest.skip("this user can look into every folder")
        yield
    finally:
        _lock(folder, on=False)


def _lock(folder: Path, *, on: bool) -> None:
    if sys.platform == "win32":  # everyone is denied its list of files, and the size and times of what is in it
        change = ("/deny", "*S-1-1-0:(OI)(CI)(RD,RA)") if on else ("/remove:d", "*S-1-1-0")
        subprocess.run(["icacls", str(folder), *change], check=True, capture_output=True)
    else:
        folder.chmod(0 if on else 0o700)


def push_link(copy: WorkingCopy, path: str, target: Path) -> None:
    """Put a link in the memory repo, in place of what is at the path. git's index takes one on every system."""
    text = copy.path.with_name("target")
    text.write_text(target.as_posix(), encoding="utf-8", newline="")
    blob = git(copy.path, "hash-object", "-w", "--no-filters", "--", str(text))
    text.unlink()
    git(copy.path, "update-index", "--add", "--replace", "--cacheinfo", f"120000,{blob},{path}")
    identity = ("-c", "user.name=a", "-c", "user.email=a@b", "-c", "commit.gpgSign=false")
    git(copy.path, *identity, "commit", "--quiet", "-m", "A link")
    copy.push(private)


def private(_: str) -> str | None:
    return None


def put(folder: Path, name: str, text: bytes = b"") -> None:
    """Write a file at a path in a folder, making the folders in the path."""
    (folder / name).parent.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(text)


def contents(folder: Path) -> dict[str, bytes]:
    """Every file in a folder, by its path in it."""
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def link(path: Path, target: Path) -> None:
    """A link to a folder: a junction on Windows, where not every user can make symbolic links."""
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(path), str(target)], check=True, capture_output=True)
    else:
        path.symlink_to(target)


def crash_on_write(monkeypatch: pytest.MonkeyPatch, number: int) -> None:
    """Make the nth write of a file fail, as if the disk were full."""
    real, calls = files.replace, itertools.count(1)

    def failing(path: Path, content: bytes) -> None:
        if next(calls) == number:
            raise OSError("the disk is full")
        real(path, content)

    monkeypatch.setattr(files, "replace", failing)


class Machine:
    """A user's home folder, set up with the memory repo, with one or more checkouts of one project."""

    def __init__(self, user: Path, *folders: str, first: bool = False, copy: Path | None = None) -> None:
        """copy is the home folder of a machine that is set up already, to start from instead."""
        self.home = Home(user)
        self.name = user.name
        self.scope = Scope({APP: list(folders or ("app",))})
        if copy:
            shutil.copytree(copy, user)
            return
        user.mkdir()
        if first:
            notes = gather(self.home.claude_projects, {})
            config = self.home.config
            setup.init(self.home, URL, config, machine=self.name, why_not_private=private, gather=lambda: notes)
        else:
            setup.join(self.home, URL, self.home.config, why_not_private=private)
        self.sync()

    def sync(self, check: Callable[[str], str | None] | None = None) -> Report:
        copy = machine_sync.open_repo(self.home, URL)
        return machine_sync.sync(
            self.home, copy, self.scope, machine=self.name, why_not_private=check or private, now=lambda: NOW
        )

    def state(self) -> State:
        return machine_sync.state(self.home, machine_sync.open_repo(self.home, URL), self.scope, machine=self.name)

    def look_ahead(self) -> Outlook:
        return machine_sync.look_ahead(self.home, machine_sync.open_repo(self.home, URL), self.scope)

    def memory(self, folder: str = "app") -> Path:
        return self.home.claude_projects / folder / "memory"

    def put(self, name: str, text: str | None, folder: str = "app") -> None:
        path = self.memory(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if text is None:
            path.unlink(missing_ok=True)
        else:
            path.write_bytes(text.encode())

    @property
    def claude_md(self) -> dict[str, str]:
        return {path.name: path.read_bytes().decode() for path in self.home.claude.glob("*.md")}

    def files(self, folder: str = "app") -> dict[str, str]:
        return {path.name: path.read_bytes().decode() for path in self.memory(folder).glob("*")}

    def notes(self, folder: str = "app") -> dict[str, str]:
        return {name: text for name, text in self.files(folder).items() if name != "MEMORY.md"}


class Claude:
    """A user's ~/.claude, with one checkout's notes, that syncs with a working copy of the memory repo.

    tree is the folder of the user's own files that it syncs with them: ~/.claude/rules or ~/.claude/skills. None is
    ~/.claude/CLAUDE.md alone."""

    def __init__(self, root: Path, repo: Path, tree: Tree | None = None) -> None:
        self.claude, self.repo, self.tree = root / ".claude", repo, tree
        self.claude.mkdir(parents=True)
        if tree is not None:
            self.folder.mkdir(parents=True)
        self.manifest = Manifest("url")

    @property
    def folder(self) -> Path:
        assert self.tree is not None
        return self.claude / self.tree.name

    @property
    def file(self) -> Path:
        """~/.claude/CLAUDE.md."""
        return self.claude / "CLAUDE.md"

    @property
    def memory(self) -> Path:
        return self.claude / "projects" / "app" / "memory"

    def put(self, name: str, text: bytes = b"") -> None:
        (self.folder / name).parent.mkdir(parents=True, exist_ok=True)
        (self.folder / name).write_bytes(text)

    def sync(self) -> Result:
        if self.tree is None:
            manifest, result = sync_own_file(CLAUDE, self.claude, self.repo, self.manifest)
        else:
            manifest, result = self.tree.sync(self.claude, self.repo, self.manifest)
        self.manifest, _ = sync_project(self.claude / "projects", self.repo, APP, ["app"], manifest)
        return result

    def files(self) -> dict[str, bytes]:
        """The files directly in ~/.claude."""
        return {path.name: path.read_bytes() for path in self.claude.glob("*") if path.is_file()}

    def own(self) -> dict[str, bytes]:
        """The files in the folder of the user's own files, by their path in it."""
        return {p.relative_to(self.folder).as_posix(): p.read_bytes() for p in self.folder.rglob("*") if p.is_file()}


@pytest.fixture
def tree() -> Tree | None:
    """The folder of the user's own files that this test file's machines sync: RULES or SKILLS, in the test files of
    those. None is ~/.claude/CLAUDE.md alone."""
    return None


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return tmp_path / "repo"


@pytest.fixture
def stored(repo: Path, tree: Tree | None) -> Path:
    """The folder of the user's own files in the memory repo's working copy."""
    assert tree is not None
    return repo / tree.pair.repo


@pytest.fixture
def one(tmp_path: Path, repo: Path, tree: Tree | None) -> Claude:
    return Claude(tmp_path / "one", repo, tree)


@pytest.fixture
def two(tmp_path: Path, repo: Path, tree: Tree | None) -> Claude:
    return Claude(tmp_path / "two", repo, tree)


def memory_repo(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty memory repo in this folder. git reaches it at URL, with settings a user could have that would get in
    memloft's way: no name or email, line endings changed, every note ignored, commits signed. And it runs as if from a
    git hook."""
    bare = folder / "remote.git"
    ignore = folder / "ignore"
    ignore.write_text("*.md\n")
    config = folder / "gitconfig"
    config.write_text(
        f'[url "{bare.as_posix()}"]\n\tinsteadOf = {URL}\n'
        f"[core]\n\tautocrlf = true\n\texcludesFile = {ignore.as_posix()}\n"
        "[commit]\n\tgpgSign = true\n[gpg]\n\tprogram = no-such-program\n[user]\n\tuseConfigOnly = true\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=trunk", str(bare)], check=True)
    monkeypatch.setenv("GIT_DIR", str(folder / "elsewhere"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(folder / "elsewhere" / "index"))
    return bare


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty memory repo, as memory_repo makes it."""
    return memory_repo(tmp_path, monkeypatch)


@pytest.fixture(scope="session")
def set_up(tmp_path_factory: pytest.TempPathFactory, worker_id: str) -> Path:
    """A memory repo and two machines that are set up with it. Setting them up starts git about 30 times, which is slow
    on Windows, so it happens once, for all of pytest's workers, and each test gets a copy."""
    base = tmp_path_factory.getbasetemp()
    # Each worker has a folder of its own in the run's
    folder = (base if worker_id == "master" else base.parent) / "set-up"
    done = folder / "done"
    with lock.hold(folder.with_suffix(".lock")):
        if not done.exists():
            folder.mkdir()
            with pytest.MonkeyPatch.context() as patch:
                memory_repo(folder, patch)
                Machine(folder / "first", first=True)
                Machine(folder / "second")
            done.touch()
    return folder


@pytest.fixture
def first(set_up: Path, remote: Path, tmp_path: Path) -> Machine:
    shutil.copytree(set_up / "remote.git", remote, dirs_exist_ok=True)
    return Machine(tmp_path / "first", copy=set_up / "first")


@pytest.fixture
def second(set_up: Path, first: Machine, tmp_path: Path) -> Machine:
    return Machine(tmp_path / "second", copy=set_up / "second")

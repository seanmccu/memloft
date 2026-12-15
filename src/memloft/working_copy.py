"""memloft's working copy of the memory repo, and everything it asks git to do there."""

import json
import os
import shutil
import stat
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from memloft.git import REPO_VARIABLES, GitError

# Set inside a git hook, where they would point git at the hook's repo
HOOK_VARIABLES = REPO_VARIABLES | {"GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_NAMESPACE", "GIT_PREFIX"}

LAYOUT = 1
# Says the repo is memloft's, and which layout it has
MARKER = "memloft.json"
LAYOUT_FILES = {
    MARKER: (json.dumps({"layout": LAYOUT}) + "\n").encode(),
    # Notes are kept byte for byte: git may not change their line endings
    "claude-code/.gitattributes": b"* -text\n",
}


@dataclass(frozen=True)
class WorkingCopy:
    path: Path

    def clone(self, url: str) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # longpaths: a project's path in the repo and a long note name can pass Windows' old limit of 260 characters
        settings = ["-c", "core.longpaths=true", "-c", "core.autocrlf=false"]
        git(self.path.parent, "clone", "--quiet", *settings, "--", url, str(self.path))

    def url(self) -> str:
        """The URL it was cloned from."""
        return git(self.path, "config", "--get", "remote.origin.url")

    def has_layout(self) -> bool:
        """Whether the repo holds memloft's layout. Raises GitError for one this memloft can't read."""
        marker = self.path / MARKER
        if not marker.is_file():
            if (self.path / "claude-code").exists():
                raise GitError(f"the memory repo has a claude-code folder but no {MARKER}, so memloft didn't make it")
            return False
        try:
            layout = json.loads(marker.read_bytes())["layout"]
        except (ValueError, KeyError, TypeError) as e:
            raise GitError(f"the memory repo's {MARKER} isn't one memloft wrote") from e
        if layout != LAYOUT:
            raise GitError(f"the memory repo has layout {layout}, and this memloft knows {LAYOUT}: update memloft")
        return True

    def commit(self, files: Mapping[str, bytes | None], message: str, machine: str) -> None:
        """Write files, or delete those that are None, and commit that. The history says which machine it was, not who:
        the user's own name and email aren't needed, and a host can refuse a push that shows a private email."""
        for name, data in files.items():
            path = self.path / name
            if data is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        # --force: the user's own global ignore rules are for their projects
        git(self.path, "add", "--force", "--all", "--", *sorted({name.split("/")[0] for name in files}))
        who = {"NAME": machine, "EMAIL": "memloft@localhost"}
        identity = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in who.items()}
        git(self.path, "-c", "commit.gpgSign=false", "commit", "--quiet", "--message", message, **identity)

    def push(self, why_not_private: Callable[[str], str | None]) -> None:
        """Push, after checking that the repo is private. Every push goes through here, so none skips the check."""
        # The URLs git really pushes to, which the user's git settings can change
        for url in git(self.path, "remote", "get-url", "--push", "--all", "origin").splitlines():
            problem = why_not_private(url)
            if problem:
                raise GitError(problem)
        git(self.path, "push", "--quiet", "--set-upstream", "origin", "HEAD")

    def branch(self) -> str:
        """The branch that is checked out. After a clone, the memory repo's main one."""
        return git(self.path, "symbolic-ref", "--short", "HEAD")

    def start_branch(self, name: str) -> None:
        git(self.path, "switch", "--quiet", "--create", name)

    def unmerged(self, prefix: str) -> list[str]:
        """The memory repo's branches whose name starts with prefix and that hold a commit this one doesn't."""
        return git(
            self.path,
            "for-each-ref",
            "--no-merged=HEAD",
            "--format=%(refname:lstrip=3)",
            f"refs/remotes/origin/{prefix}*",
        ).split()

    def is_pushed(self) -> bool:
        """Whether the remote has the last commit."""
        git(self.path, "fetch", "--quiet", "origin")
        return bool(git(self.path, "for-each-ref", "--contains", "HEAD", "refs/remotes/origin"))

    def delete(self) -> None:
        """Delete the folder, if it is there."""

        def make_writable(_: object, path: str, __: object) -> None:
            # git makes its objects read-only, and Windows doesn't delete a read-only file
            os.chmod(path, stat.S_IWRITE)
            os.unlink(path)

        if self.path.exists():
            shutil.rmtree(self.path, onexc=make_writable)


def real_url(url: str) -> str:
    """The URL git uses for url, after the user's url.<base>.insteadOf settings."""
    return git(Path.cwd(), "ls-remote", "--get-url", "--", url)


def git(folder: Path, *arguments: str, **environ: str) -> str:
    """What a git command prints. If it fails, raises GitError with what git said. It never stops to ask for a
    password: the user's git has to be signed in already."""
    env = {name: value for name, value in os.environ.items() if name not in HOOK_VARIABLES}
    env |= {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "SSH_ASKPASS_REQUIRE": "never", **environ}
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), *arguments],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env=env,
            encoding="utf-8",
            errors="replace",
            # Away from the terminal, where ssh would ask for a passphrase
            start_new_session=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as e:
        raise GitError("git isn't installed, or isn't on the PATH") from e
    if done.returncode:
        raise GitError(f"git {arguments[0]} failed: {done.stderr.strip() or f'exit code {done.returncode}'}")
    return done.stdout.rstrip("\r\n")

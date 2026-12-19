"""memloft's working copy of the memory repo, and everything it asks git to do there."""

import json
import os
import shutil
import stat
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from memloft.agents import CLAUDE_CODE
from memloft.files import any_length
from memloft.git import HOOK_VARIABLES, GitError

LAYOUT = 1
# Says the repo is memloft's, and which layout it has
MARKER = "memloft.json"
# Everything memloft syncs is in here
FOLDER = CLAUDE_CODE.name
LAYOUT_FILES = {
    MARKER: (json.dumps({"layout": LAYOUT}) + "\n").encode(),
    # memloft gives files Linux line endings itself: git may not change them
    f"{FOLDER}/.gitattributes": b"* -text\n",
}
# The memory repo's branch, as of the last fetch
UPSTREAM = "@{upstream}"


@dataclass(frozen=True)
class WorkingCopy:
    path: Path

    @property
    def files(self) -> Path:
        """The same folder, for opening the files in it. git gets path."""
        return any_length(self.path)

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
            if (self.path / FOLDER).exists():
                raise GitError(f"the memory repo has a {FOLDER} folder but no {MARKER}, so memloft didn't make it")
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
            path = self.files / name
            if data is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        self._stage(*sorted({name.split("/")[0] for name in files}))
        self._commit(message, machine)

    def commit_changes(self, message: str, machine: str) -> bool:
        """Commit whatever is different in memloft's folder. Returns whether anything was."""
        self._forget_old_case()
        self._stage(FOLDER)
        if not git(self.path, "diff", "--cached", "--name-only"):
            return False
        self._commit(message, machine)
        return True

    def _forget_old_case(self) -> None:
        """Take files that were renamed only in upper and lower case out of git's index under their old name.

        Windows and macOS find a file under either name, so git thinks the old one is still there, and staging
        everything doesn't record the rename."""
        listed = _run(self.path, ["ls-files", "-z", "--", FOLDER]).decode("utf-8", "surrogateescape")
        known = {name for name in listed.split("\0") if name}
        found = {path.relative_to(self.files).as_posix() for path in (self.files / FOLDER).rglob("*") if path.is_file()}
        new_names = {name.casefold() for name in found - known}
        # If git knows both names, they are two files in the memory repo, though only one can be here: both stay
        old_names = [name for name in known - found if name.casefold() in new_names]
        if old_names:
            names = "".join(f"{name}\0" for name in old_names).encode("utf-8", "surrogateescape")
            _run(self.path, ["update-index", "--force-remove", "-z", "--stdin"], names)

    def _stage(self, *names: str) -> None:
        # --force: the user's own global ignore rules are for their projects
        git(self.path, "add", "--force", "--all", "--", *names)

    def _commit(self, message: str, machine: str) -> None:
        who = {"NAME": machine, "EMAIL": "memloft@localhost"}
        identity = {f"GIT_{role}_{key}": value for role in ("AUTHOR", "COMMITTER") for key, value in who.items()}
        git(self.path, "commit", "--quiet", "--no-gpg-sign", "--message", message, **identity)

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

    def fetch(self) -> None:
        """Get what the memory repo holds now. The files in the working copy stay as they are."""
        # --prune: without it, a memory repo that was emptied would still seem to hold what it held before
        git(self.path, "fetch", "--quiet", "--prune", "origin")

    def pull(self) -> str:
        """Make the working copy exactly what the memory repo holds now. Returns the memory repo's last commit.

        This drops what a sync that failed left here. Nothing is lost: it all came from this machine's own files, and
        the next sync takes it from there again."""
        self.fetch()
        last = self.upstream()
        git(self.path, "reset", "--quiet", "--hard", last)
        # -x: a file the user's own ignore rules cover too
        git(self.path, "clean", "--quiet", "-ffdx")
        if not self.has_layout():
            raise GitError("the memory repo no longer holds memloft's layout")
        return last

    def upstream(self) -> str:
        """The memory repo's last commit, as of the last fetch."""
        try:
            return git(self.path, "rev-parse", "--verify", UPSTREAM)
        except GitError:
            branch = self.branch()
            if git(self.path, "for-each-ref", f"refs/remotes/origin/{branch}"):
                raise
        # Going on would push all of the old history, also what somebody started the repo over to be rid of
        raise GitError(
            f"the memory repo is empty, or no longer has the branch {branch} that this machine synced with. To start "
            f"again, delete the folder {self.path} and run memloft init, or memloft join if another machine has "
            "already set the repo up again. No note is lost"
        )

    def has_commit(self, commit: str) -> bool:
        """Whether a commit is in the memory repo's history, as of the last fetch."""
        last = self.upstream()
        if commit == last:
            return True
        # Asked this way, git doesn't fail for a commit it never had, or no longer has
        about = _run(self.path, ["cat-file", "--batch-check"], f"{commit}\n".encode())
        if not about.startswith(f"{commit} commit ".encode()):
            return False
        return not git(self.path, "rev-list", "--max-count=1", commit, f"^{last}")

    def stored(self, folders: Iterable[str], trees: Iterable[str] = ()) -> dict[str, dict[str, bytes | None]]:
        """What the memory repo held at the last fetch: the files directly in each folder, None for one that isn't a
        regular file. Of each of the trees, the files in folders inside it too, by their path in it.

        It reads git's own record, not the files in the working copy, which a sync may be changing."""
        trees = list(trees)
        wanted = {folder: dict[str, bytes | None]() for folder in (*folders, *trees)}
        blobs: list[tuple[str, str, str]] = []
        for line in _run(self.path, ["ls-tree", "-r", "-z", UPSTREAM, "--", f"{FOLDER}/"]).split(b"\0"):
            if not line:
                continue
            about, _, path = line.decode("utf-8", "surrogateescape").partition("\t")
            mode, _, blob = about.split(" ")
            folder, _, name = path.rpartition("/")
            for tree in trees:
                if path.startswith(f"{tree}/"):
                    folder, name = tree, path.removeprefix(f"{tree}/")
            if folder not in wanted:
                continue
            if mode.startswith("100"):
                blobs.append((folder, name, blob))
            else:
                wanted[folder][name] = None
        answer = _run(self.path, ["cat-file", "--batch"], "".join(f"{blob}\n" for *_, blob in blobs).encode())
        at = 0
        for folder, name, _ in blobs:
            # "<id> blob <size>", a line end, the contents, a line end
            start = answer.index(b"\n", at) + 1
            at = start + int(answer[at:start].split()[2])
            wanted[folder][name] = answer[start:at]
            at += 1
        return wanted

    def is_pushed(self) -> bool:
        """Whether the remote has the last commit."""
        self.fetch()
        return bool(git(self.path, "for-each-ref", "--contains", "HEAD", "refs/remotes/origin"))

    def delete(self) -> None:
        """Delete the folder, if it is there."""

        def make_writable(_: object, path: str, __: object) -> None:
            # git makes its objects read-only, and Windows doesn't delete a read-only file
            os.chmod(path, stat.S_IWRITE)
            os.unlink(path)

        if self.path.exists():
            shutil.rmtree(self.files, onexc=make_writable)


def real_url(url: str) -> str:
    """The URL git uses for url, after the user's url.<base>.insteadOf settings."""
    return git(Path.cwd(), "ls-remote", "--get-url", "--", url)


def git(folder: Path, *arguments: str, **environ: str) -> str:
    """What a git command prints, as text. If it fails, raises GitError with what git said."""
    return _run(folder, arguments, environ=environ).decode("utf-8", "replace").replace("\r\n", "\n").rstrip("\n")


def _run(folder: Path, arguments: Sequence[str], stdin: bytes = b"", environ: Mapping[str, str] = {}) -> bytes:
    """What a git command prints. It never stops to ask for a password: the user's git has to be signed in already."""
    env = {name: value for name, value in os.environ.items() if name not in HOOK_VARIABLES}
    env |= {"GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never", "SSH_ASKPASS_REQUIRE": "never", **environ}
    try:
        done = subprocess.run(
            ["git", "-C", str(folder), *arguments],
            input=stdin,
            capture_output=True,
            env=env,
            # Away from the terminal, where ssh would ask for a passphrase
            start_new_session=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except FileNotFoundError as e:
        raise GitError("git isn't installed, or isn't on the PATH") from e
    if done.returncode:
        said = done.stderr.decode("utf-8", "replace").strip()
        raise GitError(f"git {arguments[0]} failed: {said or f'exit code {done.returncode}'}")
    return done.stdout

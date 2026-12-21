"""The private repo on GitHub that a run with --github uses as the memory repo: one for the whole run, which the run
makes with the user's gh sign-in and empties before each scenario. The run never deletes it: gh's sign-in needs the
delete_repo scope for that, which the maintainer's leaves out on purpose. It says how instead."""

import json
import os
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

PREFIX = "memloft-live-test-"
# What gh would read as a sign-in, besides its own config folder. The test leaves them out, as it does for the world
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")


def config_folder() -> Path:
    """Where gh keeps its settings and sign-in, as gh help environment says. Found before the test swaps the home
    folder, as gh looks in it."""
    if os.environ.get("GH_CONFIG_DIR"):
        return Path(os.environ["GH_CONFIG_DIR"])
    if os.environ.get("XDG_CONFIG_HOME"):
        return Path(os.environ["XDG_CONFIG_HOME"]) / "gh"
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "GitHub CLI"
    return Path.home() / ".config" / "gh"


@dataclass(frozen=True)
class GitHub:
    """A private repo on GitHub, and the gh that reaches it."""

    owner: str
    name: str
    gh: str  # the gh command
    config: Path  # gh's config folder

    @property
    def full_name(self) -> str:
        return f"{self.owner}/{self.name}"

    @property
    def url(self) -> str:
        return f"https://github.com/{self.full_name}.git"

    @property
    def settings(self) -> str:
        """The page with "Delete this repository" on it."""
        return f"https://github.com/{self.full_name}/settings"

    def env(self) -> dict[str, str]:
        """What gh needs to find its sign-in in a home folder of the test's: its own config folder. Never a token."""
        return {"GH_CONFIG_DIR": str(self.config)}

    def credential_helper(self) -> str:
        """git's credential helper that asks gh, as gh auth setup-git writes it."""
        return f"!'{Path(self.gh).as_posix()}' auth git-credential"

    def pull_requests(self) -> list[tuple[str, str, str]]:
        """The open pull requests in the repo: each one's branch, the branch it is into, and its link."""
        listed = _gh(
            self.gh, "pr", "list", "--repo", self.full_name, "--state", "open", "--json", "headRefName,baseRefName,url"
        )
        return [(each["headRefName"], each["baseRefName"], each["url"]) for each in json.loads(listed or "[]")]

    def empty(self, git_env: dict[str, str]) -> None:
        """Start the repo over, empty of memloft's files, as memloft init finds an empty repo: main is one commit with
        no files, with no history before it, and every other branch is deleted, which closes its pull requests. git_env
        signs in through gh."""
        with tempfile.TemporaryDirectory(prefix="memloft-live-empty-", ignore_cleanup_errors=True) as folder:

            def git(*arguments: str) -> str:
                done = subprocess.run(
                    ["git", *arguments], cwd=folder, env=git_env, capture_output=True, encoding="utf-8"
                )
                if done.returncode:
                    raise SystemExit(f"couldn't empty {self.url}: git {arguments[0]} said:\n{done.stderr.strip()}")
                return done.stdout

            git("init", "-q", "-b", "main", ".")
            git("commit", "-q", "--allow-empty", "-m", "An empty memory repo for memloft's live test")
            git("push", "-q", "--force", self.url, "HEAD:refs/heads/main")
            heads = [line.split("\t")[1] for line in git("ls-remote", "--heads", self.url).splitlines()]
            others = [f":{head}" for head in heads if head != "refs/heads/main"]
            if others:
                git("push", "-q", self.url, *others)


def _gh(gh: str, *arguments: str) -> str:
    env = {name: value for name, value in os.environ.items() if name not in TOKENS} | {
        "GH_PROMPT_DISABLED": "1",
        "GH_NO_UPDATE_NOTIFIER": "1",
        "NO_COLOR": "1",
        "GH_CONFIG_DIR": str(config_folder()),
    }
    done = subprocess.run([gh, *arguments], env=env, capture_output=True, encoding="utf-8")
    if done.returncode:
        raise SystemExit(f"gh {' '.join(arguments[:2])} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def make() -> GitHub:
    """Make a new private repo, under the account gh is signed in to, with a name of its own. Names it first, so that
    the user knows what to delete even if making it fails halfway."""
    gh = shutil.which("gh")
    if gh is None:
        raise SystemExit("--github needs GitHub's gh command, signed in: install it, then run gh auth login")
    owner = _gh(gh, "api", "user", "--jq", ".login")
    letters = "".join(secrets.choice(string.ascii_lowercase) for _ in range(4))
    repo = GitHub(owner, f"{PREFIX}{datetime.now(UTC):%Y%m%d-%H%M%S}-{letters}", gh, config_folder())
    print(f"The memory repo: {repo.full_name}, a new private repo on GitHub", flush=True)
    _gh(gh, "repo", "create", repo.full_name, "--private", "--description", "memloft's live test. Delete it.")
    return repo


def say_how_to_delete(repo: GitHub) -> None:
    print(
        f"\nThe run made the private repo https://github.com/{repo.full_name} and leaves it there. Delete it under "
        f'"Delete this repository" on {repo.settings}, or with:\n  gh repo delete {repo.full_name}\n'
        "which needs gh's delete_repo scope.",
        flush=True,
    )

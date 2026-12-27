"""What every live test needs: two throwaway machines with a clone of a project each, their memory repo, the memloft
each one runs as a command, a logger of the requests to the model, what an agent session gives back, and the report."""

import contextlib
import http.client
import http.server
import io
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.parse
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from github_repo import GitHub

# This checkout
ROOT = Path(__file__).resolve().parents[2]
URL = "https://example.com/you/memories.git"
# The project both machines have a clone of, as its clones' remote. git sends the memory repo's URL to a folder, and
# the clones are made from the project's folder, so nothing goes over the network
PROJECT_URL = "https://example.com/you/project.git"
# The skill another agent wrote, in the first machine's shared folder before setup
HARBOR = "harbor-word"

# memloft, as the Python that runs this has it: this checkout's, or one that install() made. With the memory repo in a
# folder, it leaves out only the check that the repo is private, which can't ask a folder; with --github it is all
# there. It notes each time it runs, so that a test can tell that an agent's hooks ran it, and not a memloft the user
# installed, and what each hook answered, which is what the agent passes on to the model and the user. 0.1.0 has
# cli.why_not_private too
SHIM = """import contextlib, io, json, os, pathlib, sys
from memloft import cli
folder = pathlib.Path(__file__).parent.parent
with open(folder / "calls.log", "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:2] == ["--as"]:
    home = sys.argv[2]
    os.environ.update(HOME=home, USERPROFILE=home, MEMLOFT_MACHINE_NAME=os.path.basename(home))
    del sys.argv[1:3]
FOLDER_CHECK
if sys.argv[1:3] != ["hooks", "run"]:
    sys.exit(cli.main())
out = io.StringIO()
with contextlib.redirect_stdout(out):
    code = cli.main()
sys.stdout.write(out.getvalue())
with open(folder / "answers.log", "a", encoding="utf-8") as log:
    log.write(json.dumps({"machine": pathlib.Path.home().name, "answer": out.getvalue()}) + "\\n")
sys.exit(code)
"""
FOLDER_CHECK = """repo = folder / "remote.git"
cli.why_not_private = lambda url: None if pathlib.Path(url) == repo else f"{url} isn't the test's memory repo"
"""


@dataclass(frozen=True)
class Memloft:
    """A memloft the machines can run: a Python that imports it, and the release it is, if it is one."""

    python: str
    about: str  # what it is, for the report
    # None for this checkout, a branch, a commit or a wheel. They count as later than every release: the version in
    # pyproject.toml isn't raised until a release, so it can't tell
    release: tuple[int, ...] | None = None

    def lacks(self, needs: str) -> str | None:
        """Why this memloft can't run what needs this one, such as "0.1.0" or "after 0.1.0", or None if it can."""
        oldest, after = needed(needs)
        if self.release is None or (self.release > oldest if after else self.release >= oldest):
            return None
        return f"needs memloft {needs}, and this is {'.'.join(map(str, self.release))}"

    def meets(self, needs: str) -> bool:
        return self.lacks(needs) is None


THIS_CHECKOUT = Memloft(sys.executable, "this checkout")
# What syncs Copilot CLI and shares skills between the agents
BOTH_AGENTS = "after 0.1.0"
# What leaves a log of every run
LOGS = "after 0.2.0"
RELEASE = re.compile(r"\d+(\.\d+)+")


def needed(needs: str) -> tuple[tuple[int, ...], bool]:
    """What a scenario or an agent needs, such as "0.1.0" or "after 0.1.0": the release, and whether it has to be a
    later one. The later of two needs is the larger."""
    release = needs.removeprefix("after ")
    if not RELEASE.fullmatch(release):
        raise ValueError(f"memloft {needs} isn't a release, such as 0.1.0, or after one")
    return tuple(int(part) for part in release.split(".")), needs != release


def install(what: str, folder: Path) -> Memloft:
    """Install a memloft in a venv of its own in folder: a release from PyPI, such as 0.1.0, a branch, tag or commit of
    this repo, or a wheel, such as one uv build makes."""
    uv = os.environ.get("UV") or shutil.which("uv")
    if uv is None:
        raise SystemExit("there is no uv, which installs the memloft to test")
    if RELEASE.fullmatch(what):
        source, about, release = f"memloft=={what}", f"{what} from PyPI", needed(what)[0]
    elif what.endswith(".whl") and Path(what).is_file():
        source, about, release = str(Path(what).resolve()), f"the wheel {Path(what).resolve()}", None
    else:
        git = ["git", "-C", str(ROOT)]
        found = subprocess.run([*git, "rev-parse", "--verify", "--quiet", f"{what}^{{commit}}"], capture_output=True)
        if found.returncode:
            repo = subprocess.run([*git, "rev-parse", "--git-dir"], capture_output=True, encoding="utf-8")
            if repo.returncode:  # such as a worktree that Windows made, in WSL
                raise SystemExit(f"--memloft {what}: git can't read this checkout here: {repo.stderr.strip()}")
            raise SystemExit(f"--memloft {what} is no release, wheel, branch, tag or commit of this repo")
        commit = found.stdout.decode().strip()
        tag = subprocess.run([*git, "rev-parse", "--verify", "--quiet", f"refs/tags/{what}"], capture_output=True)
        tagged = what.startswith("v") and RELEASE.fullmatch(what[1:]) and not tag.returncode
        source, about = str(Path(tempfile.mkdtemp(prefix="source-", dir=folder))), f"{what} at {commit[:12]}"
        release = needed(what[1:])[0] if tagged else None
        archive = subprocess.run([*git, "archive", "--format=tar", commit], capture_output=True, check=True)
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as files:
            files.extractall(source, filter="data")
    venv = Path(tempfile.mkdtemp(prefix="venv-", dir=folder))
    python = venv / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    # Without the project's settings: its exclude-newer would leave out a release younger than 14 days
    for command in (
        [uv, "--no-config", "venv", "--quiet", "--allow-existing", "--python", sys.executable, str(venv)],
        [uv, "--no-config", "pip", "install", "--quiet", "--python", str(python), source],
    ):
        done = subprocess.run(command, cwd=folder, capture_output=True, encoding="utf-8")
        if done.returncode:
            raise SystemExit(f"couldn't install memloft {what}:\n{done.stdout}{done.stderr}")
    # From a folder of its own, so that this checkout's can't be the one it imports
    check = [str(python), "-I", "-c", "import memloft; print(memloft.__file__)"]
    imported = subprocess.run(check, cwd=folder, capture_output=True, encoding="utf-8")
    if not imported.stdout.strip() or not Path(imported.stdout.strip()).resolve().is_relative_to(venv.resolve()):
        raise SystemExit(f"memloft {what} isn't the one its venv imports:\n{imported.stdout}{imported.stderr}")
    return Memloft(str(python), about, release)


def where() -> Path:
    """Where to make the test's folder: outside the user's home folder, since Claude Code reads CLAUDE.md and skills in
    every folder above the one it starts in."""
    if sys.platform == "win32":
        return Path(os.environ.get("SystemDrive", "C:") + os.sep)
    return Path(tempfile.gettempdir())


def isolated(home: Path) -> dict[str, str]:
    """The environment that keeps a program in this home folder, away from the user's own. On Windows that takes
    LOCALAPPDATA too: Copilot CLI unpacks itself into a cache there, and from then on the user's copilot runs the newest
    version in it."""
    return {"HOME": str(home), "USERPROFILE": str(home)} | (
        {"LOCALAPPDATA": str(home / "AppData" / "Local")} if sys.platform == "win32" else {}
    )


def skill(home: Path, folder: str, name: str, word: str) -> None:
    """Write a skill that gives a code word, in a skills folder such as .agents/skills."""
    path = home / folder / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    about = name.split("-")[0]
    text = f"---\nname: {name}\ndescription: Gives the code word of the {about}.\n---\n\nThe code word is {word}.\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def put(file: Path, text: str) -> None:
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text + "\n", encoding="utf-8", newline="\n")


def read(file: Path) -> str:
    return file.read_text(encoding="utf-8") if file.exists() else ""


class ModelLog:
    """Passes each request on to the model, and notes it."""

    def __init__(self, url: str) -> None:
        self.asked: list[str] = []  # the model each chat request names
        self.bodies: list[bytes] = []  # and the requests themselves
        model = urllib.parse.urlsplit(url)
        connect = http.client.HTTPSConnection if model.scheme == "https" else http.client.HTTPConnection
        asked, bodies = self.asked, self.bodies

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                # Copilot CLI asks at an OpenAI-style API, Claude Code at Claude's
                if urllib.parse.urlsplit(self.path).path.endswith(("/completions", "/messages")):
                    asked.append(json.loads(body)["model"])
                    bodies.append(body)
                there = connect(model.netloc, timeout=600)
                passed_on = {"content-type", "anthropic-version", "anthropic-beta"}
                headers = {name: value for name, value in self.headers.items() if name.lower() in passed_on}
                there.request(self.command, self.path, body, {"content-type": "application/json", **headers})
                answer = there.getresponse()
                self.send_response(answer.status)
                self.send_header("content-type", answer.getheader("content-type") or "application/json")
                self.end_headers()
                while part := answer.read1(65536):
                    self.wfile.write(part)
                    self.wfile.flush()

            do_POST = do_GET

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.root = f"http://127.0.0.1:{server.server_port}"
        self.url = f"{self.root}{model.path}"
        threading.Thread(target=server.serve_forever, daemon=True).start()


@dataclass(frozen=True)
class Session:
    """What one agent session gives back."""

    told: str  # what memloft's hooks told the model
    shown: str  # what they told the user, in an agent that shows it
    said: list[str]  # what the model answered, one text for each message
    skills: list[str] | None  # the skills the agent had as it started, if it says


Turn = str | Callable[[], object]


class Agent(Protocol):
    """A coding agent on either machine. What differs between agents is here, so a scenario is written once."""

    name: str  # as memloft's settings name it
    title: str
    instructions: str  # the user's own instructions file, in the home folder
    in_repo: str  # and where it is in the memory repo
    hooks: str  # the file in the home folder that memloft's hooks go in
    skills: str  # the skills folder in the home folder that it reads and memloft shares with the other agent
    other_skills: str  # and the one it doesn't read
    # Whether it shows the user what a hook says. memloft says a conflict once to an agent that does, and to the model
    # of one that doesn't, until memloft sync has shown it
    shows_messages: bool
    needs: str  # the oldest memloft that syncs it, as a scenario says it

    def session(self, home: Path, *turns: Turn) -> Session:
        """Start a session as this machine, send each message, run each thing to call between two of them, and leave."""
        ...


class World:
    """A folder with two machines' home folders, a clone of the test project in each, their memory repo, and the memloft
    each one runs as a command. Both machines have both agents.

    The memory repo is a folder in it, or with --github a private repo on GitHub, emptied for this world. Then repo is a
    copy of it here, which in_repo(), repo_files() and git() fetch before they read it."""

    def __init__(
        self,
        agent_env: Mapping[str, str],
        log: ModelLog,
        memloft: Memloft = THIS_CHECKOUT,
        github: GitHub | None = None,
    ) -> None:
        """agent_env tells the agents which model to use, at the logger. Both machines run this memloft, until use()
        changes one. github is the repo to use instead of a folder."""
        self.log, self.github = log, github
        self.folder = Path(tempfile.mkdtemp(prefix="memloft-live-test-", dir=where()))
        self.pc1, self.pc2 = self.folder / "pc1", self.folder / "pc2"
        self.repo, self.bin = self.folder / "remote.git", self.folder / "bin"
        # The memory repo's URL, as the machines are set up with it
        self.url = github.url if github else URL
        self.sessions = 0  # how many agent sessions ran
        self.cancelled = 0  # and how many of their turns the agent cancelled, which no hook runs after
        self.started_over = 0  # how many times the memory repo was started over
        project = self.folder / "project.git"
        for folder in (self.pc1, self.pc2, self.bin):
            folder.mkdir(parents=True)
        for repo in (self.repo, project):
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(repo)], check=True)
        self._gitconfig(self.folder / "gitconfig")
        # The test's own reads of the memory repo use one without the redirection of repo_out_of_reach()
        self._gitconfig(self.folder / "gitconfig-test")
        self.shim = self.bin / "shim.py"
        self.shim.write_text(SHIM.replace("FOLDER_CHECK\n", "" if github else FOLDER_CHECK), encoding="utf-8")
        self.memlofts: dict[Path, Memloft] = {}
        for home in (self.pc1, self.pc2):
            self.use(home, memloft)
        # Nothing of the user's own setup, and no sign-in but gh's, with --github
        left_out = re.compile(
            r"(MEMLOFT|COPILOT|CLAUDE|ANTHROPIC|XDG)(_.*)?|CLAUDECODE|(GH|GITHUB)(_ENTERPRISE)?_TOKEN|GH_CONFIG_DIR"
            r"|VIRTUAL_ENV",
            re.I,
        )
        self.env = (
            {name: value for name, value in os.environ.items() if not left_out.fullmatch(name)}
            | {
                "PATH": os.pathsep.join([str(self.bin), os.environ["PATH"]]),
                "GIT_CONFIG_GLOBAL": str(self.folder / "gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
            }
            | (github.env() if github else {})
            | dict(agent_env)
            | self._machine(self.pc1)
        )
        if github:
            github.empty(self._test_git_env())
            subprocess.run(["git", "-C", str(self.repo), "remote", "add", "origin", github.url], check=True)
        self._start(project)

    def _gitconfig(self, file: Path, *, instead: str | None = None) -> None:
        """Write the git settings of the world: the memory repo's URL leads to its folder, or with --github, git signs
        in to GitHub through gh, and to nothing else. instead is where the URL leads instead, if anywhere."""
        lines = ["[user]", "\tname = Test", "\temail = test@example.com"]
        target = instead or (None if self.github else self.repo.as_posix())
        if target:
            lines += [f'[url "{target}"]', f"\tinsteadOf = {self.url}"]
        if self.github:
            # The empty helper first, so that git asks no other one, such as one the system has
            lines += [
                '[credential "https://github.com"]',
                "\thelper =",
                f"\thelper = {self.github.credential_helper()}",
            ]
        file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def _test_git_env(self) -> dict[str, str]:
        return self.env | {"GIT_CONFIG_GLOBAL": str(self.folder / "gitconfig-test")}

    @contextlib.contextmanager
    def repo_out_of_reach(self) -> Iterator[None]:
        """Take the memory repo out of reach while in it, as for a laptop offline: its URL leads to a port on this
        computer that nothing answers on, so git can't connect. The repo itself stays as it was."""
        with socket.socket() as closed:
            closed.bind(
                ("127.0.0.1", 0)
            )  # bound and never listening: a connection is refused, and nothing else gets it
            port = closed.getsockname()[1]
            self._gitconfig(self.folder / "gitconfig", instead=f"https://127.0.0.1:{port}/memories.git")
            try:
                yield
            finally:
                self._gitconfig(self.folder / "gitconfig")

    def start_repo_over(self) -> None:
        """Start the memory repo over, as docs/troubleshooting.md says: an empty repo in its place. A folder gets a new
        one, and the old one is put aside, where memloft never sees it again. A repo on GitHub is emptied, as for a new
        world: the run can't delete it and make a new one."""
        if self.github:
            self.github.empty(self._test_git_env())
            return
        self.started_over += 1
        self.repo.rename(self.folder / f"remote-before-{self.started_over}.git")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.repo)], check=True)

    def _start(self, project: Path) -> None:
        """The files the test starts from: the project with a commit, cloned at a path of its own on each machine; the
        first machine's instructions for both agents; and a skill another agent wrote, in the shared folder."""
        first = self.folder / "first-commit"
        subprocess.run(["git", "clone", "-q", str(project), str(first)], env=self.env, check=True, capture_output=True)
        put(first / "README.md", "A project to test memloft in.")
        for command in (["add", "."], ["commit", "-q", "-m", "Start"], ["push", "-q", "origin", "HEAD:main"]):
            subprocess.run(["git", "-C", str(first), *command], env=self.env, check=True, capture_output=True)
        shutil.rmtree(first, onexc=_writable)
        # Claude Code names a project's folder after its path, and memloft matches projects by their remote. That is
        # the HTTPS URL, which git remote shows as it is: an insteadOf would show memloft the folder. Nothing fetches it
        self.clones = {self.pc1: self.pc1 / "project", self.pc2: self.pc2 / "work" / "project"}
        for clone in self.clones.values():
            for command in (
                ["git", "clone", "-q", str(project), str(clone)],
                ["git", "-C", str(clone), "remote", "set-url", "origin", PROJECT_URL],
            ):
                subprocess.run(command, env=self.env, check=True, capture_output=True)
        for home in (self.pc1, self.pc2):
            for folder in (".claude", ".copilot"):
                (home / folder).mkdir()
        put(self.pc1 / ".claude/CLAUDE.md", "Keep answers short.")
        put(self.pc1 / ".copilot/copilot-instructions.md", "Keep answers short.")
        skill(self.pc1, ".agents/skills", HARBOR, "MARZIPAN")

    @staticmethod
    def _machine(home: Path) -> dict[str, str]:
        return {"MEMLOFT_MACHINE_NAME": home.name} | isolated(home)

    def use(self, home: Path, memloft: Memloft) -> None:
        """Have a machine run this memloft from now on: its agents' hooks, through the PATH of env_of(), memloft() and
        command(). In the shell, memloft is the first machine's and pc2 the other's."""
        self.memlofts[home] = memloft
        launcher(self.bin / "machines" / home.name, "memloft", [memloft.python, str(self.shim)])
        if home == self.pc1:
            launcher(self.bin, "memloft", [memloft.python, str(self.shim)])
        else:
            launcher(self.bin, home.name, self.command(home))

    def env_of(self, home: Path) -> dict[str, str]:
        """The environment of a program that runs on this machine, such as its agents."""
        path = os.pathsep.join([str(self.bin / "machines" / home.name), self.env["PATH"]])
        return self.env | self._machine(home) | {"PATH": path}

    def command(self, home: Path) -> list[str]:
        """memloft as one of the machines, the one it runs, as a command line that its arguments go after."""
        return [self.memlofts[home].python, str(self.shim), "--as", str(home)]

    def set_up(self) -> None:
        """What every scenario but setup starts from: memloft init on the first machine and join on the other, syncing
        both agents and sharing skills between them. A memloft that can't, such as 0.1.0, syncs what it can: Claude
        Code."""
        for home, command in ((self.pc1, "init"), (self.pc2, "join")):
            both = ["--agents", "claude-code,copilot-cli", "--across-agents", "skills"]
            self.memloft(home, command, self.url, *(both if self.memlofts[home].meets(BOTH_AGENTS) else []))

    def memloft(self, home: Path, *arguments: str) -> str:
        """Run memloft as one of the machines, in its clone. 3 is its exit code while a conflict waits."""
        code, said = self.try_memloft(home, *arguments)
        if code not in (0, 3):
            raise SystemExit(f"memloft {' '.join(arguments)} failed on {home.name}:\n{said}")
        return said

    def try_memloft(self, home: Path, *arguments: str, env: Mapping[str, str] = {}) -> tuple[int, str]:
        """Run memloft as one of the machines, in its clone, with more in its environment. Returns its exit code and
        what it said, whatever they are."""
        command = [*self.command(home), *arguments]
        environment = self.env | dict(env)
        done = subprocess.run(command, env=environment, cwd=self.clones[home], capture_output=True, encoding="utf-8")
        return done.returncode, done.stdout + done.stderr

    def calls(self) -> list[str]:
        """The arguments memloft ran with, as this test's memloft noted them."""
        return read(self.folder / "calls.log").splitlines()

    def answers(self) -> list[tuple[str, dict[str, Any]]]:
        """Each machine's hooks' answers so far, oldest first."""
        lines = read(self.folder / "answers.log").splitlines()
        noted = [json.loads(line) for line in lines]
        return [(note["machine"], json.loads(note["answer"]) if note["answer"].strip() else {}) for note in noted]

    def git(self, *arguments: str) -> str:
        """What git says about the memory repo, as it is now: its branches are fetched first, with --github."""
        self._fetch()
        return self._git(*arguments)

    def _git(self, *arguments: str) -> str:
        command = ["git", "-C", str(self.repo), *arguments]
        return subprocess.run(command, env=self._test_git_env(), capture_output=True, encoding="utf-8").stdout

    def _fetch(self) -> None:
        """Bring the copy of a memory repo on GitHub up to date: every branch, and only those, as they are there."""
        if not self.github:
            return
        command = [
            "git",
            "-C",
            str(self.repo),
            "fetch",
            "-q",
            "--prune",
            "--force",
            "origin",
            "+refs/heads/*:refs/heads/*",
        ]
        done = subprocess.run(command, env=self._test_git_env(), capture_output=True, encoding="utf-8")
        if done.returncode:
            raise SystemExit(f"couldn't fetch the memory repo {self.url}:\n{done.stderr.strip()}")

    def named(self, home: Path, path: str) -> str:
        """How the hook on a machine names a file in its home folder, such as .copilot/copilot-instructions.md, to the
        model: by its full path after 0.1.0, and with ~ in 0.1.0."""
        return str(home.joinpath(*path.split("/"))) if self.memlofts[home].meets("after 0.1.0") else f"~/{path}"

    def logs(self, home: Path) -> str:
        """Everything memloft logged on a machine, oldest first."""
        return "".join(read(path) for path in sorted((home / ".memloft/logs").glob("*.log")))

    def in_repo(self, path: str) -> str:
        """A file as the memory repo's main branch has it, or nothing."""
        return self.git("show", f"main:{path}")

    def repo_files(self) -> set[str]:
        """Every file on every branch of the memory repo."""
        found: set[str] = set()
        for ref in self.git("for-each-ref", "--format=%(refname)").split():
            found.update(self._git("ls-tree", "-r", "--name-only", ref).splitlines())
        return found

    def delete(self) -> None:
        shutil.rmtree(self.folder, onexc=_writable)


def launcher(folder: Path, name: str, words: list[str]) -> None:
    """Write a command that runs these words, with its arguments after them, for sh and for Windows."""
    folder.mkdir(parents=True, exist_ok=True)
    line = " ".join(f'"{word}"' for word in words)
    (folder / name).write_text(f'#!/bin/sh\nexec {line} "$@"\n', encoding="utf-8", newline="\n")
    (folder / name).chmod(0o755)
    if sys.platform == "win32":
        (folder / f"{name}.cmd").write_text(f"@{line} %*\n", encoding="utf-8")


def _writable(function: Callable[..., Any], path: str, error: BaseException) -> None:
    os.chmod(path, stat.S_IWRITE)  # git's objects are read-only, which Windows doesn't delete
    function(path)


def hooks_said(world: World, home: Path, since: int) -> tuple[str, str]:
    """What a machine's hooks told the model and the user, in the answers from that one on."""
    told, shown = [], []
    for machine, answer in world.answers()[since:]:
        if machine == home.name:
            told.append(
                answer.get("additionalContext") or answer.get("hookSpecificOutput", {}).get("additionalContext")
            )
            shown.append(answer.get("systemMessage"))
    return "\n".join(filter(None, told)), "\n".join(filter(None, shown))


class Results:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, what: str, passed: bool) -> None:
        """Something memloft does."""
        self.failed += not passed
        print(f"PASS {what}" if passed else f"FAIL {what}", flush=True)

    def model(self, what: str, did: bool) -> None:
        """Something only the model can do. memloft can't make it, so it isn't a failure."""
        print(f"{'yes ' if did else 'no  '} {what} (up to the model)", flush=True)


def has_any(text: str, lines: Collection[str]) -> bool:
    return any(line in text for line in lines)


# memloft's own files in the memory repo, from its layout in docs/design.md. Everything else it syncs is Markdown: the
# instructions, skills, rules and notes of these tests are, and settings, transcripts and session logs aren't
OWN = re.compile(r"memloft\.json|(.+/)?\.gitattributes|shared/across-agents/[^/]+\.json")


def afterwards(world: World, results: Results, model: str, first_request: int) -> None:
    """What every scenario checks at its end: that the agents' hooks ran this test's memloft, that none failed, that
    every request asked the chosen model, that nothing but memloft's files reached the memory repo, and that no log has
    a line of a file memloft syncs."""
    if world.sessions:
        hook_runs = sum(call.startswith("hooks run") for call in world.calls())
        expected = 2 * world.sessions - world.cancelled  # as a session starts, and after a turn the agent didn't cancel
        results.check("the agent's hooks ran the test's memloft", hook_runs >= expected)
        asked = world.log.asked[first_request:]
        results.check(f"every request asked {model}, and no other model", bool(asked) and set(asked) == {model})
    for home in (world.pc1, world.pc2):
        state = home / ".memloft/hooks.json"
        failure = json.loads(state.read_text(encoding="utf-8")).get("failure") if state.exists() else None
        results.check(f"no hook failed on {home.name}", not failure)
        # Where memloft never ran, as on the other machine in a scenario that uses one, there is no log to look in
        if world.memlofts[home].meets(LOGS) and (home / ".memloft").exists():
            logs, texts = world.logs(home), [read(path) for path in home.rglob("*.md")]
            # Not the short ones: a heading can be a word that a path has too
            lines = {line.strip() for text in texts for line in text.splitlines() if len(line.strip()) > 10}
            results.check(f"no log on {home.name} has a line of a synced file", bool(logs) and not has_any(logs, lines))
    others = sorted(path for path in world.repo_files() if not OWN.fullmatch(path) and not path.endswith(".md"))
    results.check("nothing but memloft's files reached the memory repo", not others)
    if others:
        print(f"     also there: {', '.join(others[:10])}")

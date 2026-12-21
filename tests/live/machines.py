"""What every live test needs: two throwaway machines with a clone of a project each, their memory repo, memloft as a
command, a logger of the requests to the model, what an agent session gives back, and the report."""

import http.client
import http.server
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

URL = "https://example.com/you/memories.git"
# The project both machines have a clone of. git sends both URLs to folders, so nothing goes over the network
PROJECT_URL = "https://example.com/you/project.git"
# The skill another agent wrote, in the first machine's shared folder before setup
HARBOR = "harbor-word"

# memloft as it is in this checkout. It leaves out only the check that the memory repo is private: the repo is a folder.
# It notes each time it runs, so that a test can tell that an agent's hooks ran it, and not a memloft the user
# installed, and what each hook answered, which is what the agent passes on to the model and the user
SHIM = """import contextlib, io, json, os, pathlib, sys
from memloft import cli
folder = pathlib.Path(__file__).parent.parent
with open(folder / "calls.log", "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:2] == ["--as"]:
    home = sys.argv[2]
    os.environ.update(HOME=home, USERPROFILE=home, MEMLOFT_MACHINE_NAME=os.path.basename(home))
    del sys.argv[1:3]
repo = folder / "remote.git"
cli.why_not_private = lambda url: None if pathlib.Path(url) == repo else f"{url} isn't the test's memory repo"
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


def where() -> Path:
    """Where to make the test's folder: outside the user's home folder, since Claude Code reads CLAUDE.md and skills in
    every folder above the one it starts in."""
    if sys.platform == "win32":
        return Path(os.environ.get("SystemDrive", "C:") + os.sep)
    return Path(tempfile.gettempdir())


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
    """A folder with two machines' home folders, a clone of the test project in each, their memory repo, and memloft as
    a command. Both machines have both agents."""

    def __init__(self, agent_env: Mapping[str, str], log: ModelLog) -> None:
        """agent_env tells the agents which model to use, at the logger."""
        self.log = log
        self.folder = Path(tempfile.mkdtemp(prefix="memloft-live-test-", dir=where()))
        self.pc1, self.pc2 = self.folder / "pc1", self.folder / "pc2"
        self.repo, self.bin = self.folder / "remote.git", self.folder / "bin"
        self.sessions = 0  # how many agent sessions ran
        project = self.folder / "project.git"
        for folder in (self.pc1, self.pc2, self.bin):
            folder.mkdir(parents=True)
        for repo in (self.repo, project):
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(repo)], check=True)
        (self.folder / "gitconfig").write_text(
            f'[url "{self.repo.as_posix()}"]\n\tinsteadOf = {URL}\n'
            f'[url "{project.as_posix()}"]\n\tinsteadOf = {PROJECT_URL}\n'
            "[user]\n\tname = Test\n\temail = test@example.com\n",
            encoding="utf-8",
        )
        self.shim = self.bin / "shim.py"
        self.shim.write_text(SHIM, encoding="utf-8")
        for name, more in (("memloft", []), ("pc2", ["--as", str(self.pc2)])):
            words = " ".join(f'"{word}"' for word in (sys.executable, str(self.shim), *more))
            (self.bin / name).write_text(f'#!/bin/sh\nexec {words} "$@"\n', encoding="utf-8", newline="\n")
            (self.bin / name).chmod(0o755)
            if sys.platform == "win32":
                (self.bin / f"{name}.cmd").write_text(f"@{words} %*\n", encoding="utf-8")
        # Nothing of the user's own setup, and no sign-in
        left_out = re.compile(
            r"(MEMLOFT|COPILOT|CLAUDE|ANTHROPIC|XDG)(_.*)?|CLAUDECODE|(GH|GITHUB)_TOKEN|VIRTUAL_ENV", re.I
        )
        self.env = (
            {name: value for name, value in os.environ.items() if not left_out.fullmatch(name)}
            | {
                "PATH": os.pathsep.join([str(self.bin), os.environ["PATH"]]),
                "GIT_CONFIG_GLOBAL": str(self.folder / "gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
            }
            | dict(agent_env)
            | self._machine(self.pc1)
        )
        self._start(project)

    def _start(self, project: Path) -> None:
        """The files the test starts from: the project with a commit, cloned at a path of its own on each machine; the
        first machine's instructions for both agents; and a skill another agent wrote, in the shared folder."""
        first = self.folder / "first-commit"
        subprocess.run(["git", "clone", "-q", PROJECT_URL, str(first)], env=self.env, check=True, capture_output=True)
        put(first / "README.md", "A project to test memloft in.")
        for command in (["add", "."], ["commit", "-q", "-m", "Start"], ["push", "-q", "origin", "HEAD:main"]):
            subprocess.run(["git", "-C", str(first), *command], env=self.env, check=True, capture_output=True)
        shutil.rmtree(first, onexc=_writable)
        # Claude Code names a project's folder after its path, and memloft matches projects by their remote
        self.clones = {self.pc1: self.pc1 / "project", self.pc2: self.pc2 / "work" / "project"}
        for clone in self.clones.values():
            command = ["git", "clone", "-q", PROJECT_URL, str(clone)]
            subprocess.run(command, env=self.env, check=True, capture_output=True)
        for home in (self.pc1, self.pc2):
            for folder in (".claude", ".copilot"):
                (home / folder).mkdir()
        put(self.pc1 / ".claude/CLAUDE.md", "Keep answers short.")
        put(self.pc1 / ".copilot/copilot-instructions.md", "Keep answers short.")
        skill(self.pc1, ".agents/skills", HARBOR, "MARZIPAN")

    @staticmethod
    def _machine(home: Path) -> dict[str, str]:
        return {"HOME": str(home), "USERPROFILE": str(home), "MEMLOFT_MACHINE_NAME": home.name}

    def env_of(self, home: Path) -> dict[str, str]:
        """The environment of a program that runs on this machine."""
        return self.env | self._machine(home)

    def set_up(self) -> None:
        """What every scenario but setup starts from: memloft init on the first machine and join on the other, syncing
        both agents and sharing skills between them."""
        for home, command in ((self.pc1, "init"), (self.pc2, "join")):
            self.memloft(home, command, URL, "--agents", "claude-code,copilot-cli", "--across-agents", "skills")

    def memloft(self, home: Path, *arguments: str) -> str:
        """Run memloft as one of the machines, in its clone. 3 is its exit code while a conflict waits."""
        command = [sys.executable, str(self.shim), "--as", str(home), *arguments]
        done = subprocess.run(command, env=self.env, cwd=self.clones[home], capture_output=True, encoding="utf-8")
        if done.returncode not in (0, 3):
            raise SystemExit(f"memloft {' '.join(arguments)} failed on {home.name}:\n{done.stdout}{done.stderr}")
        return done.stdout + done.stderr

    def calls(self) -> list[str]:
        """The arguments memloft ran with, as this test's memloft noted them."""
        return read(self.folder / "calls.log").splitlines()

    def answers(self) -> list[tuple[str, dict[str, Any]]]:
        """Each machine's hooks' answers so far, oldest first."""
        lines = read(self.folder / "answers.log").splitlines()
        noted = [json.loads(line) for line in lines]
        return [(note["machine"], json.loads(note["answer"]) if note["answer"].strip() else {}) for note in noted]

    def in_repo(self, path: str) -> str:
        """A file as the memory repo's main branch has it, or nothing."""
        command = ["git", "-C", str(self.repo), "show", f"main:{path}"]
        return subprocess.run(command, capture_output=True, encoding="utf-8").stdout

    def repo_files(self) -> set[str]:
        """Every file on every branch of the memory repo."""
        git = ["git", "-C", str(self.repo)]
        refs = subprocess.run([*git, "for-each-ref", "--format=%(refname)"], capture_output=True, encoding="utf-8")
        found: set[str] = set()
        for ref in refs.stdout.split():
            names = subprocess.run([*git, "ls-tree", "-r", "--name-only", ref], capture_output=True, encoding="utf-8")
            found.update(names.stdout.splitlines())
        return found

    def delete(self) -> None:
        shutil.rmtree(self.folder, onexc=_writable)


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


# memloft's own files in the memory repo, from its layout in docs/design.md. Everything else it syncs is Markdown: the
# instructions, skills, rules and notes of these tests are, and settings, transcripts and session logs aren't
OWN = re.compile(r"memloft\.json|(.+/)?\.gitattributes|shared/across-agents/[^/]+\.json")


def afterwards(world: World, results: Results, model: str, first_request: int) -> None:
    """What every scenario checks at its end: that the agents' hooks ran this test's memloft, that none failed, that
    every request asked the chosen model, and that nothing but memloft's files reached the memory repo."""
    if world.sessions:
        hook_runs = sum(call.startswith("hooks run") for call in world.calls())
        results.check("the agent's hooks ran this checkout's memloft", hook_runs >= 2 * world.sessions)
        asked = world.log.asked[first_request:]
        results.check(f"every request asked {model}, and no other model", bool(asked) and set(asked) == {model})
    for home in (world.pc1, world.pc2):
        state = home / ".memloft/hooks.json"
        failure = json.loads(state.read_text(encoding="utf-8")).get("failure") if state.exists() else None
        results.check(f"no hook failed on {home.name}", not failure)
    others = sorted(path for path in world.repo_files() if not OWN.fullmatch(path) and not path.endswith(".md"))
    results.check("nothing but memloft's files reached the memory repo", not others)
    if others:
        print(f"     also there: {', '.join(others[:10])}")

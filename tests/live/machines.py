"""What every live test needs: two throwaway machines, their memory repo, memloft as a command, a logger of the
requests to the model, and the report."""

import http.client
import http.server
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

URL = "https://example.com/you/memories.git"

# memloft as it is in this checkout. It leaves out only the check that the memory repo is private: the repo is a folder.
# It notes each time it runs, so that a test can tell that an agent's hooks ran it, and not a memloft the user installed
SHIM = """import os, pathlib, sys
from memloft import cli
with open(pathlib.Path(__file__).parent.parent / "calls.log", "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
if sys.argv[1:2] == ["--as"]:
    home = sys.argv[2]
    os.environ.update(HOME=home, USERPROFILE=home, MEMLOFT_MACHINE_NAME=os.path.basename(home))
    del sys.argv[1:3]
repo = pathlib.Path(__file__).parent.parent / "remote.git"
cli.why_not_private = lambda url: None if pathlib.Path(url) == repo else f"{url} isn't the test's memory repo"
sys.exit(cli.main())
"""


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


class World:
    """A folder with two machines' home folders, their memory repo, and memloft as a command."""

    def __init__(self, agent_env: Mapping[str, str], where: Path | None = None) -> None:
        """agent_env tells the agent which model to use. where is the folder to make it in: the user's home folder if
        it is None."""
        self.folder = (where or Path.home()) / f"memloft-live-test-{time.strftime('%m%d-%H%M%S')}"
        self.pc1, self.pc2 = self.folder / "pc1", self.folder / "pc2"
        self.project, self.repo, self.bin = self.folder / "project", self.folder / "remote.git", self.folder / "bin"
        for folder in (self.pc1, self.pc2, self.project, self.bin):
            folder.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.repo)], check=True)
        (self.folder / "gitconfig").write_text(
            f'[url "{self.repo.as_posix()}"]\n\tinsteadOf = {URL}\n', encoding="utf-8"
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
                "HOME": str(self.pc1),
                "USERPROFILE": str(self.pc1),
                "MEMLOFT_MACHINE_NAME": "pc1",
                "PATH": os.pathsep.join([str(self.bin), os.environ["PATH"]]),
                "GIT_CONFIG_GLOBAL": str(self.folder / "gitconfig"),
                "GIT_CONFIG_NOSYSTEM": "1",
            }
            | dict(agent_env)
        )

    def memloft(self, home: Path, *arguments: str) -> str:
        """Run memloft as one of the machines. 3 is its exit code while a conflict waits."""
        command = [sys.executable, str(self.shim), "--as", str(home), *arguments]
        done = subprocess.run(command, env=self.env, cwd=self.project, capture_output=True, encoding="utf-8")
        if done.returncode not in (0, 3):
            raise SystemExit(f"memloft {' '.join(arguments)} failed on {home.name}:\n{done.stdout}{done.stderr}")
        return done.stdout + done.stderr

    def calls(self) -> list[str]:
        """The arguments memloft ran with, as this test's memloft noted them."""
        log = self.folder / "calls.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def delete(self) -> None:
        def writable(function: Callable[..., Any], path: str, error: BaseException) -> None:
            os.chmod(path, stat.S_IWRITE)  # git's objects are read-only, which Windows doesn't delete
            function(path)

        shutil.rmtree(self.folder, onexc=writable)


class Results:
    def __init__(self) -> None:
        self.failed = 0

    def check(self, what: str, passed: bool) -> None:
        """Something memloft does."""
        self.failed += not passed
        print(f"{'PASS' if passed else 'FAIL'} {what}", flush=True)

    def model(self, what: str, did: bool) -> None:
        """Something only the model can do. memloft can't make it, so it isn't a failure."""
        print(f"{'yes ' if did else 'no  '} {what} (up to the model)", flush=True)

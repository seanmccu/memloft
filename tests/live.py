"""Tests this checkout's memloft in the real Copilot CLI, on this machine. pytest doesn't run it: it needs Copilot CLI
and a model that answers.

Two throwaway home folders play two machines, and a folder on the disk is their memory repo. The user's own files aren't
used. Copilot CLI runs offline, and each request to the model goes through a logger here.

  uv run --locked python tests/live.py run      does every step by itself, in a terminal of its own
  uv run --locked python tests/live.py shell    opens a shell to do them by hand

The steps and how to do this on another computer: .agents/skills/live-test/SKILL.md"""

import argparse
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
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

URL = "https://example.com/you/memories.git"
INSTRUCTIONS = ".copilot/copilot-instructions.md"
# On the first machine it is only where Claude Code reads it
SKILL = "skills/harbor-word/SKILL.md"
ROWS, COLUMNS = 45, 130

# memloft as it is in this checkout. It leaves out only the check that the memory repo is private: the repo is a folder
SHIM = """import os, pathlib, sys
from memloft import cli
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
        model = urllib.parse.urlsplit(url)
        connect = http.client.HTTPSConnection if model.scheme == "https" else http.client.HTTPConnection
        asked = self.asked

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                if self.path.endswith("/completions"):
                    asked.append(json.loads(body)["model"])
                there = connect(model.netloc, timeout=600)
                there.request(self.command, self.path, body, {"content-type": "application/json"})
                answer = there.getresponse()
                self.send_response(answer.status)
                self.send_header("content-type", answer.getheader("content-type") or "application/json")
                self.end_headers()
                while part := answer.read1(65536):
                    self.wfile.write(part)
                    self.wfile.flush()

            do_POST = do_GET

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{server.server_port}{model.path}"
        threading.Thread(target=server.serve_forever, daemon=True).start()


class World:
    """A folder with two machines' home folders, their memory repo, and memloft as a command."""

    def __init__(self, model_url: str, model: str) -> None:
        self.folder = Path.home() / f"memloft-live-test-{time.strftime('%m%d-%H%M%S')}"
        self.pc1, self.pc2 = self.folder / "pc1", self.folder / "pc2"
        self.project, self.repo, self.bin = self.folder / "project", self.folder / "remote.git", self.folder / "bin"
        for folder in (self.pc1 / ".copilot", self.pc2 / ".copilot", self.project, self.bin):
            folder.mkdir(parents=True)
        (self.pc1 / INSTRUCTIONS).write_text("Keep answers short.\n", encoding="utf-8")
        skill = self.pc1 / ".claude" / SKILL
        skill.parent.mkdir(parents=True)
        skill.write_text(
            "---\nname: harbor-word\ndescription: Gives the code word of the harbor.\n---\n\n"
            "The code word is MARZIPAN. Say it.\n",
            encoding="utf-8",
        )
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
        left_out = re.compile(r"(MEMLOFT|COPILOT|CLAUDE|XDG)(_.*)?|CLAUDECODE|(GH|GITHUB)_TOKEN|VIRTUAL_ENV", re.I)
        self.env = {name: value for name, value in os.environ.items() if not left_out.fullmatch(name)} | {
            "HOME": str(self.pc1),
            "USERPROFILE": str(self.pc1),
            "MEMLOFT_MACHINE_NAME": "pc1",
            "PATH": os.pathsep.join([str(self.bin), os.environ["PATH"]]),
            "GIT_CONFIG_GLOBAL": str(self.folder / "gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
            "COPILOT_OFFLINE": "true",
            "COPILOT_PROVIDER_TYPE": "openai",
            "COPILOT_PROVIDER_BASE_URL": model_url,
            "COPILOT_PROVIDER_API_KEY": "none",
            "COPILOT_MODEL": model,
            "COPILOT_PROVIDER_MAX_PROMPT_TOKENS": "100000",
            "COPILOT_PROVIDER_MAX_OUTPUT_TOKENS": "4000",
        }

    def memloft(self, home: Path, *arguments: str) -> str:
        """Run memloft as one of the machines. 3 is its exit code while a conflict waits."""
        command = [sys.executable, str(self.shim), "--as", str(home), *arguments]
        done = subprocess.run(command, env=self.env, cwd=self.project, capture_output=True, encoding="utf-8")
        if done.returncode not in (0, 3):
            raise SystemExit(f"memloft {' '.join(arguments)} failed on {home.name}:\n{done.stdout}{done.stderr}")
        return done.stdout + done.stderr

    def in_repo(self) -> str:
        """Copilot CLI's instructions as the memory repo has them."""
        command = ["git", "-C", str(self.repo), "show", "HEAD:copilot-cli/home/copilot-instructions.md"]
        return subprocess.run(command, capture_output=True, encoding="utf-8").stdout

    def delete(self) -> None:
        def writable(function: Callable[..., Any], path: str, error: BaseException) -> None:
            os.chmod(path, stat.S_IWRITE)  # git's objects are read-only, which Windows doesn't delete
            function(path)

        shutil.rmtree(self.folder, onexc=writable)


class Terminal:
    """A program in a terminal of its own. text is all it has shown, without the codes for colors and places."""

    def __init__(self, command: Sequence[str], env: Mapping[str, str], cwd: Path) -> None:
        self._shown = b""
        self._start(command, env, cwd)
        self._reader = threading.Thread(target=self._read, daemon=True)
        self._reader.start()

    @property
    def text(self) -> str:
        shown = self._shown.decode("utf-8", "replace")
        return re.sub(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[\[(][0-9;?<>=]*[ -/]*[@-~]|\r", "", shown)

    def type(self, text: str) -> None:
        os.write(self._input, text.encode())

    def wait(self, pattern: str, seconds: float = 60, *, after: int = 0) -> None:
        """Wait until the program shows the pattern, in what comes after that many characters of text."""
        wait_for(lambda: re.search(pattern, self.text[after:]) is not None, seconds, f"{pattern!r} on the screen", self)

    def _read(self) -> None:
        while True:
            try:
                data = os.read(self._output, 65536)
            except OSError:
                return
            if not data:
                return
            self._shown += data
            if b"\x1b[6n" in data:  # where is the cursor?
                os.write(self._input, b"\x1b[1;1R")

    if sys.platform == "win32":

        def _start(self, command: Sequence[str], env: Mapping[str, str], cwd: Path) -> None:
            import ctypes
            import msvcrt
            from ctypes import wintypes

            class StartupInfo(ctypes.Structure):  # STARTUPINFOEXW
                _fields_ = [
                    ("size", wintypes.DWORD),
                    ("names", wintypes.LPWSTR * 3),
                    ("numbers", wintypes.DWORD * 7),
                    ("flags", wintypes.DWORD),
                    ("show", wintypes.WORD),
                    ("reserved_size", wintypes.WORD),
                    ("reserved", ctypes.c_void_p),
                    ("handles", wintypes.HANDLE * 3),
                    ("attributes", ctypes.c_void_p),
                ]

            class ProcessInfo(ctypes.Structure):  # PROCESS_INFORMATION
                _fields_ = [
                    ("process", wintypes.HANDLE),
                    ("thread", wintypes.HANDLE),
                    ("process_id", wintypes.DWORD),
                    ("thread_id", wintypes.DWORD),
                ]

            windows = self._windows = ctypes.WinDLL("kernel32", use_last_error=True)
            windows.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            windows.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
            windows.ClosePseudoConsole.argtypes = [ctypes.c_void_p]
            windows.ClosePseudoConsole.restype = None

            its_input, self._input = os.pipe()
            self._output, its_output = os.pipe()
            self._console = ctypes.c_void_p()
            handles = [wintypes.HANDLE(msvcrt.get_osfhandle(end)) for end in (its_input, its_output)]
            size = wintypes.DWORD(ROWS << 16 | COLUMNS)
            if windows.CreatePseudoConsole(size, *handles, wintypes.DWORD(0), ctypes.byref(self._console)):
                raise SystemExit("Windows can't make a terminal")
            os.close(its_input)
            os.close(its_output)

            needed = ctypes.c_size_t()
            windows.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(needed))
            attributes = ctypes.create_string_buffer(needed.value)
            windows.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(needed))
            in_console = ctypes.c_size_t(0x00020016)  # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
            pointer = ctypes.c_size_t(ctypes.sizeof(ctypes.c_void_p))
            windows.UpdateProcThreadAttribute(attributes, 0, in_console, self._console, pointer, None, None)
            start, self._process = StartupInfo(), ProcessInfo()
            start.size = ctypes.sizeof(start)
            start.flags = 0x100  # STARTF_USESTDHANDLES, with none: else it gets this program's, if those are redirected
            start.attributes = ctypes.cast(attributes, ctypes.c_void_p)
            block = ctypes.create_unicode_buffer("".join(f"{name}={value}\0" for name, value in env.items()) + "\0")
            line = ctypes.create_unicode_buffer(subprocess.list2cmdline(command))
            flags = 0x00080000 | 0x400  # EXTENDED_STARTUPINFO_PRESENT, CREATE_UNICODE_ENVIRONMENT
            if not windows.CreateProcessW(
                None, line, None, None, False, flags, block, str(cwd), ctypes.byref(start), ctypes.byref(self._process)
            ):
                raise ctypes.WinError(ctypes.get_last_error())

        def ended(self) -> bool:
            return bool(self._windows.WaitForSingleObject(self._process.process, 0) == 0)

        def close(self) -> None:
            """Stop the program, if it is still running."""
            if not self.ended():
                self._windows.TerminateProcess(self._process.process, 1)
            self._windows.ClosePseudoConsole(self._console)
            self._reader.join(5)

    else:

        def _start(self, command: Sequence[str], env: Mapping[str, str], cwd: Path) -> None:
            import fcntl
            import pty
            import struct
            import termios

            self._output, its_end = pty.openpty()
            self._input = self._output
            fcntl.ioctl(its_end, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLUMNS, 0, 0))
            # The terminal has to be the program's own before it starts
            own = (
                "import fcntl, os, sys, termios\n"
                "fcntl.ioctl(0, termios.TIOCSCTTY, 0)\n"
                "os.execvp(sys.argv[1], sys.argv[1:])"
            )
            self._process = subprocess.Popen(
                [sys.executable, "-c", own, *command],
                stdin=its_end,
                stdout=its_end,
                stderr=its_end,
                env={**env, "TERM": "xterm-256color"},
                cwd=cwd,
                start_new_session=True,
            )
            os.close(its_end)

        def ended(self) -> bool:
            return self._process.poll() is not None

        def close(self) -> None:
            """Stop the program, if it is still running."""
            if not self.ended():
                self._process.kill()
            self._process.wait()
            # Closing it while the other thread reads can hang on macOS
            self._reader.join(5)
            if not self._reader.is_alive():
                os.close(self._output)


def wait_for(what: Callable[[], bool], seconds: float, name: str, terminal: Terminal) -> None:
    end = time.monotonic() + seconds
    while not what():
        if time.monotonic() > end:
            raise SystemExit(
                f"waited {seconds:.0f} seconds for {name}. The end of the screen:\n{terminal.text[-1500:]}"
            )
        time.sleep(0.1)


class Copilot:
    """Copilot CLI on the first machine."""

    def __init__(self, world: World, command: str) -> None:
        self.world = world
        self.command = ["cmd.exe", "/c", command] if command.lower().endswith((".cmd", ".bat")) else [command]
        self.new = True  # it asks once whether to trust the folder
        self.turns = 0

    def session(self, *turns: str | Callable[[], object]) -> tuple[str, list[str]]:
        """Start it, ask each question, and leave. Something to call runs between two questions. Returns what memloft's
        hook told the model at the start, and what the model said."""
        before = self._logs()
        terminal = Terminal(self.command, self.world.env, self.world.project)
        try:
            if self.new:
                terminal.wait("trust the files")
                terminal.type("2")  # yes, and remember it
                self.new = False
            terminal.wait(re.escape(self.world.env["COPILOT_MODEL"]))
            asked = 0
            for turn in turns:
                if not isinstance(turn, str):
                    turn()
                    continue
                asked += 1
                self._ask(terminal, turn, asked, before)
            (log,) = self._logs() - before
            at = len(terminal.text)
            terminal.type("/exit")
            terminal.wait("exit", 10, after=at)
            time.sleep(0.5)  # it takes a moment to see a command in what was typed
            terminal.type("\r")
            wait_for(terminal.ended, 30, "Copilot CLI to end", terminal)
        finally:
            terminal.close()
        self.turns += asked
        events = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
        hooks = [event["data"] for event in events if event["type"] == "hook.end"]
        if failed := [hook for hook in hooks if not hook.get("success")]:
            raise SystemExit(f"a hook failed: {failed}")
        told = [(hook.get("output") or {}).get("additionalContext", "") for hook in hooks]
        said = [event["data"].get("content") or "" for event in events if event["type"] == "assistant.message"]
        return "\n".join(filter(None, told)), [text for text in said if text]

    def _logs(self) -> set[Path]:
        return set(self.world.pc1.glob(".copilot/session-state/*/events.jsonl"))

    def _ask(self, terminal: Terminal, question: str, number: int, before: set[Path]) -> None:
        at = len(terminal.text)
        terminal.type(question)
        terminal.wait(re.escape(question[-6:]), 10, after=at)
        time.sleep(0.5)
        at = len(terminal.text)
        terminal.type("\r")

        def is_over() -> bool:
            """Whether the hook after the turn is done. Its log says so: the screen changes too often to tell."""
            nonlocal at
            shown = terminal.text[at:]
            if re.search(r"Do you want to allow this\?.*esc to cancel", shown, re.DOTALL):
                # memloft told the model that the instructions changed, so it may read them. Nothing else
                may = "Read" in shown and re.search(r"copilot-instructions[\w.-]*\.md", shown)
                at = len(terminal.text)
                terminal.type("1" if may else "\x1b")
                print(f"     Copilot asked for permission: {'reading the instructions is fine' if may else 'refused'}")
            logs = self._logs() - before
            lines = [line for log in logs for line in log.read_text(encoding="utf-8").splitlines()]
            return sum('"hook.end"' in line and '"agentStop"' in line for line in lines) >= number

        wait_for(is_over, 180, "the end of the turn", terminal)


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


def run(world: World, copilot: Copilot, log: ModelLog, model: str) -> int:
    results = Results()
    pc1, pc2 = world.pc1 / INSTRUCTIONS, world.pc2 / INSTRUCTIONS

    def put(file: Path, text: str) -> None:
        file.write_text(text + "\n", encoding="utf-8", newline="\n")

    def read(file: Path) -> str:
        return file.read_text(encoding="utf-8") if file.exists() else ""

    for home, command, file in ((world.pc1, "init", pc1), (world.pc2, "join", pc2)):
        terminal = Terminal(
            [sys.executable, str(world.shim), "--as", str(home), command, URL], world.env, world.project
        )
        try:
            terminal.wait(r"Sync Copilot CLI too\? \[y/N\]")
            terminal.type("y\r")
            terminal.wait(r"Share your skills between them\? \[y/N\]")
            terminal.type("y\r")
            wait_for(terminal.ended, 90, f"memloft {command} to end", terminal)
        finally:
            terminal.close()
        synced = "Keep answers" in (world.in_repo() if command == "init" else read(file))
        results.check(f"memloft {command} asks about Copilot CLI and syncs its instructions", synced)
        if not synced:
            raise SystemExit(terminal.text)
        shared = all((home / folder / SKILL).is_file() for folder in (".claude", ".agents"))
        results.check(f"after memloft {command}, both agents' folders have the skill", shared)

    _, said = copilot.session("Load your skill harbor-word and do what it says.")
    results.model("Copilot CLI can use Claude Code's skill", "MARZIPAN" in " ".join(said).upper())

    put(pc2, "End every answer with the word PINEAPPLE.")
    world.memloft(world.pc2, "sync")
    told, _ = copilot.session("What is 17 times 3?")
    results.check("a session pulls what the other machine changed", "PINEAPPLE" in read(pc1))
    results.check("the hook names the file to the model", "changed: ~/.copilot/copilot-instructions.md" in told)

    _, said = copilot.session(
        "What is 8 plus 1?", lambda: put(pc1, read(pc1) + "Call me Captain."), "What is 2 plus 2?"
    )
    results.model("the next session follows the new instructions", "PINEAPPLE" in said[0].upper())
    results.check("a change made during a session is pushed after the turn", "Captain" in world.in_repo())
    world.memloft(world.pc2, "sync")
    results.check("the other machine gets it", "Captain" in read(pc2))

    put(pc2, "Use metric units.")
    world.memloft(world.pc2, "sync")
    put(pc1, "Use imperial units.")
    for session in ("first", "second"):
        told, said = copilot.session("What is 5 plus 6?")
        results.check(f"the hook tells the model of the conflict, {session} session", "waits for consol" in told)
        results.model(f"Copilot tells the user, {session} session", "conflict" in " ".join(said).lower())
    both = sorted(file.read_text(encoding="utf-8").strip() for file in pc1.parent.glob("*.md"))
    results.check("both versions are kept", both == ["Use imperial units.", "Use metric units."])
    results.check("memloft sync shows the conflict", "waits for consol" in world.memloft(world.pc1, "sync"))
    told, _ = copilot.session("What is 7 plus 7?")
    results.check("after that, the hook says no more about it", "conflict" not in told)

    results.check(
        f"every turn asked {model}, and no other model, through the logger",
        len(log.asked) >= copilot.turns and set(log.asked) == {model},
    )
    print(f"\n{results.failed} failed" if results.failed else "\nmemloft passed")
    return 1 if results.failed else 0


def shell(world: World) -> int:
    if sys.platform == "win32":
        prompt = "function prompt { 'TEST> ' }"
        command = [shutil.which("pwsh") or "powershell.exe", "-NoLogo", "-NoProfile", "-NoExit", "-Command", prompt]
    else:
        command = ["bash", "--noprofile", "--norc", "-i"]
    print(
        f"memloft is the first machine, and pc2 is memloft on the other. The memory repo is {URL}\nexit leaves.",
        flush=True,
    )
    more = {"PS1": "TEST> ", "BASH_SILENCE_DEPRECATION_WARNING": "1", "HISTFILE": os.devnull}
    subprocess.run(command, env=world.env | more, cwd=world.project)
    return 0


def own_files() -> dict[str, bytes]:
    """The user's own files that the test would change first if it used the wrong home folder."""
    names = (INSTRUCTIONS, ".copilot/hooks/memloft.json", ".copilot/.memloft-synced", ".memloft/config.toml")
    return {name: (Path.home() / name).read_bytes() for name in names if (Path.home() / name).is_file()}


def main() -> int:
    parser = argparse.ArgumentParser(description="Tests this checkout's memloft in the real Copilot CLI.")
    parser.add_argument("what", choices=("run", "shell"), help="run every step, or open a shell to do them by hand")
    parser.add_argument("--model-url", default="http://localhost:8000/v1", help="the model, at an OpenAI-style API")
    parser.add_argument("--model", help="its name. Without it, the first one that the API lists")
    parser.add_argument("--copilot", default="copilot", help="the copilot command, if it isn't on the PATH")
    parser.add_argument("--keep", action="store_true", help="keep the test's folder, also if all passed")
    args = parser.parse_args()
    command = shutil.which(args.copilot)
    if command is None:
        raise SystemExit(f"there is no {args.copilot}: install Copilot CLI, or say where it is with --copilot")
    log = ModelLog(args.model_url.rstrip("/"))
    try:
        with urllib.request.urlopen(f"{log.url}/models", timeout=30) as answer:
            model = args.model or json.load(answer)["data"][0]["id"]
    except (OSError, ValueError, LookupError) as e:
        raise SystemExit(f"no model answers at {args.model_url}: {e}") from e

    before = own_files()
    world = World(log.url, model)
    # So that copilot is the one to test in the shell too
    world.env["PATH"] = os.pathsep.join([str(world.bin), str(Path(command).resolve().parent), os.environ["PATH"]])
    version = subprocess.run([command, "--version"], env=world.env, capture_output=True, encoding="utf-8").stdout
    print(
        f"{version.strip().splitlines()[0]}\nThe model: {model} at {args.model_url}\nThe folder: {world.folder}\n",
        flush=True,
    )
    failed = shell(world) if args.what == "shell" else run(world, Copilot(world, command), log, model)
    if own_files() != before:
        print("FAIL your own files changed during the test: look at ~/.copilot and ~/.memloft")
        failed = 1
    if failed or args.keep or args.what == "shell":
        print(f"Delete {world.folder} once you are done with it.")
    else:
        world.delete()
    return failed


if __name__ == "__main__":
    raise SystemExit(main())

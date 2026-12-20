"""Tests this checkout's memloft in a real coding agent, Copilot CLI or Claude Code, on this machine. pytest doesn't run
it: it needs the agent and a model that answers.

Two throwaway home folders play two machines, and a folder on the disk is their memory repo. The user's own files aren't
used. The agent runs offline, and each request to the model goes through a logger here.

  uv run --locked python tests/live run                       in Copilot CLI
  uv run --locked python tests/live run --agent claude-code   in Claude Code
  uv run --locked python tests/live shell                     opens a shell to do the steps by hand

The steps and how to do this on another computer: .agents/skills/live-test/SKILL.md"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import claude_code
import copilot_cli
from machines import URL, ModelLog, World

AGENTS = ("copilot-cli", "claude-code")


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
    names = {*copilot_cli.OWN_FILES, *claude_code.OWN_FILES}
    return {name: (Path.home() / name).read_bytes() for name in names if (Path.home() / name).is_file()}


def main() -> int:
    parser = argparse.ArgumentParser(description="Tests this checkout's memloft in a real coding agent.")
    parser.add_argument("what", choices=("run", "shell"), help="run every step, or open a shell to do them by hand")
    parser.add_argument("--agent", choices=AGENTS, default=AGENTS[0], help="the agent (default: copilot-cli)")
    parser.add_argument(
        "--model-url",
        default="http://localhost:8000/v1",
        help="the model, at an OpenAI-style API, and for Claude Code at Claude's API too",
    )
    parser.add_argument("--model", help="its name. Without it, the first one that the API lists")
    parser.add_argument("--copilot", default="copilot", help="the copilot command, if it isn't on the PATH")
    parser.add_argument("--claude", default="claude", help="the claude command, if it isn't on the PATH")
    parser.add_argument("--keep", action="store_true", help="keep the test's folder, also if all passed")
    args = parser.parse_args()
    claude = args.agent == "claude-code"
    name, option = (args.claude, "--claude") if claude else (args.copilot, "--copilot")
    command = shutil.which(name)
    if command is None:
        raise SystemExit(f"there is no {name}: install {args.agent}, or say where it is with {option}")
    log = ModelLog(args.model_url.rstrip("/"))
    try:
        with urllib.request.urlopen(f"{log.url}/models", timeout=30) as answer:
            model = args.model or json.load(answer)["data"][0]["id"]
    except (OSError, ValueError, LookupError) as e:
        raise SystemExit(f"no model answers at {args.model_url}: {e}") from e

    before = own_files()
    if claude:
        world = World(claude_code.agent_env(log, model), where=claude_code.where())
        claude_code.prepare(world)
    else:
        world = World(copilot_cli.agent_env(log.url, model))
        copilot_cli.prepare(world)
    # So that the agent is the one to test in the shell too
    world.env["PATH"] = os.pathsep.join([str(world.bin), str(Path(command).resolve().parent), os.environ["PATH"]])
    version = subprocess.run([command, "--version"], env=world.env, capture_output=True, encoding="utf-8").stdout
    print(
        f"{version.strip().splitlines()[0]}\nThe model: {model} at {args.model_url}\nThe folder: {world.folder}\n",
        flush=True,
    )
    if args.what == "shell":
        failed = shell(world)
    elif claude:
        failed = claude_code.run(world, claude_code.Claude(world, command), log, model)
    else:
        failed = copilot_cli.run(world, copilot_cli.Copilot(world, command), log, model)
    if own_files() != before:
        print("FAIL your own files changed during the test: look at ~/.copilot, ~/.claude and ~/.memloft")
        failed = 1
    if failed or args.keep or args.what == "shell":
        print(f"Delete {world.folder} once you are done with it.")
    else:
        world.delete()
    return failed


if __name__ == "__main__":
    raise SystemExit(main())

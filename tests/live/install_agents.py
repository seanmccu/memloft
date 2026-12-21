"""Installs Claude Code and Copilot CLI for the live test, from npm, into a folder of their own, and prints where they
are. Leaves the agents on the PATH alone. Needs Node.js 22 or later.

  uv run --locked python tests/live/install_agents.py FOLDER            the versions tests/live/agents pins
  uv run --locked python tests/live/install_agents.py FOLDER --newest   the newest ones instead

The pinned versions are in tests/live/agents/package.json, and package-lock.json has the checksum of every package,
which npm checks. Renovate updates both. --newest takes each agent's latest release, which npm checks against the
checksum the registry lists.

It prints claude=<program> and copilot=<program>, which a GitHub Actions step can add to $GITHUB_OUTPUT. Give them to
the live test as --claude and --copilot. npm's own output goes to stderr."""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PINNED = Path(__file__).resolve().parent / "agents"
PACKAGES = ("@anthropic-ai/claude-code", "@github/copilot")


def install(folder: Path, newest: bool) -> dict[str, Path]:
    """Install both agents in folder, which has to be empty or new, and return each one's program."""
    npm = shutil.which("npm")
    if npm is None:
        raise SystemExit("there is no npm: install Node.js 22 or later")
    if folder.exists() and any(folder.iterdir()):
        raise SystemExit(f"{folder} isn't empty: give a new folder")
    folder.mkdir(parents=True, exist_ok=True)
    quiet = ["--no-audit", "--no-fund", "--loglevel=error"]
    if newest:
        package = {"name": "memloft-live-test-agents", "private": True}
        (folder / "package.json").write_text(json.dumps(package, indent=2) + "\n", encoding="utf-8")
        command = [npm, "install", *quiet, *(f"{name}@latest" for name in PACKAGES)]
    else:
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(PINNED / name, folder / name)
        command = [npm, "ci", *quiet]
    # Claude Code's install script puts its program in place, so scripts run even where npm's settings turn them off
    done = subprocess.run([*command, "--ignore-scripts=false"], cwd=folder, stdout=sys.stderr)
    if done.returncode:
        raise SystemExit(f"npm couldn't install the agents in {folder}")
    programs = {"claude": claude(folder), "copilot": copilot(folder)}
    # In a home folder of its own: Copilot CLI unpacks itself into the user's cache, and from then on the user's
    # copilot runs the newest version there
    home = Path(tempfile.mkdtemp(prefix="home-", dir=folder))
    env = os.environ | {name: str(home) for name in ("HOME", "USERPROFILE", "LOCALAPPDATA", "XDG_CACHE_HOME")}
    try:
        for name, program in programs.items():
            version = subprocess.run([program, "--version"], capture_output=True, encoding="utf-8", env=env)
            if version.returncode:
                raise SystemExit(f"{program} --version failed:\n{version.stdout}{version.stderr}")
            print(f"{name}: {version.stdout.strip().splitlines()[0]}", file=sys.stderr)
    finally:
        shutil.rmtree(home, ignore_errors=True)
    return programs


def claude(folder: Path) -> Path:
    """Claude Code's program: its install script copies the one for this system over bin/claude.exe, on every
    system."""
    return folder / "node_modules/@anthropic-ai/claude-code/bin/claude.exe"


def copilot(folder: Path) -> Path:
    """Copilot CLI's own program, in the package for this system, as its npm-loader.js finds it. It runs without
    Node.js in between, as Copilot CLI's own installer sets it up."""
    system = {"win32": "win32", "darwin": "darwin"}.get(sys.platform)
    if system is None:
        system = "linux" if platform.libc_ver()[0] == "glibc" else "linuxmusl"
    machine = platform.machine().lower()
    cpu = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(machine, machine)
    package = folder / f"node_modules/@github/copilot-{system}-{cpu}"
    if not (package / "package.json").is_file():
        raise SystemExit(f"npm didn't install {package.name}, Copilot CLI for this system")
    bins: dict[str, str] = json.loads((package / "package.json").read_text(encoding="utf-8"))["bin"]
    return package / next(iter(bins.values()))


def main() -> int:
    parser = argparse.ArgumentParser(description="Installs Claude Code and Copilot CLI for the live test.")
    parser.add_argument("folder", type=Path, help="where to install them: a new or empty folder")
    parser.add_argument("--newest", action="store_true", help="the newest versions, instead of the pinned ones")
    args = parser.parse_args()
    for name, program in install(args.folder.resolve(), args.newest).items():
        print(f"{name}={program}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Running an agent's own command, which the user has installed and signed in, to ask it one question."""

import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path

from memloft import log
from memloft.agents import Agent
from memloft.proposals import AskError

TIMEOUT_SECONDS = 30 * 60


def find(agent: Agent) -> str:
    """The path of the agent's command."""
    path = shutil.which(agent.command)
    if path is None:
        raise AskError(
            f"this asks {agent.title}, and its {agent.command} command isn't installed or isn't on the PATH. "
            "Install it, name another agent in the setting consolidate.agent, or settle the conflicts by hand"
        )
    return path


def run(
    agent: Agent,
    command: Sequence[str],
    prompt: str,
    *,
    files: Mapping[str, str] | None = None,
    without: Collection[str] = (),
) -> subprocess.CompletedProcess[bytes]:
    """Run the command with the prompt as its input, since it can be longer than a command line may be.

    It runs in a folder of its own: an agent tells its model about the one it runs in. files are the only ones there, by
    their path in it. without names environment variables it doesn't get."""
    # What it started can still be in the folder, and Windows then refuses to delete it
    with tempfile.TemporaryDirectory(prefix="memloft-", ignore_cleanup_errors=True) as folder:
        for name, text in (files or {}).items():
            path = Path(folder, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        started = time.monotonic()
        try:
            done = subprocess.run(
                command,
                input=prompt.encode(),
                capture_output=True,
                cwd=folder,
                env={name: value for name, value in os.environ.items() if name not in without},
                timeout=TIMEOUT_SECONDS,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as e:
            log.ran(command, "no answer", started)
            raise AskError(f"{agent.title} didn't answer within {TIMEOUT_SECONDS // 60} minutes") from e
        except OSError as e:
            log.ran(command, "can't be run", started)
            raise AskError(f"can't run {command[0]}: {e.strerror or e}") from e
        log.ran(command, f"exit {done.returncode}", started)
        return done


def why(done: subprocess.CompletedProcess[bytes]) -> str:
    """What a command that failed said about it. The log doesn't get it."""
    said = done.stderr.decode("utf-8", "replace").strip()
    log.hide(said)
    return said or f"exit code {done.returncode}"

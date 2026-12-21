import io
import re
import socket
import subprocess
from collections.abc import Iterator
from pathlib import Path

import pytest

URL = "https://example.com/you/memories.git"

# What a later memloft could keep in the memory repo, by the rules in docs/design.md ("Adding to the layout"). This one
# knows none of it. The second versions and the notes that are the same are what it would act on if it did.
LATER = {
    path: b"from a later memloft\r\n" + path.encode() + b"\n"
    for path in (
        "codex/home/AGENTS.md",
        "codex/home/AGENTS.conflict-0123456789ab.md",
        "codex/repos/github.com/you/app/memory/build.md",
        "codex/repos/github.com/you/app/memory/build.conflict-0123456789ab.md",
        "later-agents/home/skills/release/SKILL.md",
        "later-agents/home/skills/release/run.sh",
        "claude-code/home/agent-memory/reviewer/MEMORY.md",
        "claude-code/home/agent-memory/reviewer/style.md",
        "claude-code/home/agent-memory/reviewer/style.conflict-0123456789ab.md",
        "claude-code/repos/github.com/you/app/agent-memory-local/reviewer/build.md",
        "claude-code/repos/github.com/you/app/instances/reviewer/notes/build.md",
        "claude-code/repos/github.com/you/app/instances/reviewer/notes/build.conflict-0123456789ab.md",
        "claude-code/repos/github.com/you/app/instances/reviewer/settings.json",
    )
} | {f"{agent}/.gitattributes": b"* -text\n" for agent in ("codex", "later-agents")}


class Terminal(io.StringIO):
    """A terminal that remembers what was written to it."""

    def isatty(self) -> bool:
        return True

    def steps(self) -> list[str]:
        """What memloft showed it was doing, without the time, and each step once."""
        shown = re.findall(r"\rmemloft: ([^\r\n]*)\.\.\. (?:\d+m )?\d+s", self.getvalue())
        return [step for at, step in enumerate(shown) if at == 0 or step != shown[at - 1]]

    def screen(self) -> str:
        """What is left to see: after a \\r, new text goes over the old."""
        lines = []
        for written in self.getvalue().split("\n"):
            line = ""
            for text in written.split("\r"):
                line = text + line[len(text) :]
            lines.append(line.rstrip())
        return "\n".join(lines).rstrip("\n")


@pytest.fixture
def silent() -> Iterator[str]:
    """The URL of a repo on a computer that takes the connection and then never answers, as a network can that drops
    what it can't send."""
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()
        yield f"http://127.0.0.1:{server.getsockname()[1]}/memories.git"


@pytest.fixture
def remote(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty memory repo. git reaches it at URL, with settings a user could have that would get in memloft's way: no
    name or email, line endings changed, every note ignored, commits signed. And it runs as if from a git hook."""
    bare = tmp_path / "remote.git"
    ignore = tmp_path / "ignore"
    ignore.write_text("*.md\n")
    config = tmp_path / "gitconfig"
    config.write_text(
        f'[url "{bare.as_posix()}"]\n\tinsteadOf = {URL}\n'
        f"[core]\n\tautocrlf = true\n\texcludesFile = {ignore.as_posix()}\n"
        "[commit]\n\tgpgSign = true\n[gpg]\n\tprogram = no-such-program\n[user]\n\tuseConfigOnly = true\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=trunk", str(bare)], check=True)
    monkeypatch.setenv("GIT_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "elsewhere" / "index"))
    return bare

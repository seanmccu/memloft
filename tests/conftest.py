import subprocess
from pathlib import Path

import pytest

URL = "https://example.com/you/memories.git"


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

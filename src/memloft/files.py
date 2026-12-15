"""Writing files so that a crash leaves the old version or the new one, never half of one."""

import os
import tempfile
from pathlib import Path


def replace(path: Path, content: bytes) -> None:
    """Write content to path, creating its folder if needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Not named .md, so that neither Claude Code nor another sync takes a leftover for a note
    handle, name = tempfile.mkstemp(prefix=".memloft-", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise

"""Where memloft keeps its own files on this machine: ~/.memloft."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Home:
    """memloft's home folder, inside the user's. Working out a path here creates nothing."""

    user: Path

    @property
    def root(self) -> Path:
        return self.user / ".memloft"

    @property
    def config(self) -> Path:
        """The user's settings file. memloft works without one."""
        return self.root / "config.toml"

    @property
    def repo(self) -> Path:
        """memloft's working copy of the user's memory repo."""
        return self.root / "repo"

    @property
    def manifest(self) -> Path:
        """What every synced file looked like at the last sync."""
        return self.root / "manifest.json"

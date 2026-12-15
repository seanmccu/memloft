"""Where memloft keeps its own files on this machine, ~/.memloft, and where Claude Code keeps its own."""

from dataclasses import dataclass
from pathlib import Path

from memloft.files import any_length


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
    def repo_draft(self) -> Path:
        """The working copy while init or join is still setting it up."""
        return self.root / "repo.new"

    @property
    def consolidation(self) -> Path:
        """A copy of the memory repo that is there only while memloft consolidate runs."""
        return self.root / "consolidation"

    @property
    def manifest(self) -> Path:
        """What every synced file looked like at the last sync."""
        return self.root / "manifest.json"

    @property
    def lock(self) -> Path:
        """Held while memloft syncs, so that two never do at once."""
        return self.root / "lock"

    @property
    def claude(self) -> Path:
        """Claude Code's own folder."""
        return any_length(self.user / ".claude")

    @property
    def claude_projects(self) -> Path:
        """Where Claude Code keeps a folder for each path a session started in."""
        return self.claude / "projects"

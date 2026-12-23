"""Where memloft keeps its own files on this machine, ~/.memloft, and where the agents keep their own."""

from dataclasses import dataclass
from pathlib import Path

from memloft.agents import CLAUDE, CLAUDE_CODE, Agent, Folder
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
    def logs(self) -> Path:
        """What each run of memloft did."""
        return self.root / "logs"

    def of(self, folder: Folder) -> Path:
        """Where a folder that agents read is on this machine."""
        return any_length(self.user / folder.path)

    def has(self, agent: Agent) -> bool:
        """Whether an agent is used on this machine. Claude Code always counts: its folder is made if it isn't there, so
        that a new machine has the user's notes before the first session."""
        return agent == CLAUDE_CODE or self.of(agent.own).is_dir()

    @property
    def claude(self) -> Path:
        """Claude Code's own folder."""
        return self.of(CLAUDE)

    @property
    def hook_state(self) -> Path:
        """What the hooks remember from one event to the next."""
        return self.root / "hooks.json"

    @property
    def hook_lock(self) -> Path:
        """Held for the moment it takes to change hook_state."""
        return self.root / "hooks.lock"

    def hooks_file(self, agent: Agent) -> Path:
        """Where memloft's hooks for an agent go. The commands print it, so it is the normal path."""
        return self.user / agent.own.path / agent.settings

    @property
    def claude_projects(self) -> Path:
        """Where Claude Code keeps a folder for each path a session started in."""
        return self.claude / "projects"

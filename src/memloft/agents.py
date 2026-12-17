"""What memloft has to know about a coding agent to sync its files: where they are, which of them leave the machine,
where they go in the memory repo, and which hooks run memloft.

For now that is only Claude Code. How its files are read, compared and written is in the other modules."""

from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Agent:
    name: str  # as the commands write it, and the agent's folder in the memory repo
    folder: str  # in the user's home folder
    patterns: tuple[
        str, ...
    ]  # the allowlist: the only paths in folder memloft reads to sync. allowlist.py matches them
    settings: str  # the file in folder that its hooks are in
    # The events memloft uses, and how many seconds the agent gives each hook before it goes on without it. Cutting a
    # sync off loses nothing: the next one finishes it
    hooks: Mapping[str, int]

    @property
    def repo_home(self) -> str:
        """Where the files in folder go in the memory repo."""
        return f"{self.name}/home"

    @property
    def repo_projects(self) -> str:
        """Where each project has a folder in the memory repo."""
        return f"{self.name}/repos"

    @property
    def shown(self) -> str:
        """The agent's folder, as the user is told."""
        return f"~/{self.folder}"


CLAUDE_CODE = Agent(
    name="claude-code",
    folder=".claude",
    # * stands for one whole file or folder name, or part of it: it never crosses a /. ** stands for any number of
    # folders, or none
    patterns=(
        "projects/*/memory/*.md",
        "settings.json",
        "CLAUDE.md",
        # A second version of it, from a conflict
        f"CLAUDE.conflict-{'[0-9a-f]' * 12}*.md",
        "skills/*/SKILL.md",
        f"skills/*/SKILL.conflict-{'[0-9a-f]' * 12}*.md",
        # The second version of one is a rule of its own to Claude Code, and to this
        "rules/**/*.md",
    ),
    settings="settings.json",
    hooks={"SessionStart": 60, "Stop": 60},
)

# Every agent memloft knows. The user turns each one on with the setting sync.agents
AGENTS = (CLAUDE_CODE,)

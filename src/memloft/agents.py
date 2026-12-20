"""What memloft has to know about a coding agent to sync its files: where they are, which of them leave the machine,
where they go in the memory repo, and which hooks run memloft.

For now that is only Claude Code. How its files are read, compared and written is in the other modules."""

from collections.abc import Collection, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Folder:
    """A folder in the user's home folder that holds files memloft syncs. Two agents can read the same one."""

    name: str  # its folder in the memory repo
    path: str  # in the user's home folder
    # The allowlist: the only paths in it memloft reads to sync. allowlist.py matches them.
    # * stands for one whole file or folder name, or part of it: it never crosses a /. ** stands for any number of
    # folders, or none
    patterns: tuple[str, ...]
    file: str | None = None  # the file directly in it that holds the user's own instructions

    @property
    def repo_home(self) -> str:
        """Where the files in it go in the memory repo."""
        return f"{self.name}/home"

    @property
    def repo_projects(self) -> str:
        """Where each project has a folder in the memory repo."""
        return f"{self.name}/repos"

    @property
    def shown(self) -> str:
        """The folder, as the user is told."""
        return f"~/{self.path}"


@dataclass(frozen=True)
class Agent:
    name: str  # as the settings and the commands write it
    folders: tuple[Folder, ...]  # what it reads. Its own comes first
    settings: str  # the file in its own folder that its hooks are in. It isn't synced
    # The events memloft uses, and how many seconds the agent gives each hook before it goes on without it. Cutting a
    # sync off loses nothing: the next one finishes it
    hooks: Mapping[str, int]


# Second versions, from conflicts, end like this
SECOND = f".conflict-{'[0-9a-f]' * 12}*.md"

CLAUDE = Folder(
    name="claude-code",
    path=".claude",
    patterns=(
        "projects/*/memory/*.md",
        "CLAUDE.md",
        f"CLAUDE{SECOND}",
        "skills/*/SKILL.md",
        f"skills/*/SKILL{SECOND}",
        # The second version of one is a rule of its own to Claude Code, and to this
        "rules/**/*.md",
    ),
    file="CLAUDE.md",
)

CLAUDE_CODE = Agent(
    name="claude-code",
    folders=(CLAUDE,),
    settings="settings.json",
    hooks={"SessionStart": 60, "Stop": 60},
)

# Every agent memloft knows. The user turns each one on with the setting sync.agents
AGENTS = (CLAUDE_CODE,)

# Every folder they read, each once
FOLDERS = tuple(dict.fromkeys(folder for agent in AGENTS for folder in agent.folders))


def folders_on(names: Collection[str]) -> tuple[Folder, ...]:
    """The folders that the agents with these names read, each once."""
    on = {folder for agent in AGENTS if agent.name in names for folder in agent.folders}
    return tuple(folder for folder in FOLDERS if folder in on)

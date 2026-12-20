"""What memloft has to know about a coding agent to sync its files: where they are, which of them leave the machine,
where they go in the memory repo, and which hooks run memloft.

How its files are read, compared and written is in the other modules."""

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
    title: str  # as its makers do
    command: str  # what runs it
    folders: tuple[Folder, ...]  # what it reads. Its own comes first
    settings: str  # the file in its own folder that memloft's hooks go in. It isn't synced
    # The events memloft uses, and how many seconds the agent gives each hook before it goes on without it. Cutting a
    # sync off loses nothing: the next one finishes it
    hooks: Mapping[str, int]
    moved_by: str  # the environment variable that tells it to keep its own folder somewhere else
    shows_messages: bool  # whether it shows the user what a hook's answer says to them

    @property
    def own(self) -> Folder:
        return self.folders[0]


# Second versions, from conflicts, end like this
SECOND = f".conflict-{'[0-9a-f]' * 12}*.md"

SKILLS = ("skills/*/SKILL.md", f"skills/*/SKILL{SECOND}")

CLAUDE = Folder(
    name="claude-code",
    path=".claude",
    patterns=(
        "projects/*/memory/*.md",
        "CLAUDE.md",
        f"CLAUDE{SECOND}",
        *SKILLS,
        # The second version of one is a rule of its own to Claude Code, and to this
        "rules/**/*.md",
    ),
    file="CLAUDE.md",
)

COPILOT = Folder(
    name="copilot-cli",
    path=".copilot",
    patterns=(
        "copilot-instructions.md",
        f"copilot-instructions{SECOND}",
        "instructions/**/*.instructions.md",
        f"instructions/**/*.instructions{SECOND}",
        *SKILLS,
    ),
    file="copilot-instructions.md",
)

# No agent's own: nearly every one but Claude Code reads it. With sync.across_agents, Claude Code's skills are in it too
SHARED = Folder(name="shared", path=".agents", patterns=SKILLS)

CLAUDE_CODE = Agent(
    name="claude-code",
    title="Claude Code",
    command="claude",
    folders=(CLAUDE,),
    settings="settings.json",
    hooks={"SessionStart": 60, "Stop": 60},
    moved_by="CLAUDE_CONFIG_DIR",
    shows_messages=True,
)

COPILOT_CLI = Agent(
    name="copilot-cli",
    title="Copilot CLI",
    command="copilot",
    folders=(COPILOT, SHARED),
    settings="hooks/memloft.json",
    # It runs hooks under Claude Code's names for the events too, and only then says which event it is
    hooks={"SessionStart": 60, "Stop": 60},
    moved_by="COPILOT_HOME",
    shows_messages=False,
)

# Every agent memloft knows. The user turns each one on with the setting sync.agents
AGENTS = (CLAUDE_CODE, COPILOT_CLI)

# Every folder they read, each once
FOLDERS = tuple(dict.fromkeys(folder for agent in AGENTS for folder in agent.folders))


def folders_of(agents: Collection[Agent], *, share_skills: bool = False) -> tuple[Folder, ...]:
    """The folders that these agents read, each once. With share_skills, SHARED is one of them whichever they are."""
    read = {folder for agent in agents for folder in agent.folders}
    if agents and share_skills:
        read.add(SHARED)
    return tuple(folder for folder in FOLDERS if folder in read)

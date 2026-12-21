"""The live test in Claude Code: setup with skills shared through ~/.agents/skills, a pull when a session starts, a push
after a turn, and a conflict between the two skills folders.

Claude Code runs as claude -p, which needs no terminal, and asks the model at Claude's API through the logger, so no
Claude account is used."""

import json
import os
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from machines import URL, ModelLog, Results, World

# The files of the user's own that the test would change first if it used the wrong home folder
OWN_FILES = (".claude/settings.json", ".memloft/config.toml")
# The skill another agent wrote, which Claude Code gets once skills are shared
HARBOR = "harbor-word"


def where() -> Path:
    """Where to make the test's folder: outside the user's home folder, since Claude Code reads CLAUDE.md and skills in
    every folder above the one it starts in."""
    if sys.platform == "win32":
        return Path(os.environ.get("SystemDrive", "C:") + os.sep)
    return Path(tempfile.gettempdir())


def agent_env(log: ModelLog, model: str) -> dict[str, str]:
    """Claude Code with this model for everything, and nothing it would do on its own besides."""
    return {
        "ANTHROPIC_BASE_URL": log.url.removesuffix("/v1"),
        "ANTHROPIC_API_KEY": "none",
        "ANTHROPIC_MODEL": model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_AUTOUPDATER": "1",
    }


def prepare(world: World) -> None:
    """The files the test starts from: a skill another agent wrote, in the shared folder."""
    for home in (world.pc1, world.pc2):
        (home / ".claude").mkdir()
    subprocess.run(["git", "init", "-q", str(world.project)], check=True)
    skill(world.pc1, ".agents", HARBOR, "MARZIPAN")


def skill(home: Path, folder: str, name: str, word: str) -> None:
    path = home / folder / "skills" / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    about = name.split("-")[0]
    text = f"---\nname: {name}\ndescription: Gives the code word of the {about}.\n---\n\nThe code word is {word}.\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def in_both(home: Path, name: str) -> bool:
    """Whether Claude Code's skills folder and the shared one both have the skill."""
    return all((home / folder / "skills" / name / "SKILL.md").is_file() for folder in (".claude", ".agents"))


@dataclass(frozen=True)
class Session:
    listed: list[str]  # the skills and commands Claude Code had as it started
    said: str  # what the model answered, to all the messages


class Claude:
    """Claude Code, as either machine."""

    def __init__(self, world: World, command: str) -> None:
        self.world = world
        self.command = ["cmd.exe", "/c", command] if command.lower().endswith((".cmd", ".bat")) else [command]

    def session(self, home: Path, *messages: str, settings: dict[str, object] | None = None) -> Session:
        """One session with these messages, one after the other. settings come on top of the user's."""
        command = [*self.command, "-p", "--verbose", "--input-format", "stream-json", "--output-format", "stream-json"]
        command += ["--model", self.world.env["ANTHROPIC_MODEL"]]
        if settings:
            command += ["--settings", json.dumps(settings)]
        typed = "".join(
            json.dumps({"type": "user", "message": {"role": "user", "content": message}}) + "\n" for message in messages
        )
        env = self.world.env | {"HOME": str(home), "USERPROFILE": str(home), "MEMLOFT_MACHINE_NAME": home.name}
        done = subprocess.run(
            command, input=typed, env=env, cwd=self.world.project, capture_output=True, encoding="utf-8", timeout=900
        )
        events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
        if not any(event.get("type") == "result" for event in events):
            raise SystemExit(f"Claude Code didn't finish:\n{done.stdout[-1500:]}{done.stderr[-1500:]}")
        start: dict[str, list[str]] = next((event for event in events if event.get("subtype") == "init"), {})
        said = " ".join(str(event.get("result") or "") for event in events if event.get("type") == "result")
        return Session([*start.get("skills", []), *start.get("slash_commands", [])], said)


# Run by a hook of the session's own as the user's message arrives: a skill written during a turn, without leaving it
# to the model
WRITE_SKILL = """import pathlib, sys
skill = pathlib.Path(sys.argv[1])
skill.parent.mkdir(parents=True, exist_ok=True)
about = "---\\nname: tide-word\\ndescription: Gives the code word of the tide.\\n---\\n\\n"
skill.write_text(about + "The code word is QUINCE.\\n")
"""


def run(world: World, claude: Claude, log: ModelLog, model: str) -> int:
    results = Results()
    pc1, pc2 = world.pc1, world.pc2

    world.memloft(pc1, "init", URL, "--across-agents", "skills")
    results.check("memloft init puts the skill another agent wrote in ~/.claude/skills too", in_both(pc1, HARBOR))
    hooks = (pc1 / ".claude/settings.json").read_text(encoding="utf-8")
    results.check("memloft init adds its hooks to Claude Code's settings", "memloft hooks run" in hooks)
    world.memloft(pc2, "join", URL, "--across-agents", "skills")
    results.check("memloft join puts it in both folders on the other machine", in_both(pc2, HARBOR))

    session = claude.session(pc2, f"Use your skill {HARBOR} and tell me what it says.")
    results.check("Claude Code has the shared skill", HARBOR in session.listed)
    results.model("Claude Code uses it", "MARZIPAN" in session.said.upper())

    skill(pc1, ".agents", "ferry-word", "PUMPERNICKEL")
    world.memloft(pc1, "sync")
    first = len(log.bodies)
    session = claude.session(pc2, "What is 3 plus 4?", "Use your skill ferry-word and tell me what it says.")
    results.check("a session pulls a skill the other machine added, into both folders", in_both(pc2, "ferry-word"))
    # A skill that arrives as a session starts reaches the model from the second message on: docs/design.md
    told = any(b"ferry-word" in body for body in log.bodies[first + 1 :])
    results.check("Claude Code tells the model of it by the second message", told)
    results.model("Claude Code uses it", "PUMPERNICKEL" in session.said.upper())

    tide = pc2 / ".claude/skills/tide-word/SKILL.md"
    writer = world.bin / "write_skill.py"
    writer.write_text(WRITE_SKILL, encoding="utf-8")
    write = " ".join(f'"{Path(word).as_posix()}"' for word in (sys.executable, writer, tide))
    writes = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": write}]}]}
    claude.session(pc2, "What is 2 plus 2?", settings={"hooks": writes})
    results.check("a skill written during a turn is there", tide.is_file())
    world.memloft(pc1, "sync")
    results.check("the hook after the turn pushes it, to both folders on the other machine", in_both(pc1, "tide-word"))

    skill(pc1, ".claude", HARBOR, "ONE")
    skill(pc1, ".agents", HARBOR, "TWO")
    said = world.memloft(pc1, "sync")
    once = said.count("conflict:") == 1 and f"~/.agents/skills/{HARBOR}" in said
    results.check("a skill changed differently in both folders is one conflict", once)

    hook_runs = sum(call.startswith("hooks run") for call in world.calls())
    results.check("Claude Code's hooks ran this checkout's memloft", hook_runs >= 6)
    for home in (pc1, pc2):
        state = home / ".memloft/hooks.json"
        failure = json.loads(state.read_text(encoding="utf-8")).get("failure") if state.exists() else None
        results.check(f"no hook failed on {home.name}", not failure)
    results.check(
        f"every request asked {model}, and no other model, through the logger",
        bool(log.asked) and set(log.asked) == {model},
    )
    print(f"\n{results.failed} failed" if results.failed else "\nmemloft passed")
    return 1 if results.failed else 0

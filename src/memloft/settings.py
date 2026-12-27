"""memloft's settings, read in three layers. A later one wins:

1. the defaults that ship in the package (defaults.toml), which also list every setting and give each its type;
2. the user's settings file: ~/.memloft/config.toml, or the one --config names;
3. environment variables: MEMLOFT_<TABLE>_<KEY>.
"""

import codecs
import json
import os
import re
import socket
import tomllib
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Any

from memloft.agents import AGENTS
from memloft.home import Home
from memloft.remote import has_credentials

PREFIX = "MEMLOFT_"
# Not a setting: it shows the log as it happens, also where no option can be given, as in a hook
DEBUG = f"{PREFIX}DEBUG"
DEBUG_OFF = ("", "0", "false", "no", "off")

Value = str | list[str] | bool

# What sync.across_agents can name
SKILLS = "skills"
SHAREABLE = (SKILLS,)

TRUE_OR_FALSE = {"true": True, "false": False}


class SettingsError(Exception):
    """The settings can't be used. Holds every problem found, so they can all be fixed at once."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("\n".join(problems))
        self.problems = problems


class Source(StrEnum):
    """Which layer a setting's value came from."""

    DEFAULT = "default"
    FILE = "file"
    ENVIRONMENT = "environment"


@dataclass(frozen=True)
class Setting:
    key: str
    value: Value | None  # as written: a ~ isn't expanded
    source: Source


@dataclass(frozen=True)
class Settings:
    file: Path | None  # the settings file that was read, if there is one
    all: tuple[Setting, ...]
    warnings: tuple[str, ...]
    repo_url: str | None
    machine_name: str
    checkout_folders: tuple[Path, ...]
    sync_instructions: bool
    agents: tuple[str, ...]  # those that are on, without names memloft doesn't know
    share_skills: bool  # whether ~/.claude/skills and ~/.agents/skills are kept the same
    consolidate_agent: str | None  # as written, so it can be a name memloft doesn't know


def env_name(key: str) -> str:
    """The environment variable for a setting: MEMLOFT_REPO_URL for repo.url."""
    return PREFIX + key.replace(".", "_").upper()


def debug_wanted(environ: Mapping[str, str]) -> bool:
    """Whether DEBUG is on: set to anything but DEBUG_OFF, in upper or lower case."""
    return environ.get(DEBUG, "").lower() not in DEBUG_OFF


def load(
    home: Home, environ: Mapping[str, str], config: Path | None = None, *, config_can_be_new: bool = False
) -> Settings:
    """The settings, from the package's defaults, the settings file and environ.

    config names a settings file to read instead of the home folder's. It has to exist, so that a typo in its name
    doesn't quietly leave every setting at its default, unless config_can_be_new: the command is about to write it."""
    defaults = tomllib.loads(resources.files("memloft").joinpath("defaults.toml").read_text(encoding="utf-8"))
    path = Path(os.path.abspath(config or home.config))
    table = _read(path)
    if table is None and config is not None and not config_can_be_new:
        raise SettingsError([f"{path} doesn't exist"])
    return resolve(
        defaults,
        table or {},
        environ,
        user=home.user,
        host=socket.gethostname(),
        file=None if table is None else path,
    )


def resolve(
    defaults: Mapping[str, Any],
    table: Mapping[str, Any],
    environ: Mapping[str, str],
    *,
    user: Path,
    host: str,
    file: Path | None = None,
    separator: str = os.pathsep,
) -> Settings:
    """The three layers put together. table is what the settings file (file) holds; host is this computer's host name;
    separator is what lists in environment variables are split at."""
    known: dict[str, Value] = _flatten(defaults)
    in_file = _flatten(table, stop_at=known)
    in_environ = {key: text for key in known if (text := environ.get(env_name(key)))}
    problems: list[str] = []
    found: dict[str, Setting] = {}
    for key, default in known.items():
        value, source = default, Source.DEFAULT
        if key in in_file:
            if _same_type(in_file[key], default):
                value, source = in_file[key], Source.FILE
            else:
                problems.append(f"{file}: {key} must be {_wanted(default)}")
        if key in in_environ:
            text = in_environ[key]
            source = Source.ENVIRONMENT
            if isinstance(default, bool):
                if text not in TRUE_OR_FALSE:
                    problems.append(f"{env_name(key)} must be {_wanted(default)}")
                value = TRUE_OR_FALSE.get(text, default)
            else:
                value = [part for part in text.split(separator) if part] if isinstance(default, list) else text
        found[key] = Setting(key, None if value == "" else value, source)

    if found["machine.name"].value is None:
        found["machine.name"] = Setting("machine.name", host, Source.DEFAULT)
    url, name = found["repo.url"], found["machine.name"].value
    if isinstance(url.value, str) and has_credentials(url.value):
        where = env_name(url.key) if url.source is Source.ENVIRONMENT else f"{file}: {url.key}"
        problems.append(f"{where} has a user name, password or token in it: take it out, and let git sign in itself")

    folders = found["checkouts.folders"]
    checkout_folders: list[Path] = []
    for text in folders.value if isinstance(folders.value, list) else []:
        folder = _full_path(text, user)
        if folder is None:
            where = env_name(folders.key) if folders.source is Source.ENVIRONMENT else f"{file}: {folders.key}"
            problems.append(f"{where} has {text!r}, which isn't a full path: start it at the root or with ~/")
        else:
            checkout_folders.append(folder)
    if problems:
        raise SettingsError(problems)

    warnings = [f"{file}: {key} isn't a setting memloft knows" for key in in_file if key not in known]
    names = {DEBUG, *(env_name(key) for key in known)}
    warnings += [
        f"the environment variable {name} isn't a setting memloft knows"
        for name in sorted(environ)
        if name.startswith(PREFIX) and name not in names
    ]
    synced, asked = found["sync.agents"], found["consolidate.agent"]
    names_on = synced.value if isinstance(synced.value, list) else []
    known_agents = [agent.name for agent in AGENTS]
    for setting, names_in in ((synced, names_on), (asked, [asked.value] if isinstance(asked.value, str) else [])):
        where = env_name(setting.key) if setting.source is Source.ENVIRONMENT else f"{file}: {setting.key}"
        warnings += [
            f"{where} has {name!r}, which isn't an agent memloft knows: it knows {', '.join(known_agents)}"
            for name in names_in
            if name not in known_agents
        ]
    across = found["sync.across_agents"]
    shared = across.value if isinstance(across.value, list) else []
    where = env_name(across.key) if across.source is Source.ENVIRONMENT else f"{file}: {across.key}"
    warnings += [
        f"{where} has {what!r}, which isn't something memloft can share: it can share {', '.join(SHAREABLE)}"
        for what in shared
        if what not in SHAREABLE
    ]
    return Settings(
        file=file,
        all=tuple(found.values()),
        warnings=tuple(warnings),
        repo_url=url.value if isinstance(url.value, str) else None,
        machine_name=name if isinstance(name, str) else host,
        checkout_folders=tuple(checkout_folders),
        sync_instructions=found["sync.instructions"].value is True,
        agents=tuple(name for name in known_agents if name in names_on),
        share_skills=SKILLS in shared,
        consolidate_agent=asked.value if isinstance(asked.value, str) else None,
    )


@dataclass(frozen=True)
class Chosen:
    """What a machine is set up with, for the settings file. None is for what isn't decided.

    said names the settings the user gave just now, with an option or an answer: the file can't say otherwise. The
    others are only added where the file has nothing, so that the defaults are free to change later."""

    agents: Sequence[str] | None = None
    share_skills: bool | None = None
    said: frozenset[str] = frozenset()


NOTHING_CHOSEN = Chosen()


def set_up_with(settings: Settings, said: frozenset[str]) -> Chosen:
    """What goes in the settings file: what the user said, and what the machine gets by default, so that a later version
    with other defaults doesn't change what it syncs. An environment variable stays the user's: its value isn't
    saved."""
    found = {setting.key: setting.source for setting in settings.all}
    saved = {key for key in ("sync.agents", "sync.across_agents") if key in said or found[key] is Source.DEFAULT}
    return Chosen(
        settings.agents if "sync.agents" in saved else None,
        settings.share_skills if "sync.across_agents" in saved else None,
        said,
    )


def with_repo_url(path: Path, url: str, chosen: Chosen = NOTHING_CHOSEN) -> bytes:
    """The settings file's contents with repo.url set to url, what the machine is set up with, and everything else as
    the user wrote it. Writes nothing.

    The file may not exist yet. If it names another memory repo, or says something else than the user chose, that isn't
    memloft's to change: it is an error."""
    there = _flatten(_read(path) or {})
    data = path.read_bytes() if path.exists() else b""
    current = there.get("repo.url") or None
    if current is None:
        by_hand = f"{path}: memloft can't add the memory repo's URL to this file. Set url under [repo] yourself"
        data = _with_setting(data, "repo", "url", url, by_hand)
    elif current != url:
        raise SettingsError([f"{path} names another memory repo, {current}: change repo.url there first"])
    if chosen.agents is not None and "sync.agents" not in there:
        by_hand = f"{path}: memloft can't add the agents to sync to this file. Set agents under [sync] yourself"
        data = _with_setting(data, "sync", "agents", list(chosen.agents), by_hand)
    elif "sync.agents" in chosen.said and set(there["sync.agents"]) != set(chosen.agents or ()):
        raise SettingsError([f"{path} names other agents: change sync.agents there instead"])
    if chosen.share_skills is not None and "sync.across_agents" not in there:
        by_hand = f"{path}: memloft can't add what agents share to this file. Set across_agents under [sync] yourself"
        shared = [SKILLS] if chosen.share_skills else []
        data = _with_setting(data, "sync", "across_agents", shared, by_hand)
    elif "sync.across_agents" in chosen.said and (SKILLS in there["sync.across_agents"]) != chosen.share_skills:
        raise SettingsError([f"{path} says otherwise about sharing skills: change sync.across_agents there instead"])
    return data


def _with_setting(data: bytes, table: str, name: str, value: Value, by_hand: str) -> bytes:
    """A settings file's contents with one more setting. by_hand is the error if it can't be added."""
    # A byte order mark, which some Windows editors write, stays, but isn't part of the first line
    mark = codecs.BOM_UTF8 if data.startswith(codecs.BOM_UTF8) else b""
    content = data.removeprefix(mark).decode("utf-8")
    before = tomllib.loads(content)
    old = before.get(table, {})
    if not isinstance(old, dict) or name in old:
        raise SettingsError([by_hand])  # an empty url, say: a second one wouldn't be valid
    newline = "\r\n" if b"\r\n" in data else "\n"
    line = f"{name} = {json.dumps(value, ensure_ascii=False)}{newline}"
    lines = content.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += newline
    header = next(
        (i for i, text in enumerate(lines) if re.fullmatch(rf"\s*\[\s*{table}\s*\]\s*(#.*)?", text.strip())), None
    )
    if header is None:
        lines += [*([newline] if lines else []), f"[{table}]{newline}", line]
    else:
        lines.insert(header + 1, line)
    new = "".join(lines)
    # Read it back: the file can be written in ways this doesn't expect, and then it stays as it is
    try:
        result = tomllib.loads(new)
    except tomllib.TOMLDecodeError as e:
        raise SettingsError([by_hand]) from e
    if result != {**before, table: {**old, name: value}}:
        raise SettingsError([by_hand])
    return mark + new.encode("utf-8")


def _read(path: Path) -> dict[str, Any] | None:
    """The settings file's contents, or None if there is no such file."""
    try:
        # utf-8-sig: some Windows editors start a UTF-8 file with a byte order mark, which TOML doesn't allow
        return tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    except OSError as e:
        raise SettingsError([f"can't read {path}: {e.strerror or e}"]) from e
    except UnicodeDecodeError as e:
        raise SettingsError([f"{path} isn't UTF-8 text: save it as UTF-8"]) from e
    except tomllib.TOMLDecodeError as e:
        raise SettingsError([f"{path} isn't valid TOML: {e}"]) from e


def _flatten(table: Mapping[str, Any], stop_at: Collection[str] = (), parent: str = "") -> dict[str, Any]:
    """{"repo.url": ...} from {"repo": {"url": ...}}. A key in stop_at is kept whole, even if it holds a table."""
    flat: dict[str, Any] = {}
    for name, value in table.items():
        key = f"{parent}{name}"
        if isinstance(value, dict) and key not in stop_at:
            flat.update(_flatten(value, stop_at, f"{key}."))
        else:
            flat[key] = value
    return flat


def _wanted(default: Value) -> str:
    if isinstance(default, bool):
        return "true or false"
    return 'a list of text, like ["a", "b"]' if isinstance(default, list) else "text, in quotes"


def _same_type(value: object, default: Value) -> bool:
    if isinstance(default, bool):
        return isinstance(value, bool)
    if isinstance(default, list):
        return isinstance(value, list) and all(isinstance(item, str) for item in value)
    return isinstance(value, str)


def _full_path(text: str, user: Path) -> Path | None:
    """The path with a leading ~ replaced by the user's home folder, or None if it isn't a full path. A relative one
    would mean a different folder in every folder memloft runs from."""
    if text == "~" or text.startswith(("~/", f"~{os.sep}")):
        return user / text[2:]
    path = Path(text)
    return path if path.is_absolute() else None

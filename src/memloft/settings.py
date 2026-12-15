"""memloft's settings, read in three layers. A later one wins:

1. the defaults that ship in the package (defaults.toml), which also list every setting and give each its type;
2. the user's settings file: ~/.memloft/config.toml, or the one --config names;
3. environment variables: MEMLOFT_<TABLE>_<KEY>.
"""

import os
import tomllib
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Any

from memloft.home import Home

PREFIX = "MEMLOFT_"

Value = str | list[str]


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
    checkout_folders: tuple[Path, ...]


def env_name(key: str) -> str:
    """The environment variable for a setting: MEMLOFT_REPO_URL for repo.url."""
    return PREFIX + key.replace(".", "_").upper()


def load(home: Home, environ: Mapping[str, str], config: Path | None = None) -> Settings:
    """The settings, from the package's defaults, the settings file and environ.

    config names a settings file to read instead of the home folder's. It has to exist, so that a typo in its name
    doesn't quietly leave every setting at its default."""
    defaults = tomllib.loads(resources.files("memloft").joinpath("defaults.toml").read_text(encoding="utf-8"))
    path = Path(os.path.abspath(config or home.config))
    table = _read(path)
    if table is None and config is not None:
        raise SettingsError([f"{path} doesn't exist"])
    return resolve(defaults, table or {}, environ, user=home.user, file=None if table is None else path)


def resolve(
    defaults: Mapping[str, Any],
    table: Mapping[str, Any],
    environ: Mapping[str, str],
    *,
    user: Path,
    file: Path | None = None,
    separator: str = os.pathsep,
) -> Settings:
    """The three layers put together. table is what the settings file (file) holds; separator is what lists in
    environment variables are split at."""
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
                wanted = 'a list of text, like ["a", "b"]' if isinstance(default, list) else "text, in quotes"
                problems.append(f"{file}: {key} must be {wanted}")
        if key in in_environ:
            text = in_environ[key]
            value = [part for part in text.split(separator) if part] if isinstance(default, list) else text
            source = Source.ENVIRONMENT
        found[key] = Setting(key, None if value == "" else value, source)

    folders = found["checkouts.folders"]
    checkout_folders: list[Path] = []
    for text in folders.value or []:
        folder = _full_path(text, user)
        if folder is None:
            name = env_name(folders.key) if folders.source is Source.ENVIRONMENT else f"{file}: {folders.key}"
            problems.append(f"{name} has {text!r}, which isn't a full path: start it at the root or with ~/")
        else:
            checkout_folders.append(folder)
    if problems:
        raise SettingsError(problems)

    warnings = [f"{file}: {key} isn't a setting memloft knows" for key in in_file if key not in known]
    names = {env_name(key) for key in known}
    warnings += [
        f"the environment variable {name} isn't a setting memloft knows"
        for name in sorted(environ)
        if name.startswith(PREFIX) and name not in names
    ]
    url = found["repo.url"].value
    return Settings(
        file=file,
        all=tuple(found.values()),
        warnings=tuple(warnings),
        repo_url=url if isinstance(url, str) else None,
        checkout_folders=tuple(checkout_folders),
    )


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


def _same_type(value: object, default: Value) -> bool:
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

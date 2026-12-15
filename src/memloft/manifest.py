"""What every synced file looked like at the last sync: ~/.memloft/manifest.json.

Comparing against it is how a sync tells a file one side added from a file the other side deleted. Save a changed
manifest only once the memory repo has accepted the push. Saved earlier, a push that then fails would make the next
sync take this machine's new notes for notes deleted in the repo."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from memloft import files

VERSION = 1


class ManifestError(Exception):
    """The manifest can't be used, so memloft can't tell what changed since the last sync."""


@dataclass(frozen=True)
class Entry:
    """One file as both sides had it after the last sync."""

    digest: str
    # One side deleted the file while the other changed it, so it was kept. Since then nobody has touched it, and
    # consolidation hasn't settled it. Or this folder's copy of another project's note was deleted, and the note itself
    # wasn't.
    kept: bool = False
    # Whether it is kept for that last reason. Putting the copy back settles it.
    copy_deleted: bool = False
    # For a copy of another project's note, that project: a change to the copy goes back there
    origin: str | None = None
    # What its machine: field named, so that a sync can tell when Claude dropped the field
    machines: tuple[str, ...] = ()


Entries = Mapping[str, Entry]


@dataclass(frozen=True)
class Pair:
    """A folder or settings file on this machine, and the one in the memory repo it syncs with. machine is relative to
    ~/.claude, or a full path if it isn't in there."""

    machine: str
    repo: str


@dataclass(frozen=True)
class Manifest:
    repo_url: str
    folders: Mapping[Pair, Entries] = field(default_factory=dict)
    # The values in each settings file, without those that stay on this machine. Kept whole, since they merge by key.
    settings: Mapping[Pair, Mapping[str, Any]] = field(default_factory=dict)
    last_sync: str | None = None  # when the last sync that finished did, in UTC: 2026-12-14T18:30:00Z

    def entries(self, pair: Pair) -> Entries:
        """Empty if these two folders never synced with each other. A checkout whose git remote changed syncs with
        another folder in the repo, where its notes are new, not deleted."""
        return self.folders.get(pair, {})

    def updated(self, pair: Pair, entries: Entries) -> "Manifest":
        others = {p: e for p, e in self.folders.items() if p.machine != pair.machine}
        return replace(self, folders={**others, pair: entries})

    def settings_values(self, pair: Pair) -> Mapping[str, Any]:
        """Empty if these two settings files never synced with each other."""
        return self.settings.get(pair, {})

    def with_settings(self, pair: Pair, values: Mapping[str, Any]) -> "Manifest":
        others = {p: v for p, v in self.settings.items() if p.machine != pair.machine}
        return replace(self, settings={**others, pair: values})


def load(path: Path, repo_url: str) -> Manifest:
    """The manifest, or an empty one if there is none yet or it is about another memory repo."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("version"), int) and data["version"] > VERSION:
            raise ManifestError(f"{path} was written by a newer memloft: update memloft on this machine")
        manifest = _from_json(data)
    except FileNotFoundError:
        return Manifest(repo_url)
    except OSError as e:
        raise ManifestError(f"can't read {path}: {e.strerror or e}") from e
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise ManifestError(
            f"{path} is damaged. Delete it and sync again: no note is lost, but notes that differ are kept twice and "
            "notes deleted since the last sync come back"
        ) from e
    return manifest if manifest.repo_url == repo_url else Manifest(repo_url)


def save(path: Path, manifest: Manifest) -> None:
    files.replace(path, (json.dumps(_to_json(manifest), indent=2, ensure_ascii=False) + "\n").encode("utf-8"))


def _to_json(manifest: Manifest) -> dict[str, Any]:
    return {
        "version": VERSION,
        "repo": manifest.repo_url,
        "last_sync": manifest.last_sync,
        "folders": [
            {
                "machine": pair.machine,
                "repo": pair.repo,
                "files": {
                    name: {
                        "digest": e.digest,
                        "kept": e.kept,
                        "copy_deleted": e.copy_deleted,
                        "origin": e.origin,
                        "machines": list(e.machines),
                    }
                    for name, e in sorted(entries.items())
                },
            }
            for pair, entries in sorted(manifest.folders.items(), key=lambda item: item[0].machine)
        ],
        "settings": [
            {"machine": pair.machine, "repo": pair.repo, "values": values}
            for pair, values in sorted(manifest.settings.items(), key=lambda item: item[0].machine)
        ],
    }


def _from_json(data: Any) -> Manifest:
    return Manifest(
        _typed(data["repo"], str),
        {
            Pair(_typed(folder["machine"], str), _typed(folder["repo"], str)): {
                name: Entry(
                    _typed(e["digest"], str),
                    _typed(e["kept"], bool),
                    _typed(e.get("copy_deleted", False), bool),
                    None if e.get("origin") is None else _typed(e["origin"], str),
                    tuple(_typed(machine, str) for machine in _typed(e.get("machines", []), list)),
                )
                for name, e in folder["files"].items()
            }
            for folder in data["folders"]
        },
        settings={
            Pair(_typed(file["machine"], str), _typed(file["repo"], str)): _typed(file["values"], dict)
            for file in data.get("settings", [])  # a manifest from before settings synced has none
        },
        last_sync=None if data["last_sync"] is None else _typed(data["last_sync"], str),
    )


def _typed[T](value: object, kind: type[T]) -> T:
    if not isinstance(value, kind):
        raise TypeError(f"{value!r} isn't {kind.__name__}")
    return value

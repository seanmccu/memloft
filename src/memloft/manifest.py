"""What every synced file looked like at the last sync: ~/.memloft/manifest.json.

Comparing against it is how a sync tells a file one side added from a file the other side deleted. So a file may only
be in it as this machine and the memory repo both have it. What this machine sends goes in once the repo has accepted
the push. Saved earlier, a push that then fails would make the next sync take this machine's new notes for notes deleted
in the repo. What arrived goes in before the push, or the next sync would take it for this machine's own change."""

import json
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from memloft import files
from memloft.agents import CLAUDE, Folder

VERSION = 1


class ManifestError(Exception):
    """The manifest can't be used, so memloft can't tell what changed since the last sync."""


@dataclass(frozen=True)
class Entry:
    """One file as both sides last had it."""

    digest: str
    # One side deleted the file while the other changed it, so it was kept. Since then nobody has touched it, and
    # consolidation hasn't settled it.
    kept: bool = False


Entries = Mapping[str, Entry]


@dataclass(frozen=True)
class Pair:
    """A folder on this machine, and the one in the memory repo it syncs with. machine is relative to ~/.claude, or a
    full path if it isn't in there. Another agent's folder is written with its ~/ in front."""

    machine: str
    repo: str


def home_pair(folder: Folder, name: str = "") -> Pair:
    """A folder that agents read, or the folder of this name in it, and where its files go in the memory repo."""
    here = [name] if folder == CLAUDE else [folder.shown, name]
    return Pair("/".join(filter(None, here)), "/".join(filter(None, [folder.repo_home, name])))


@dataclass(frozen=True)
class Manifest:
    repo_url: str
    folders: Mapping[Pair, Entries] = field(default_factory=dict)
    commit: str | None = None  # the memory repo's last one when this was saved
    last_sync: str | None = None  # when the last sync that finished did, in UTC: 2026-12-14T18:30:00Z
    # The memory repo was, and no sync has finished since, so the user wasn't told yet
    started_over: bool = False
    # Whether ~/.claude had memloft's mark. Only then does a missing one say that the folder was made again: 0.2.0 left
    # none there
    marked: bool = False
    # Whether the last sync shared skills between agents. None when an older memloft wrote the manifest and didn't say
    sharing: bool | None = None

    def entries(self, pair: Pair) -> Entries:
        """Empty if these two folders never synced with each other. A checkout whose git remote changed syncs with
        another folder in the repo, where its notes are new, not deleted."""
        return self.folders.get(pair, {})

    def has(self, folder: Folder) -> bool:
        """Whether any file in this folder has synced."""
        return any(entries and _is_in(pair, folder) for pair, entries in self.folders.items())

    def without(self, folder: Folder) -> "Manifest":
        """As if nothing in this folder had ever synced. What other folders on this machine synced with the same place
        in the memory repo stays."""
        return replace(self, folders={p: e for p, e in self.folders.items() if not _is_in(p, folder)})

    def updated(self, pair: Pair, entries: Entries) -> "Manifest":
        others = {p: e for p, e in self.folders.items() if p.machine != pair.machine}
        return replace(self, folders={**others, pair: entries})


def _is_in(pair: Pair, folder: Folder) -> bool:
    if folder == CLAUDE:
        # Another agent's starts with ~/, and a checkout's is a full path
        return not pair.machine.startswith("~/") and not Path(pair.machine).is_absolute()
    return f"{pair.machine}/".startswith(f"{home_pair(folder).machine}/")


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
        "commit": manifest.commit,
        "last_sync": manifest.last_sync,
        "started_over": manifest.started_over,
        "marked": manifest.marked,
        "sharing": manifest.sharing,
        "folders": [
            {
                "machine": pair.machine,
                "repo": pair.repo,
                "files": {name: {"digest": e.digest, "kept": e.kept} for name, e in sorted(entries.items())},
            }
            for pair, entries in sorted(manifest.folders.items(), key=lambda item: item[0].machine)
        ],
    }


def _from_json(data: Any) -> Manifest:
    return Manifest(
        _typed(data["repo"], str),
        {
            Pair(_typed(folder["machine"], str), _typed(folder["repo"], str)): {
                name: Entry(_typed(e["digest"], str), _typed(e["kept"], bool)) for name, e in folder["files"].items()
            }
            for folder in data["folders"]
        },
        commit=None if data.get("commit") is None else _typed(data["commit"], str),
        last_sync=None if data["last_sync"] is None else _typed(data["last_sync"], str),
        started_over=_typed(data.get("started_over", False), bool),
        marked=_typed(data.get("marked", False), bool),
        sharing=None if data.get("sharing") is None else _typed(data["sharing"], bool),
    )


def _typed[T](value: object, kind: type[T]) -> T:
    if not isinstance(value, kind):
        raise TypeError(f"{value!r} isn't {kind.__name__}")
    return value

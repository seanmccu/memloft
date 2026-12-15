"""Sync the user's own files in a project's checkouts: CLAUDE.local.md, compared like a note, and
.claude/settings.local.json, merged key by key.

A checkout belongs to the project, not to memloft. So only these files are opened there, one the project commits is
left alone, and one memloft creates is hidden from git."""

import os
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from memloft.claude_settings import sync_settings
from memloft.git import hide, tracked
from memloft.manifest import Manifest, Pair
from memloft.notes import RESTORING, project_folder, read
from memloft.sync import Side, Write, plan, sync_files
from memloft.versions import original_name

LOCAL = "CLAUDE.local.md"
SETTINGS = ".claude/settings.local.json"
SETTINGS_IN_REPO = "settings.local.json"

# How git is told to ignore second versions of CLAUDE.local.md
CONFLICTS = "CLAUDE.local.conflict-*.md"

COMMITTED = "the project has it committed, so git carries it already"


@dataclass
class Result:
    """What a sync did with one project's personal files. Files are named by their path in the checkout."""

    writes: list[Write] = field(default_factory=list)
    conflicts: set[str] = field(default_factory=set)  # from earlier syncs too
    left_out: dict[str, str] = field(default_factory=dict)  # files memloft won't sync, and why
    busy: set[str] = field(default_factory=set)  # files that changed while the sync ran: the next one takes them
    own_values: set[str] = field(default_factory=set)  # settings keys where a checkout keeps its own value
    held_back: set[str] = field(default_factory=set)  # settings keys with a value that could be a secret


def sync_checkouts(
    repo: Path, project: str, checkouts: Iterable[str], manifest: Manifest, never_sync: Collection[str] = ()
) -> tuple[Manifest, Result]:
    """Sync the personal files in a project's checkouts. repo is the working copy of the memory repo, project is the
    project's key, and checkouts are the paths of its checkouts on this machine.

    Returns the manifest to save once the push went through."""
    # resolve: one checkout can be recorded under several spellings of its path, and the manifest needs one
    paths = list(dict.fromkeys(Path(checkout).resolve() for checkout in checkouts))
    stored = repo / project_folder(project)
    if not any(_has_any(path, stored, manifest) for path in paths):
        return manifest, Result()
    committed = {path: found for path in paths if (found := tracked(path, (LOCAL, SETTINGS))) is not None}
    results: dict[Path, Result] = {}
    writes: list[Write] = []
    # What a later checkout adds to the repo has to reach the earlier ones too
    for path in [*committed, *list(committed)[:-1]]:
        manifest, results[path] = _sync_checkout(path, repo, project, committed[path], manifest, never_sync)
        writes += results[path].writes
    return manifest, _together(writes, results)


def _has_any(checkout: Path, stored: Path, manifest: Manifest) -> bool:
    """Whether there is anything to sync. Most projects have no personal files, and then git needn't be asked."""
    if any(True for folder in (checkout, stored) for _ in folder.glob("CLAUDE.local*.md")):
        return True
    if os.path.lexists(checkout / SETTINGS) or (stored / SETTINGS_IN_REPO).exists():
        return True
    # Files that are gone from both sides have to leave the manifest too
    synced = {pair.machine for known in (manifest.folders, manifest.settings) for pair, held in known.items() if held}
    return not synced.isdisjoint({str(checkout), str(checkout / SETTINGS)})


def _sync_checkout(
    checkout: Path,
    repo: Path,
    project: str,
    committed: Collection[str],
    manifest: Manifest,
    never_sync: Collection[str],
) -> tuple[Manifest, Result]:
    result = Result(left_out=dict.fromkeys(committed, COMMITTED))
    if LOCAL not in committed:
        manifest = _sync_local(checkout, repo, Pair(str(checkout), project_folder(project)), manifest, result)
    if SETTINGS not in committed:
        pair = Pair(str(checkout / SETTINGS), f"{project_folder(project)}/{SETTINGS_IN_REPO}")
        manifest = _sync_local_settings(checkout, repo / pair.repo, pair, manifest, never_sync, result)
    return manifest, result


def _sync_local(checkout: Path, repo: Path, pair: Pair, manifest: Manifest, result: Result) -> Manifest:
    here, there = read(checkout, "", _is_local), read(repo / pair.repo, "", _is_local)
    todo = plan(replace(here, new=not here.notes), there, manifest.entries(pair))
    if todo.restores:
        hide(checkout, RESTORING)
    for step in todo.steps.values():
        for write in step.writes:
            if write.side is Side.MACHINE and write.before is None:
                hide(checkout, write.name, None if write.name == LOCAL else CONFLICTS)
    # started_over: a new clone in the same place and git clean both take the file away, and neither means that the
    # user wants it gone everywhere
    manifest, done = sync_files(checkout, repo, pair, manifest, permits=_is_local, started_over=True)
    result.writes += done.writes
    result.conflicts |= set(done.conflicts)
    result.left_out |= done.left_out
    result.busy |= set(done.busy)
    return manifest


def _sync_local_settings(
    checkout: Path, stored: Path, pair: Pair, manifest: Manifest, never_sync: Collection[str], result: Result
) -> Manifest:
    here = checkout / SETTINGS
    if here.parent.is_symlink() or here.parent.is_junction():
        result.left_out[SETTINGS] = "its folder is a link, so something else manages it"
        return manifest
    before = {Side.MACHINE: _read(here), Side.REPO: _read(stored)}
    if before[Side.MACHINE] is None:
        if before[Side.REPO] is None:
            return manifest.with_settings(pair, {}) if manifest.settings_values(pair) else manifest
        hide(checkout, SETTINGS)
    manifest, done = sync_settings(here, stored, pair, manifest, never_sync)
    if done.plan.left_out:
        result.left_out[SETTINGS] = done.plan.left_out
        return manifest
    if done.machine_changed:
        result.writes.append(Write(Side.MACHINE, SETTINGS, before[Side.MACHINE], done.plan.machine))
    if done.repo_changed:
        result.writes.append(Write(Side.REPO, SETTINGS, before[Side.REPO], done.plan.repo))
    if done.busy:
        result.busy.add(SETTINGS)
    result.own_values |= set(done.plan.own_values)
    result.held_back |= set(done.plan.held_back)
    return manifest


def _is_local(name: str) -> bool:
    """Whether a file directly in a checkout is CLAUDE.local.md, or a second version of it from a conflict."""
    return original_name(name) == LOCAL


def _read(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _together(writes: list[Write], results: Mapping[Path, Result]) -> Result:
    """One result for the project, from what the last pass over each checkout found."""
    whole = Result(writes)
    for result in results.values():
        whole.conflicts |= result.conflicts
        whole.left_out |= result.left_out
        whole.busy |= result.busy
        whole.own_values |= result.own_values
        whole.held_back |= result.held_back
    return whole

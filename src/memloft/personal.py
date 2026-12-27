"""Sync the user's own CLAUDE.local.md in a project's checkouts, compared like a note.

A checkout belongs to the project, not to memloft. So only this file is opened there, one the project commits is left
alone, and one memloft creates is hidden from git."""

from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

from memloft import sync
from memloft.git import hide, tracked
from memloft.manifest import Manifest, Pair
from memloft.notes import RESTORING, links_in, project_folder, read, sort_out
from memloft.sync import Side, Write, passes, plan, preview_files, sync_files, waiting_conflicts
from memloft.versions import original_name

LOCAL = "CLAUDE.local.md"

# How git is told to ignore second versions of CLAUDE.local.md
CONFLICTS = "CLAUDE.local.conflict-*.md"

COMMITTED = "the project has it committed, so git carries it already"


@dataclass
class Result:
    """What a sync did with one project's CLAUDE.local.md and its second versions."""

    writes: list[Write] = field(default_factory=list)
    conflicts: set[str] = field(default_factory=set)  # from earlier syncs too
    left_out: dict[str, str] = field(default_factory=dict)  # files memloft won't sync, and why
    busy: set[str] = field(default_factory=set)  # files that changed while the sync ran: the next one takes them


@dataclass(frozen=True)
class Preview:
    """What a sync would do to one project's CLAUDE.local.md, without doing it."""

    files: sync.Preview  # for each checkout's path
    left_out: Mapping[str, str]  # what memloft won't sync, besides what files leaves out


def sync_checkouts(
    repo: Path, project: str, checkouts: Iterable[str], manifest: Manifest, links: Collection[str] = ()
) -> tuple[Manifest, Result]:
    """Sync CLAUDE.local.md in a project's checkouts. repo is the working copy of the memory repo, project is the
    project's key, and checkouts are the paths of its checkouts on this machine. links are as for sync_project.

    Returns the manifest to save once the push went through."""
    stored = (file.name for file in (repo / project_folder(project)).glob("*"))
    results: dict[Path, Result] = {}
    writes: list[Write] = []
    committed = _with_git(checkouts, stored, manifest)
    for path in passes(list(committed)):
        if committed[path]:
            results[path] = Result(left_out={LOCAL: COMMITTED})
            continue
        manifest, results[path] = _sync_checkout(path, repo, _pair(path, project), manifest, links)
        writes += results[path].writes
    return manifest, _together(writes, results)


def preview_checkouts(
    stored: Mapping[str, bytes | None], project: str, checkouts: Iterable[str], manifest: Manifest
) -> Preview:
    """What sync_checkouts would do. stored is what the memory repo holds in the project's folder."""
    committed = _with_git(checkouts, stored, manifest)
    folders = {str(path): path for path, is_committed in committed.items() if not is_committed}
    found = sort_out(stored, "", _is_local)
    files = preview_files(folders, project_folder(project), found, manifest, _is_local, started_over=True)
    return Preview(files, {LOCAL: COMMITTED} if any(committed.values()) else {})


def checkout_conflicts(project: str, checkouts: Iterable[str], manifest: Manifest) -> set[str]:
    """The files in a project's checkouts that wait for consolidation."""
    pairs = [_pair(path, project) for path in _resolved(checkouts)]
    return {name for pair in pairs for name in waiting_conflicts(manifest.entries(pair))}


def _with_git(checkouts: Iterable[str], stored: Iterable[str], manifest: Manifest) -> dict[Path, bool]:
    """The checkouts to sync, and whether each has CLAUDE.local.md in git. stored names what the memory repo holds in
    the project's folder."""
    paths = _resolved(checkouts)
    # Most projects have no CLAUDE.local.md, and then git needn't be asked
    if not any(map(_is_local, stored)) and not any(_has_any(path, manifest) for path in paths):
        return {}
    return {path: LOCAL in found for path in paths if (found := tracked(path, [LOCAL])) is not None}


def _resolved(checkouts: Iterable[str]) -> list[Path]:
    """One checkout can be recorded under several spellings of its path, and the manifest needs one."""
    return list(dict.fromkeys(Path(checkout).resolve() for checkout in checkouts))


def _pair(checkout: Path, project: str) -> Pair:
    return Pair(str(checkout), project_folder(project))


def _has_any(checkout: Path, manifest: Manifest) -> bool:
    """Whether a checkout has a CLAUDE.local.md, or had one at the last sync."""
    if any(True for _ in checkout.glob("CLAUDE.local*.md")):
        return True
    # Files that are gone from both sides have to leave the manifest too
    return any(held for pair, held in manifest.folders.items() if pair.machine == str(checkout))


def _sync_checkout(
    checkout: Path, repo: Path, pair: Pair, manifest: Manifest, links: Collection[str]
) -> tuple[Manifest, Result]:
    here = read(checkout, "", _is_local)
    there = read(repo / pair.repo, "", _is_local, links_in(pair.repo, links))
    todo = plan(replace(here, new=not here.notes), there, manifest.entries(pair))
    if todo.restores:
        hide(checkout, RESTORING)
    for step in todo.steps.values():
        for write in step.writes:
            if write.side is Side.MACHINE and write.before is None:
                hide(checkout, write.name, None if write.name == LOCAL else CONFLICTS)
    # started_over: a new clone in the same place and git clean both take the file away, and neither means that the
    # user wants it gone everywhere
    manifest, done = sync_files(checkout, repo, pair, manifest, permits=_is_local, started_over=True, links=links)
    return manifest, Result(list(done.writes), set(done.conflicts), dict(done.left_out), set(done.busy))


def _is_local(name: str) -> bool:
    """Whether a file directly in a checkout is CLAUDE.local.md, or a second version of it from a conflict."""
    return original_name(name) == LOCAL


def _together(writes: list[Write], results: Mapping[Path, Result]) -> Result:
    """One result for the project, from what the last pass over each checkout found."""
    whole = Result(writes)
    for result in results.values():
        whole.conflicts |= result.conflicts
        whole.left_out |= result.left_out
        whole.busy |= result.busy
    return whole

"""Sync a folder that agents read where the user keeps files of their own in folders: skills.py and rules.py.

The files are compared like notes. What one side can't sync is left alone on both."""

import os
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from memloft.agents import Folder
from memloft.allowlist import allowed
from memloft.files import is_a_link
from memloft.manifest import Manifest, Pair, home_pair
from memloft.notes import RESTORING, Snapshot, links_in
from memloft.sync import Edits, Preview, Result, Side, foresee, passes, sync_snapshots, was_started_over

# What is in such a folder, by path in it: a file's contents, or None for what isn't a regular file. What isn't on the
# allowlist isn't opened, and has nothing or None
Listing = Mapping[str, bytes | None]

# Whether the file at a path in such a folder is on the allowlist
Synced = Callable[[str], bool]


def walk(folder: Path, inside: str = "", *, folders: bool = False) -> Iterator[tuple[str, os.DirEntry[str]]]:
    """Every file in a folder and the folders in it, by path. A link is one file: what it leads to isn't looked at.
    With folders, the folders that aren't links are yielded too, before what is in them.

    Path.glob and os.walk follow junctions, also one that leads back to a folder it is in."""
    with os.scandir(folder) as found:
        entries = sorted(found, key=lambda entry: entry.name)
    for entry in entries:
        if entry.is_dir() and not is_a_link(Path(entry.path)):
            if folders:
                yield inside + entry.name, entry
            yield from walk(Path(entry.path), f"{inside}{entry.name}/", folders=folders)
        else:
            yield inside + entry.name, entry


@dataclass(frozen=True)
class Tree:
    folder: Folder  # what it is in, such as ~/.claude
    name: str
    listing: Callable[[Path, Synced], Listing]  # what is in it. It exists
    # The files that can't be synced, and why, given this machine's, the memory repo's, and those of the last sync
    left_out: Callable[[Listing, Listing, Iterable[str], Synced], Mapping[str, str]]
    # How those are named to the user
    named: Callable[[Mapping[str, str]], Mapping[str, str]] = lambda left_out: left_out
    # The folder whose place in the memory repo it syncs with, if that isn't its own
    shared_with: Folder | None = None

    @property
    def pair(self) -> Pair:
        here = home_pair(self.folder, self.name)
        return here if self.shared_with is None else replace(here, repo=home_pair(self.shared_with, self.name).repo)

    def sync(self, root: Path, repo: Path, manifest: Manifest, links: Collection[str] = ()) -> tuple[Manifest, Result]:
        """Sync the folder. root is what it is in, such as ~/.claude, and repo is the working copy of the memory repo.
        The folder may not be a link. links are as for sync_project. As with sync_own_file, run it before that.

        Returns the manifest to save once the push went through."""
        places = {Side.MACHINE: root / self.name, Side.REPO: repo / self.pair.repo}
        linked = links_in(self.pair.repo, links)
        stored = {name: None if name in linked else text for name, text in self._read(places[Side.REPO]).items()}
        here, there = self._both_sides(root, self._read(places[Side.MACHINE]), stored, manifest)
        manifest, result = sync_snapshots(places, self.pair, here, there, manifest)
        return manifest, replace(result, left_out=self.named(result.left_out))

    def preview(self, root: Path, stored: Listing, manifest: Manifest) -> Preview:
        """What sync would do. stored is what the memory repo's folder holds."""
        return preview_together([(self, root)], stored, manifest)[self]

    def synced(self, name: str) -> bool:
        return allowed(f"{self.name}/{name}", self.folder)

    def _read(self, folder: Path) -> Listing:
        return self.listing(folder, self.synced) if folder.is_dir() else {}

    def _both_sides(self, root: Path, here: Listing, stored: Listing, manifest: Manifest) -> tuple[Snapshot, Snapshot]:
        """The files on this machine and in the memory repo. One that either side can't sync is left out of both."""
        folder = root / self.name
        left_out = self.left_out(here, stored, manifest.entries(self.pair), self.synced)
        mine, theirs = (
            Snapshot(
                {
                    name: text
                    for name, text in side.items()
                    if text is not None and self.synced(name) and name not in left_out
                },
                left_out,
            )
            for side in (here, stored)
        )
        # Deleting the files leaves the folder they are all in. Without that one, it wasn't the user who deleted them
        lost = not any(map(self.synced, here)) and (
            not folder.is_dir() or was_started_over(self.folder, root, manifest)
        )
        return replace(mine, new=lost, restoring=(folder / RESTORING).exists()), theirs


def sync_order(trees: Sequence[Tree]) -> list[Tree]:
    """The order to sync folders in. Those that share a place in the memory repo get each other's files through it, so
    what a later one adds has to reach the earlier ones too."""
    sharing = [tree for tree in trees if sum(other.pair.repo == tree.pair.repo for other in trees) > 1]
    return [*trees, *passes(sharing)[len(sharing) :]]


def preview_together(trees: Sequence[tuple[Tree, Path]], stored: Listing, manifest: Manifest) -> dict[Tree, Preview]:
    """What a sync would do to folders that share a place in the memory repo: what each one sends there and gets. Each
    comes with the folder it is in, such as ~/.claude, and stored is what that place holds."""
    here = {tree: tree._read(root / tree.name) for tree, root in trees}
    held = {name: text for name, text in stored.items() if text is not None}
    found: dict[Tree, Preview] = {}
    for tree, root in passes(trees):
        mine, theirs = tree._both_sides(root, here[tree], stored, manifest)
        now, manifest = foresee({tree.name: mine}, {tree.name: tree.pair}, theirs, manifest)
        got = now.machine[tree.name]
        here[tree], stored = _once_done(here[tree], got), _once_done(stored, now.repo)
        # The second time, a folder only gets what the others sent
        first = found.get(tree, now)
        found[tree] = replace(
            first,
            machine={tree.name: Edits(first.machine[tree.name].before, got.after)},
            conflicts=now.conflicts,
            held=held,
        )
    return {tree: replace(preview, left_out=tree.named(preview.left_out)) for tree, preview in found.items()}


def _once_done(listing: Listing, edits: Edits) -> Listing:
    return {name: text for name, text in listing.items() if name not in edits.before} | dict(edits.after)

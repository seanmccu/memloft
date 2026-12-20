"""Sync a folder that agents read where the user keeps files of their own in folders: skills.py and rules.py.

The files are compared like notes. What one side can't sync is left alone on both."""

import os
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from memloft.agents import Folder
from memloft.allowlist import allowed
from memloft.files import is_a_link
from memloft.manifest import Manifest, Pair, home_pair
from memloft.notes import RESTORING, Snapshot
from memloft.sync import Preview, Result, Side, preview, sync_snapshots, was_started_over

# What is in such a folder, by path in it: a file's contents, or None for what isn't a regular file. What isn't on the
# allowlist isn't opened, and has nothing or None
Listing = Mapping[str, bytes | None]

# Whether the file at a path in such a folder is on the allowlist
Synced = Callable[[str], bool]


def walk(folder: Path, inside: str = "") -> Iterator[tuple[str, os.DirEntry[str]]]:
    """Every file in a folder and the folders in it, by path. A link is one file: what it leads to isn't looked at.

    Path.glob and os.walk follow junctions, also one that leads back to a folder it is in."""
    with os.scandir(folder) as found:
        entries = sorted(found, key=lambda entry: entry.name)
    for entry in entries:
        if entry.is_dir() and not is_a_link(Path(entry.path)):
            yield from walk(Path(entry.path), f"{inside}{entry.name}/")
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

    @property
    def pair(self) -> Pair:
        return home_pair(self.folder, self.name)

    def sync(self, root: Path, repo: Path, manifest: Manifest) -> tuple[Manifest, Result]:
        """Sync the folder. root is what it is in, such as ~/.claude, and repo is the working copy of the memory repo.
        The folder may not be a link. As with sync_own_file, run it before sync_project.

        Returns the manifest to save once the push went through."""
        places = {Side.MACHINE: root / self.name, Side.REPO: repo / self.pair.repo}
        here, there = self._both_sides(root, self._read(places[Side.REPO]), manifest)
        manifest, result = sync_snapshots(places, self.pair, here, there, manifest)
        return manifest, replace(result, left_out=self.named(result.left_out))

    def preview(self, root: Path, stored: Listing, manifest: Manifest) -> Preview:
        """What sync would do. stored is what the memory repo's folder holds."""
        here, there = self._both_sides(root, stored, manifest)
        found = preview({self.name: here}, {self.name: self.pair}, there, manifest)
        return replace(found, left_out=self.named(found.left_out))

    def synced(self, name: str) -> bool:
        return allowed(f"{self.name}/{name}", self.folder)

    def _read(self, folder: Path) -> Listing:
        return self.listing(folder, self.synced) if folder.is_dir() else {}

    def _both_sides(self, root: Path, stored: Listing, manifest: Manifest) -> tuple[Snapshot, Snapshot]:
        """The files on this machine and in the memory repo. One that either side can't sync is left out of both."""
        folder = root / self.name
        here = self._read(folder)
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

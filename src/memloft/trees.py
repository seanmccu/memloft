"""Sync a folder in ~/.claude where the user keeps files of their own in folders: skills.py and rules.py.

The files are compared like notes. What one side can't sync is left alone on both."""

import os
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from memloft.allowlist import allowed
from memloft.manifest import Manifest, Pair
from memloft.notes import RESTORING, Snapshot
from memloft.sync import Preview, Result, Side, preview, sync_snapshots, was_started_over

LINK = "it is a link, so something else manages it"

# What is in such a folder, by path in it: a file's contents, or None for what isn't a regular file. What isn't on the
# allowlist isn't opened, and has nothing or None
Listing = Mapping[str, bytes | None]


def is_a_link(path: Path) -> bool:
    # To Python, a junction is a folder like any other
    return path.is_symlink() or path.is_junction()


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
    pair: Pair
    listing: Callable[[Path], Listing]  # what is in the folder, which exists
    # The files that can't be synced, and why, given this machine's, the memory repo's, and those of the last sync
    left_out: Callable[[Listing, Listing, Iterable[str]], Mapping[str, str]]
    # How those are named to the user
    named: Callable[[Mapping[str, str]], Mapping[str, str]] = lambda left_out: left_out

    def sync(self, claude: Path, repo: Path, manifest: Manifest) -> tuple[Manifest, Result]:
        """Sync the folder. claude is ~/.claude, whose folder may not be a link, and repo is the working copy of the
        memory repo. As with sync_claude_md, run it before sync_project.

        Returns the manifest to save once the push went through."""
        places = {Side.MACHINE: claude / self.pair.machine, Side.REPO: repo / self.pair.repo}
        here, there = self._both_sides(claude, self._read(places[Side.REPO]), manifest)
        manifest, result = sync_snapshots(places, self.pair, here, there, manifest)
        return manifest, replace(result, left_out=self.named(result.left_out))

    def preview(self, claude: Path, stored: Listing, manifest: Manifest) -> Preview:
        """What sync would do. stored is what the memory repo's folder holds."""
        here, there = self._both_sides(claude, stored, manifest)
        found = preview({self.pair.machine: here}, {self.pair.machine: self.pair}, there, manifest)
        return replace(found, left_out=self.named(found.left_out))

    def synced(self, name: str) -> bool:
        return allowed(f"{self.pair.machine}/{name}")

    def _read(self, folder: Path) -> Listing:
        return self.listing(folder) if folder.is_dir() else {}

    def _both_sides(self, claude: Path, stored: Listing, manifest: Manifest) -> tuple[Snapshot, Snapshot]:
        """The files on this machine and in the memory repo. One that either side can't sync is left out of both."""
        folder = claude / self.pair.machine
        here = self._read(folder)
        left_out = self.left_out(here, stored, manifest.entries(self.pair))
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
        lost = not any(map(self.synced, here)) and (not folder.is_dir() or was_started_over(claude, manifest))
        return replace(mine, new=lost, restoring=(folder / RESTORING).exists()), theirs

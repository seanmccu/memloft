"""Which project each of Claude Code's memory folders belongs to. Reads no files and runs nothing: what the transcripts
record and what git says are passed in.

Claude Code names a folder after the path a session started in. The name can't be turned back into the path, but the
path can be turned into the name. So a path is only taken for a folder's checkout if it gives that folder's name."""

import re
import string
import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from itertools import batched
from urllib.parse import urlsplit

from memloft.notes import portable_path
from memloft.urls import short_form

# Claude Code cuts a longer name to this and adds a hash
LONGEST_NAME = 200


class Reason(StrEnum):
    """Why a folder isn't synced. The values are part of the interface (docs/cli.md)."""

    CHECKOUT_GONE = "checkout-gone"
    CHECKOUT_UNKNOWN = "checkout-unknown"
    SHARED = "shared"
    NO_REMOTE = "no-remote"
    INVALID_NAME = "invalid-name"
    SUBFOLDER = "subfolder"
    WORKTREE = "worktree"
    CLOUD_MEMORY = "cloud-memory"


@dataclass(frozen=True)
class Checkout:
    """A main checkout, the one whose path Claude Code names the memory folder after."""

    path: str
    remote: str | None  # the remote's URL


@dataclass(frozen=True)
class Location:
    """What is at a path a session started in."""

    exists: bool
    checkout: Checkout | None  # the main checkout it belongs to; for a path that is gone, the one around it
    part: Reason | None = None  # SUBFOLDER or WORKTREE, if it isn't the main checkout's own root


@dataclass(frozen=True)
class Projects:
    found: dict[str, list[str]]  # each project's key, and its folders
    skipped: dict[str, Reason]  # every other folder
    checkouts: dict[str, str] = field(default_factory=dict)  # for each folder in found or in_cloud, its checkout's path
    # Each project's folders whose notes are in the user's Claude account. They are in skipped too, but the rest of the
    # project still syncs
    in_cloud: dict[str, list[str]] = field(default_factory=dict)


def find_projects(
    folders: Mapping[str, Iterable[str]], look: Callable[[Iterable[str]], Mapping[str, Location]], *, ignore_case: bool
) -> Projects:
    """Sort folders into projects. folders holds each folder's name and the paths its transcripts record; look says
    what is at each of several paths; ignore_case is for systems where paths differing only in case are the same."""
    results: dict[str, str | Reason] = {}
    places: dict[str, Checkout] = {}
    unplaced: list[str] = []
    checkouts: list[Checkout] = []
    started_in: dict[str, list[str]] = {}
    for folder, paths in folders.items():
        fits = [path for path in paths if is_folder_of(folder, path, ignore_case=ignore_case)]
        if fits:
            started_in[folder] = fits
        else:
            unplaced.append(folder)
    locations = look(list(dict.fromkeys(path for fits in started_in.values() for path in fits)))
    for folder, fits in started_in.items():
        claims = {claim for path in fits if (claim := _claim(locations[path])) is not None}
        # Two projects' checkouts can give a folder one name (my-app and my_app), and then its notes are neither's
        if len(claims) > 1:
            results[folder] = Reason.SHARED
            continue
        location = locations[fits[0]]
        results[folder] = _result(location)
        if location.checkout:
            checkouts.append(location.checkout)
            places[folder] = location.checkout
    # A checkout used only through worktrees or subfolders has a memory folder with no transcripts in it. Its path is
    # known from theirs.
    for folder in unplaced:
        checkout = next((c for c in checkouts if is_folder_of(folder, c.path, ignore_case=ignore_case)), None)
        results[folder] = _result(Location(True, checkout)) if checkout else Reason.CHECKOUT_UNKNOWN
        if checkout:
            places[folder] = checkout

    projects = Projects({}, {})
    for folder, result in sorted(results.items()):
        if isinstance(result, Reason):
            projects.skipped[folder] = result
        else:
            projects.found.setdefault(result, []).append(folder)
            projects.checkouts[folder] = places[folder].path
    return projects


def add_checkouts(projects: Projects, checkouts: Iterable[Checkout], *, ignore_case: bool) -> Projects:
    """The projects, and the folders of checkouts found on this machine's disk: one nothing in the folder led to, or
    one Claude Code hasn't opened yet, whose folder doesn't exist."""
    existing = [folder for folders in projects.found.values() for folder in folders] + list(projects.skipped)
    keys: dict[str, set[str | None]] = {}
    paths: dict[str, str] = {}
    for checkout in checkouts:
        folder = _folder_for(checkout.path, existing, ignore_case=ignore_case)
        result = _result(Location(True, checkout))
        keys.setdefault(folder, set()).add(None if isinstance(result, Reason) else result)
        paths.setdefault(folder, checkout.path)

    found = {key: list(folders) for key, folders in projects.found.items()}
    skipped = dict(projects.skipped)
    places = dict(projects.checkouts)
    for folder, its_keys in keys.items():
        if folder in existing and skipped.get(folder) is not Reason.CHECKOUT_UNKNOWN:
            continue  # its own transcripts say whose it is
        # Two paths can give one name (my-app and my_app). Then nothing says which project the folder is for.
        key = its_keys.pop() if len(its_keys) == 1 else None
        if key:
            skipped.pop(folder, None)
            found.setdefault(key, []).append(folder)
            places[folder] = paths[folder]
    return Projects({key: sorted(folders) for key, folders in sorted(found.items())}, skipped, places)


def set_apart(projects: Projects, in_cloud: Collection[str]) -> Projects:
    """The projects, with the folders whose notes are in the user's Claude account taken out of found."""
    here: dict[str, list[str]] = {}
    away: dict[str, list[str]] = {}
    for key, folders in projects.found.items():
        for folder in folders:
            (away if folder in in_cloud else here).setdefault(key, []).append(folder)
    skipped = projects.skipped | {folder: Reason.CLOUD_MEMORY for folders in away.values() for folder in folders}
    return replace(projects, found=here, skipped=dict(sorted(skipped.items())), in_cloud=away)


def _folder_for(path: str, existing: Iterable[str], *, ignore_case: bool) -> str:
    """The folder Claude Code uses for path: one that exists if it can be, rather than the name memloft works out."""
    name = full_folder_name(path)
    matches = [folder for folder in existing if is_folder_of(folder, path, ignore_case=ignore_case)]
    return name if name in matches or not matches else matches[0]


def _claim(location: Location) -> str | Checkout | None:
    """Which checkout claims a path a session started in, for deciding whether two projects share a folder: the
    project's key, or the checkout itself when its remote gives no key. None for a path that is gone or isn't in a
    checkout."""
    if not location.exists or location.checkout is None:
        return None
    remote = location.checkout.remote
    return (project_key(remote) if remote else None) or location.checkout


def _result(location: Location) -> str | Reason:
    """The project's key, or why there is none."""
    if not location.exists:
        return Reason.CHECKOUT_GONE
    if location.part:
        return location.part
    remote = location.checkout.remote if location.checkout else None
    key = project_key(remote) if remote else None
    if key is None:
        return Reason.NO_REMOTE
    return key if portable_path(key) else Reason.INVALID_NAME


def folder_name(path: str) -> str:
    """Claude Code's folder name for a path, before it cuts a long one: each character that isn't an ASCII letter or
    digit becomes a -, or two if it takes two UTF-16 units."""
    composed = unicodedata.normalize("NFC", path)
    return re.sub(r"[^A-Za-z0-9]", lambda match: "--" if match[0] > "￿" else "-", composed)


def full_folder_name(path: str) -> str:
    """Claude Code's folder name for a path, with a long one cut. The hash after the cut isn't documented; it is
    Java's String.hashCode in base 36 (docs/design.md says where that was checked)."""
    name = folder_name(path)
    if len(name) <= LONGEST_NAME:
        return name
    units = unicodedata.normalize("NFC", path).encode("utf-16-le")
    number = 0
    for low, high in batched(units, 2):
        number = (number * 31 + low + (high << 8)) & 0xFFFFFFFF
    number = min(number, 2**32 - number)  # the size of the signed number those 32 bits are
    digits = ""
    while number or not digits:
        number, digit = divmod(number, 36)
        digits = string.digits[digit] + digits if digit < 10 else string.ascii_lowercase[digit - 10] + digits
    return f"{name[:LONGEST_NAME]}-{digits}"


def is_folder_of(folder: str, path: str, *, ignore_case: bool) -> bool:
    """Whether Claude Code would give path this folder."""
    name = folder_name(path)
    if ignore_case:
        folder, name = folder.lower(), name.lower()
    if len(name) > LONGEST_NAME:
        # The hash after the cut isn't documented, so a folder isn't turned down for having another one
        return folder.startswith(name[:LONGEST_NAME] + "-")
    return folder == name


def project_key(url: str) -> str | None:
    """A remote's host, owner and name, such as github.com/you/app: the same for HTTPS and SSH, and without any user
    name, password or port. None for a remote that means nothing on another machine, such as a local path.

    It is all lowercase, since hosts like GitHub take any case, and two machines' remotes can differ in it."""
    if "://" in url:
        try:
            parts = urlsplit(url)
            host, path = parts.hostname, parts.path
        except ValueError:
            return None
        if parts.scheme.lower() == "file":
            return None
    else:
        short = short_form(url)
        if short is None:
            return None
        host, path = short.host, short.path
    names = path.strip("/").removesuffix(".git").rstrip("/").split("/")
    # The key becomes a path in the memory repo, so nothing in it may lead out of its folder
    if not host or any(name in ("", ".", "..") or "\\" in name for name in names):
        return None
    return "/".join([host, *names]).lower()

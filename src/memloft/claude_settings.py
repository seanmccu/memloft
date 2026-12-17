"""Sync a Claude Code settings file, settings.json or settings.local.json, key by key.

Each key is compared three ways, as sync.py does with notes: this machine's value, the repo's, and the one both had at
the last sync (the manifest). plan() decides and touches nothing; sync_settings() carries it out. Neither runs git.

Some things in the file stay on this machine, and the merge never sees them: secrets, the keys in
settings.never_sync, and memloft's own hooks."""

import json
import re
from collections.abc import Collection, Iterator, Mapping
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Final

from memloft import files
from memloft.agents import CLAUDE_CODE
from memloft.manifest import Manifest, Pair
from memloft.secret_values import holds_a_secret, is_secret, names_a_secret
from memloft.sync import Side, Write, passes

SETTINGS = Pair(CLAUDE_CODE.settings, f"{CLAUDE_CODE.repo_home}/settings.json")

# Objects whose keys have nothing to do with each other. Claude Code can reject a settings file where another object,
# such as statusLine, has only some of its keys, so one of those with a secret in it stays on the machine whole.
GROUPS = {"enabledPlugins", "extraKnownMarketplaces", "permissions", "pluginConfigs", "sandbox"}

# memloft hooks run, with any path, quotes and options around it
_OWN_HOOK = re.compile(r"""\bmemloft(\.exe)?["']?\s(.*\s)?hooks\s+run\b""", re.IGNORECASE)

LINK = "it is a link, so something else manages it"

Key = tuple[str, ...]


class _Absent(Enum):
    ABSENT = "absent"


ABSENT: Final = _Absent.ABSENT  # no such key, which isn't the same as null

# Stands for a link in the memory repo, which is never followed. It isn't JSON, so it is left out, as on Windows, where
# git makes a link a file with the link's target in it.
NOT_A_FILE = b""


@dataclass(frozen=True)
class Plan:
    """What a sync of one settings file has to do. None stands for no file."""

    machine: bytes | None
    repo: bytes | None
    values: Mapping[str, Any]  # for the manifest: what both sides agree on once this is done
    own_values: tuple[str, ...] = ()  # keys both sides changed: this machine keeps its value
    held_back: tuple[str, ...] = ()  # keys with a value that could be a secret
    left_out: str | None = None  # why the file isn't synced at all


@dataclass(frozen=True)
class Result:
    plan: Plan
    writes: tuple[Write, ...] = ()  # whole files, with whatever secrets are in them: never print these
    busy: bool = False  # the file changed while the sync ran: the next sync takes it


@dataclass(frozen=True)
class Edit:
    """What a sync would change in one settings file, by key. It never has the values, which could be private."""

    creates: bool  # the file isn't there yet
    added: tuple[str, ...]
    changed: tuple[str, ...]
    deleted: tuple[str, ...]


@dataclass(frozen=True)
class Copy:
    """A settings file on this machine, and the values it had after the last sync."""

    text: bytes | None
    last: Mapping[str, Any]


@dataclass(frozen=True)
class Preview:
    """What a sync would do to one settings file in the memory repo and its copies on this machine."""

    repo: Edit | None = None
    machine: Mapping[str, Edit] = field(default_factory=dict)  # the copies that would change
    arriving: tuple[Edit, ...] = ()  # what the repo alone changes here, without what the copies get from each other
    own_values: tuple[str, ...] = ()
    held_back: tuple[str, ...] = ()
    left_out: str | None = None


def sync_settings(
    machine: Path, repo: Path, pair: Pair, manifest: Manifest, never_sync: Collection[str] = ()
) -> tuple[Manifest, Result]:
    """Sync one settings file. machine and repo are the two files, and pair is what the manifest calls them.

    Returns the manifest to save once the push went through."""
    if machine.is_symlink():
        # Writing would replace the link with a file, behind the back of the dotfiles tool that made it
        return manifest, Result(Plan(None, None, {}, left_out=LINK))
    mine = _read(machine)
    theirs = NOT_A_FILE if repo.is_symlink() else _read(repo)
    todo = plan(mine, theirs, manifest.settings_values(pair), never_sync)
    if todo.left_out:
        return manifest, Result(todo)
    writes: list[Write] = []
    # This machine's first: if it has to wait, so does the rest
    for side, path, before, after in (
        (Side.MACHINE, machine, mine, todo.machine),
        (Side.REPO, repo, theirs, todo.repo),
    ):
        if after is not None and not files.replace_unchanged(path, before, after):
            return manifest, Result(todo, tuple(writes), busy=True)
        if before != after:
            writes.append(Write(side, machine.name, before, after))
    return manifest.with_settings(pair, todo.values), Result(todo, tuple(writes))


def preview(copies: Mapping[str, Copy], stored: bytes | None, never_sync: Collection[str] = ()) -> Preview:
    """What sync_settings would do to each copy on this machine of one settings file. stored is the memory repo's."""
    now, repo = dict(copies), stored
    plans: dict[str, Plan] = {}
    for name in passes(list(copies)):
        todo = plans[name] = plan(now[name].text, repo, now[name].last, never_sync)
        now[name], repo = Copy(todo.machine, todo.values), todo.repo
    alone = [_edit(copy.text, plan(copy.text, stored, copy.last, never_sync).machine) for copy in copies.values()]
    edits = {name: _edit(copy.text, now[name].text) for name, copy in copies.items()}
    return Preview(
        _edit(stored, repo),
        {name: edit for name, edit in edits.items() if edit},
        tuple(edit for edit in alone if edit),
        tuple(sorted({key for todo in plans.values() for key in todo.own_values})),
        tuple(sorted({key for todo in plans.values() for key in todo.held_back})),
        next((todo.left_out for todo in plans.values() if todo.left_out), None),
    )


def stored_text(stored: Mapping[str, bytes | None], name: str) -> bytes | None:
    """A file from WorkingCopy.stored, as sync_settings would find it in the working copy."""
    text = stored.get(name)
    return NOT_A_FILE if text is None and name in stored else text


def plan(machine: bytes | None, repo: bytes | None, last: Mapping[str, Any], never_sync: Collection[str] = ()) -> Plan:
    """What a sync has to do, given both files now and the values both had after the last sync."""
    try:
        mine = parse(machine)
    except ValueError:
        return Plan(machine, repo, last, left_out="it isn't valid JSON with an object in it")
    try:
        theirs = parse(repo)
    except ValueError:
        return Plan(machine, repo, last, left_out="the memory repo's copy isn't valid JSON with an object in it")
    if machine is None or repo is None:
        last = {}  # nobody deleted the keys one by one, so a file that is gone comes back

    held = _held_keys(mine)
    local = {("env",)} | held | _held_keys(theirs)
    never = tuple(never_sync)
    ours, stored, base = (_shared(_separate_own_hooks(doc), local, never) for doc in (mine, theirs, last))
    merged = _merge(ours, stored, base)
    return Plan(
        machine=_updated(machine, mine, ours, merged.mine),
        repo=_updated(repo, theirs, stored, merged.theirs),
        values=_object(merged.agreed),
        own_values=tuple(sorted(".".join(key) for key in merged.own)),
        held_back=tuple(sorted({".".join(key) for key in held | _lists_with_secrets(mine, local)})),
    )


# What stays on this machine


def _held_keys(doc: Mapping[str, Any]) -> set[Key]:
    """The keys whose whole value could be a secret. A list isn't one: its items are looked at one by one."""
    held: set[Key] = {("env",)} if "env" in doc else set()
    for key, value in _leaves(doc):
        name = key[-1]
        if names_a_secret(name) and is_secret(name, value) or not isinstance(value, list) and holds_a_secret(value):
            held.add(key[: 2 if key[0] in GROUPS else 1])
    return held


def _leaves(doc: Mapping[str, Any], parent: Key = ()) -> Iterator[tuple[Key, Any]]:
    """Every value in the file that isn't an object, and every object whose name says it is secret."""
    for name, value in doc.items():
        key = (*parent, name)
        if isinstance(value, dict) and not names_a_secret(name):
            yield from _leaves(value, key)
        else:
            yield key, value


def _lists_with_secrets(doc: Mapping[str, Any], local: Collection[Key]) -> set[Key]:
    return {
        key
        for key, value in _leaves(doc)
        if isinstance(value, list) and any(map(holds_a_secret, value)) and not _is_under(key, local)
    }


def _is_under(key: Key, keys: Collection[Key]) -> bool:
    return any(key[: len(other)] == other for other in keys)


def _shared(value: Any, local: Collection[Key], never: Collection[str], key: Key = ()) -> Any:
    """What of a value may sync: ABSENT if nothing. never holds keys as the user writes them, joined with dots."""
    if key in local or any(f"{'.'.join(key)}.".startswith(f"{name}.") for name in never if key):
        return ABSENT
    if isinstance(value, dict):
        inside = {name: _shared(item, local, never, (*key, name)) for name, item in value.items()}
        shared: Any = {name: item for name, item in inside.items() if item is not ABSENT}
    elif isinstance(value, list):
        shared = [item for item in value if not holds_a_secret(item) and not _is_own_hook(key, item)]
    else:
        return value
    return ABSENT if value and not shared and key else shared


def _is_own_hook(key: Key, group: Any) -> bool:
    return len(key) == 2 and key[0] == "hooks" and bool(own_handlers(group))


def own_handlers(group: Any) -> list[Any]:
    """The hooks in a group that run memloft hooks run."""
    handlers = group.get("hooks") if isinstance(group, dict) else None
    if not isinstance(handlers, list):
        return []
    return [h for h in handlers if isinstance(h, dict) and _OWN_HOOK.search(str(h.get("command", "")))]


def _separate_own_hooks(doc: Mapping[str, Any]) -> dict[str, Any]:
    """The same settings, with memloft's hooks in groups of their own, so the hooks next to them can sync."""
    hooks = doc.get("hooks")
    if not isinstance(hooks, dict):
        return dict(doc)
    separated: dict[str, Any] = {}
    for event, groups in hooks.items():
        if not isinstance(groups, list):
            separated[event] = groups
            continue
        separated[event] = []
        for group in groups:
            own = own_handlers(group)
            others = [handler for handler in group["hooks"] if handler not in own] if own else []
            separated[event] += [{**group, "hooks": some} for some in (others, own) if some] if own else [group]
    return {**doc, "hooks": separated}


# What changes, by key


def _edit(before: bytes | None, after: bytes | None) -> Edit | None:
    """None if no setting changes. The text still can: a key that one checkout deletes and another brings back ends up
    in another place."""
    if before == after:
        return None
    old, new = (_separate_own_hooks(parse(text)) for text in (before, after))
    kinds: dict[str, list[str]] = {"added": [], "changed": [], "deleted": []}
    for key, kind in _differences(old, new):
        kinds[kind].append(".".join(key))
    if not any(kinds.values()):
        return None
    return Edit(before is None, *(tuple(sorted(keys)) for keys in kinds.values()))


def _differences(old: Any, new: Any, key: Key = ()) -> Iterator[tuple[Key, str]]:
    """Every key with another value, or that is only on one side. Objects are compared key by key."""
    if _same(old, new):
        return
    sides = [side for side in (old, new) if side is not ABSENT]
    if all(isinstance(side, dict) for side in sides) and any(sides):
        before, after = _object(old), _object(new)
        for name in before | after:
            yield from _differences(before.get(name, ABSENT), after.get(name, ABSENT), (*key, name))
    else:
        yield key, "added" if old is ABSENT else "deleted" if new is ABSENT else "changed"


# The merge


@dataclass(frozen=True)
class _Merged:
    mine: Any
    theirs: Any  # differs from mine only in the keys in own
    agreed: Any  # what the next sync compares with. It leaves out the keys in own, so they stay in conflict
    own: tuple[Key, ...] = ()


def _merge(mine: Any, theirs: Any, last: Any, key: Key = ()) -> _Merged:
    if _same(mine, theirs) or _same(theirs, last):
        return _Merged(mine, mine, mine)
    if _same(mine, last):
        return _Merged(theirs, theirs, theirs)
    sides = [side for side in (mine, theirs) if side is not ABSENT]
    if all(isinstance(side, dict) for side in sides):
        return _merge_objects(mine, theirs, last, key)
    if all(isinstance(side, list) for side in sides):
        merged = _merge_lists(*(side if isinstance(side, list) else [] for side in (mine, theirs, last)))
        result = merged if merged or len(sides) == 2 else ABSENT
        return _Merged(result, result, result)
    if len(sides) == 1:  # one side deleted it, the other changed it: as with notes, the change stays
        return _Merged(sides[0], sides[0], sides[0])
    return _Merged(mine, theirs, ABSENT, (key,))


def _merge_objects(mine: Any, theirs: Any, last: Any, key: Key) -> _Merged:
    both = mine is not ABSENT and theirs is not ABSENT
    ours, stored, base = (_object(side) for side in (mine, theirs, last))
    parts = {
        name: _merge(ours.get(name, ABSENT), stored.get(name, ABSENT), base.get(name, ABSENT), (*key, name))
        for name in [*ours, *(name for name in stored if name not in ours)]
    }

    def collect(values: dict[str, Any]) -> Any:
        found = {name: value for name, value in values.items() if value is not ABSENT}
        return found if found or both else ABSENT

    return _Merged(
        collect({name: part.mine for name, part in parts.items()}),
        collect({name: part.theirs for name, part in parts.items()}),
        collect({name: part.agreed for name, part in parts.items()}),
        tuple(own for part in parts.values() for own in part.own),
    )


def _merge_lists(mine: list[Any], theirs: list[Any], last: list[Any]) -> list[Any]:
    """Every item that either side added, and those neither side removed."""
    ours, stored, base = ({_text(item) for item in side} for side in (mine, theirs, last))
    keep = (ours & stored) | ((ours | stored) - base)
    return [item for item in mine if _text(item) in keep] + [
        item for item in theirs if _text(item) in keep and _text(item) not in ours
    ]


def _same(a: Any, b: Any) -> bool:
    if a is ABSENT or b is ABSENT:
        return a is b
    return _text(_sorted_lists(a)) == _text(_sorted_lists(b))


def _sorted_lists(value: Any) -> Any:
    """The value with its lists as sets: the order of their items doesn't count, and neither does one listed twice.
    Within an item, order does count."""
    if isinstance(value, dict):
        return {name: _sorted_lists(inside) for name, inside in value.items()}
    return [sorted({_text(item) for item in value})] if isinstance(value, list) else value


def _text(value: Any) -> str:
    """Equal for equal JSON values only. In Python, true and 1 are equal too."""
    return json.dumps(value, sort_keys=True)


def _object(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# Reading and writing the file


def _updated(old: bytes | None, doc: dict[str, Any], shared: Any, merged: Any) -> bytes | None:
    """The file with what is shared in it replaced by the merged values. The same bytes if that changes nothing."""
    if _same(shared, merged):
        return old
    return layout(_object(_put_back(_separate_own_hooks(doc), shared, merged)), old or b"")


def _put_back(original: Any, shared: Any, merged: Any) -> Any:
    """The merged value, with what stays on this machine where it was in the original."""
    if _same(shared, merged):
        return original
    if isinstance(original, dict) and (merged is ABSENT or isinstance(merged, dict)):
        old, new = _object(shared), _object(merged)
        values = {name: _put_back(v, old.get(name, ABSENT), new.get(name, ABSENT)) for name, v in original.items()}
        values |= {name: value for name, value in new.items() if name not in original}
        values = {name: value for name, value in values.items() if value is not ABSENT}
        return values if values or merged is not ABSENT else ABSENT
    if isinstance(original, list) and (merged is ABSENT or isinstance(merged, list)):
        new_items = [] if merged is ABSENT else merged
        here, known, wanted = (
            {_text(item) for item in side} for side in (original, shared if isinstance(shared, list) else [], new_items)
        )
        items = [item for item in original if _text(item) not in known or _text(item) in wanted]
        items += [item for item in new_items if _text(item) not in here]
        return items if items or merged is not ABSENT else ABSENT
    return merged


def _read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def parse(data: bytes | None) -> dict[str, Any]:
    """The file's contents. Raises ValueError if it isn't JSON with an object in it."""
    if data is None:
        return {}

    def refuse(constant: str) -> None:
        raise ValueError(f"{constant} isn't JSON")

    doc = json.loads(data.decode("utf-8-sig"), parse_constant=refuse)
    if not isinstance(doc, dict):
        raise ValueError("not an object")
    json.dumps(doc, ensure_ascii=False).encode("utf-8")  # half a character (\ud800) can't be written back
    return doc


def layout(doc: dict[str, Any], old: bytes) -> bytes:
    """The file's text, laid out like the old one."""
    indent = re.search(rb'^([ \t]+)"', old, re.MULTILINE)
    text = json.dumps(doc, indent=indent[1].decode() if indent else 2, ensure_ascii=False) + "\n"
    if b"\r\n" in old:
        text = text.replace("\n", "\r\n")
    return (b"\xef\xbb\xbf" if old.startswith(b"\xef\xbb\xbf") else b"") + text.encode("utf-8")

import json
from dataclasses import replace
from pathlib import Path

import pytest

from memloft.agents import CLAUDE, Folder
from memloft.manifest import Entry, Manifest, ManifestError, Pair, home_pair, load, save

URL = "git@github.com:you/memories.git"
PAIR = Pair("projects/app/memory", "claude-code/repos/github.com/you/app/memory")
ENTRIES = {"build.md": Entry("abc"), "café.md": Entry("def", kept=True)}


def test_it_reads_back_what_it_saved(tmp_path: Path) -> None:
    path = tmp_path / ".memloft" / "manifest.json"
    manifest = Manifest(URL, commit="1f0c5a7e", last_sync="2026-12-14T18:30:00Z", started_over=True, marked=True)
    manifest = manifest.updated(PAIR, ENTRIES)
    save(path, manifest)
    assert load(path, URL) == manifest
    assert [p.name for p in path.parent.iterdir()] == ["manifest.json"]


def test_what_an_earlier_memloft_wrote_still_loads(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    manifest = Manifest(URL).updated(PAIR, ENTRIES)
    save(path, manifest)
    old = json.loads(path.read_bytes()) | {"settings": [{"machine": "a", "repo": "b", "values": {"model": "opus"}}]}
    del old["commit"], old["started_over"], old["marked"]
    path.write_text(json.dumps(old), encoding="utf-8")
    assert load(path, URL) == manifest
    save(path, load(path, URL))
    assert "opus" not in path.read_text(encoding="utf-8")


def test_without_a_file_nothing_was_synced(tmp_path: Path) -> None:
    assert load(tmp_path / "manifest.json", URL) == Manifest(URL)


def test_another_memory_repo_starts_over(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    save(path, Manifest(URL).updated(PAIR, ENTRIES))
    assert load(path, "git@github.com:you/other.git") == Manifest("git@github.com:you/other.git")


def test_a_folder_that_now_syncs_with_another_project_starts_over() -> None:
    moved = Pair(PAIR.machine, "claude-code/repos/github.com/you/renamed/memory")
    manifest = Manifest(URL).updated(PAIR, ENTRIES)
    assert manifest.entries(moved) == {}
    assert manifest.updated(moved, {}).entries(PAIR) == {}


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"version": 1, "repo": 3, "folders": []}', "\xff"])
def test_a_damaged_file_is_an_error_that_says_what_to_do(tmp_path: Path, text: str) -> None:
    path = tmp_path / "manifest.json"
    path.write_bytes(text.encode("latin-1"))
    with pytest.raises(ManifestError, match="Delete it and sync again"):
        load(path, URL)


def test_a_file_from_a_newer_memloft_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    path.write_text('{"version": 2}', encoding="utf-8")
    with pytest.raises(ManifestError, match="update memloft"):
        load(path, URL)


def test_two_folders_with_the_same_one_inside_are_kept_apart() -> None:
    other = Folder("other", ".other", ())
    # As 0.1.0 wrote them: another name would make every file look new
    assert home_pair(CLAUDE) == Pair("", "claude-code/home")
    assert home_pair(CLAUDE, "skills") == Pair("skills", "claude-code/home/skills")
    assert home_pair(other) == Pair("~/.other", "other/home")
    assert home_pair(other, "skills") == Pair("~/.other/skills", "other/home/skills")
    manifest = Manifest(URL).updated(home_pair(CLAUDE, "skills"), ENTRIES).updated(home_pair(other, "skills"), {})
    assert manifest.entries(home_pair(CLAUDE, "skills")) == ENTRIES


def test_leaving_out_a_folder_keeps_the_others(tmp_path: Path) -> None:
    other = Folder("other", ".other", ())
    claudes = [home_pair(CLAUDE), home_pair(CLAUDE, "rules"), PAIR]
    others = [home_pair(other), home_pair(other, "skills")]
    checkout = Pair(str(tmp_path.resolve()), "claude-code/repos/github.com/you/app")
    manifest = Manifest(URL, {pair: ENTRIES for pair in (*claudes, *others, checkout)}, marked=True)
    assert manifest.without(CLAUDE) == replace(manifest, folders=dict.fromkeys([*others, checkout], ENTRIES))
    assert manifest.without(other) == replace(manifest, folders=dict.fromkeys([*claudes, checkout], ENTRIES))
    assert manifest.has(CLAUDE) and manifest.has(other)
    assert not manifest.without(CLAUDE).has(CLAUDE) and not manifest.without(other).has(other)
    assert not Manifest(URL).updated(PAIR, {}).has(CLAUDE)

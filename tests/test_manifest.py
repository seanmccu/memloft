from pathlib import Path

import pytest

from memloft.manifest import Entry, Manifest, ManifestError, Pair, load, save

URL = "git@github.com:you/memories.git"
PAIR = Pair("projects/app/memory", "claude-code/repos/github.com/you/app/memory")
ENTRIES = {
    "build.md": Entry("abc"),
    "café.md": Entry(
        "def", kept=True, copy_deleted=True, origin="github.com/you/site", machines=("laptop-7", "desktop-2")
    ),
}


def test_it_reads_back_what_it_saved(tmp_path: Path) -> None:
    path = tmp_path / ".memloft" / "manifest.json"
    manifest = Manifest(URL, last_sync="2026-12-14T18:30:00Z").updated(PAIR, ENTRIES)
    save(path, manifest)
    assert load(path, URL) == manifest
    assert [p.name for p in path.parent.iterdir()] == ["manifest.json"]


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


def test_a_manifest_from_before_notes_were_copied_is_read(tmp_path: Path) -> None:
    path = tmp_path / "manifest.json"
    save(path, Manifest(URL).updated(PAIR, {"build.md": Entry("abc")}))
    path.write_text(path.read_text(encoding="utf-8").replace(',\n          "origin": null', ""), encoding="utf-8")
    assert "origin" not in path.read_text(encoding="utf-8")
    assert load(path, URL).entries(PAIR) == {"build.md": Entry("abc")}

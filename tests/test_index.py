from collections.abc import Mapping
from pathlib import Path

import pytest

from memloft.index import contents, entry, has_own_text, preview, rebuild

BUILD = b"""---
name: build-steps
description: "How to build: run make, then \\"make install\\""
metadata:
  type: project
  name: not-this-one
---

Run make.
"""


def test_each_note_gets_a_line_with_its_name_and_description() -> None:
    assert contents({"tests.md": b"---\nname: tests\ndescription: Run pytest\n---\n", "build.md": BUILD}).decode() == (
        '- [build-steps](build.md) — How to build: run make, then "make install"\n- [tests](tests.md) — Run pytest\n'
    )


def test_a_note_about_one_machine_says_so_in_its_description() -> None:
    note = b"---\nname: build\ndescription: Only on desktop-2: it runs from D:\nmachine: not-read\n---\n"
    assert entry("build.md", note) == "- [build](build.md) \u2014 Only on desktop-2: it runs from D:"


@pytest.mark.parametrize(
    "note", [b"", b"No frontmatter", b"---\nname: never ends\n", b"---\nname:\n---\n", b"\xff\xfe"]
)
def test_a_note_that_says_nothing_is_listed_by_its_file(note: bytes) -> None:
    assert entry("odd note.md", note) == "- [odd note](odd note.md)"


def test_old_lines_go_and_the_result_is_the_same_the_next_time() -> None:
    old = b"- [Build](build.md) \xe2\x80\x94 an old line\r\n- [Gone](gone.md) \xe2\x80\x94 its note was deleted\r\n"
    notes = {"build.md": BUILD, "a [b](c).md": b"---\nname: odd [name](x.md)\n---\n"}
    new = contents(notes, old)
    assert new == contents(notes)
    assert contents(notes, new) == new


def test_text_that_is_not_in_a_note_stays() -> None:
    text = "# Memory\n\nAlways use tabs.\n- [x] see [build](build.md)\n- [site](https://example.com/a.md)\n"
    old = text.encode() + b"caf\xe9\n- [Build](build.md)\n"
    new = contents({"build.md": BUILD}, old)
    assert new.startswith(text.encode() + b"caf\xe9\n\n- [build-steps](build.md)")
    assert contents({"build.md": BUILD}, new) == new


def test_rebuild_lists_the_notes_in_the_folder(tmp_path: Path) -> None:
    (tmp_path / "build.md").write_bytes(BUILD)
    (tmp_path / "data.json").write_bytes(b"{}")
    (tmp_path / "folder.md").mkdir()
    assert rebuild(tmp_path)
    assert (tmp_path / "MEMORY.md").read_bytes() == contents({"build.md": BUILD})
    assert sorted(path.name for path in tmp_path.iterdir()) == ["MEMORY.md", "build.md", "data.json", "folder.md"]


def test_an_index_that_is_right_is_not_written_again(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "build.md").write_bytes(BUILD)
    rebuild(tmp_path)
    monkeypatch.setattr("memloft.files.replace", lambda *_: pytest.fail("written again"))
    assert not rebuild(tmp_path)


def test_a_folder_without_notes_gets_no_index_but_keeps_the_one_it_has(tmp_path: Path) -> None:
    assert not rebuild(tmp_path / "missing")
    assert not rebuild(tmp_path)
    assert not (tmp_path / "MEMORY.md").exists()
    (tmp_path / "MEMORY.md").write_bytes(b"- [Gone](gone.md)\n")
    assert rebuild(tmp_path)
    assert (tmp_path / "MEMORY.md").read_bytes() == b""


def test_what_claude_writes_to_the_index_during_a_rebuild_stays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "build.md").write_bytes(BUILD)
    index = tmp_path / "MEMORY.md"
    index.write_bytes(b"old\n")

    def write_too(notes: Mapping[str, bytes], old: bytes = b"") -> bytes:
        index.write_bytes(b"new from Claude\n")
        return contents(notes, old)

    monkeypatch.setattr("memloft.index.contents", write_too)
    assert not rebuild(tmp_path)
    assert index.read_bytes() == b"new from Claude\n"
    monkeypatch.undo()
    assert rebuild(tmp_path)
    assert index.read_bytes().startswith(b"new from Claude\n\n- [build-steps]")


@pytest.mark.parametrize(
    ("index", "expected"),
    [
        (None, False),
        (b"", False),
        (b"# Memory\r\n\r\n- [Build](build.md) - how\r\n", False),
        (b"- [Build](build.md)\nAlways use tabs.\n", True),
    ],
)
def test_text_that_is_only_in_the_index_is_found(tmp_path: Path, index: bytes | None, expected: bool) -> None:
    if index is not None:
        (tmp_path / "MEMORY.md").write_bytes(index)
    assert has_own_text(tmp_path) is expected


def test_a_write_that_fails_leaves_the_old_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "build.md").write_bytes(BUILD)
    (tmp_path / "MEMORY.md").write_bytes(b"old\n")

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(OSError, match="disk full"):
        rebuild(tmp_path)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {"MEMORY.md": b"old\n", "build.md": BUILD}


def test_preview_says_what_rebuild_will_do_and_writes_nothing(tmp_path: Path) -> None:
    assert preview(tmp_path / "none", {}, {}) == (None, None)
    (tmp_path / "a.md").write_bytes(b"a")
    (tmp_path / "b.md").write_bytes(b"b")
    (tmp_path / "MEMORY.md").write_bytes(b"mine\n")
    old, new = preview(tmp_path, {"a.md": b"a", "b.md": b"b"}, {"b.md": b"b", "c.md": b"c"})
    assert (old, (tmp_path / "MEMORY.md").read_bytes()) == (b"mine\n", b"mine\n")
    (tmp_path / "a.md").unlink()
    (tmp_path / "c.md").write_bytes(b"c")
    rebuild(tmp_path)
    assert (tmp_path / "MEMORY.md").read_bytes() == new


def test_a_note_in_a_folder_gets_no_line_in_the_index(tmp_path: Path) -> None:
    (tmp_path / "build.md").write_bytes(BUILD)
    (tmp_path / "deeper").mkdir()
    (tmp_path / "deeper" / "note.md").write_bytes(BUILD)
    assert preview(tmp_path, {}, {"build.md": BUILD, "deeper/note.md": BUILD})[1] == contents({"build.md": BUILD})
    assert rebuild(tmp_path)
    assert (tmp_path / "MEMORY.md").read_bytes() == contents({"build.md": BUILD})

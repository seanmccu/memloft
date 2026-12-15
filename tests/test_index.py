from pathlib import Path

import pytest

from memloft.index import contents, entry, frontmatter, rebuild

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


@pytest.mark.parametrize(
    ("value", "description"),
    [
        ("plain text", "plain text"),
        ("colons: fine, and so is issue #5", "colons: fine, and so is issue #5"),  # not valid YAML, but Claude does it
        ("'it''s quoted'", "it's quoted"),
        (r'"a path \d YAML refuses"', r"a path \d YAML refuses"),
        (r'"two\nlines"', "two lines"),
        (">-\n  folded\n  text", "folded text"),
        ("starts here\n  and goes on", "starts here and goes on"),
    ],
)
def test_a_description_is_one_line_however_it_is_written(value: str, description: str) -> None:
    note = f"---\nname: n\ndescription: {value}\nother: x\n---\n"
    for text in (note, note.replace("\n", "\r\n")):
        assert frontmatter(text.encode())["description"] == description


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


def test_a_write_that_fails_leaves_the_old_index(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "build.md").write_bytes(BUILD)
    (tmp_path / "MEMORY.md").write_bytes(b"old\n")

    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("os.replace", fail)
    with pytest.raises(OSError, match="disk full"):
        rebuild(tmp_path)
    assert {path.name: path.read_bytes() for path in tmp_path.iterdir()} == {"MEMORY.md": b"old\n", "build.md": BUILD}

from memloft.versions import conflict_name, digest, lf, original_name

NOTE = b"""---
name: build
metadata:
  type: project
  originSessionId: 11111111
  modified: 2026-12-14T10:00:00Z
---

Run make.
"""


def test_claude_codes_bookkeeping_is_not_a_difference() -> None:
    later = NOTE.replace(b"11111111", b"22222222").replace(b"T10", b"T11")
    assert digest(later) == digest(NOTE)


def test_line_endings_are_not_a_difference() -> None:
    windows = NOTE.replace(b"\n", b"\r\n")
    mixed = NOTE.replace(b"\n", b"\r\n", 3)
    assert digest(windows) == digest(mixed) == digest(NOTE)
    assert conflict_name("build.md", windows) == conflict_name("build.md", mixed) == conflict_name("build.md", NOTE)


def test_linux_line_endings_are_made_only_once() -> None:
    twice = NOTE.replace(b"\n", b"\r\r\n")
    assert lf(twice) == lf(NOTE) == NOTE
    assert digest(twice) == digest(NOTE)
    assert lf(b"one\rtwo\r") == b"one\rtwo\r"


def test_anything_else_is() -> None:
    changes = [
        NOTE.replace(b"Run make.", b"Run ninja."),
        NOTE.replace(b"type: project", b"type: user"),
        NOTE + b"modified: the text of a note\n",
        NOTE.replace(b"name: build\n", b"name: build\nmodified: by hand\n"),  # not under metadata:
        b"",
    ]
    assert len({digest(note) for note in [NOTE, *changes]}) == len(changes) + 1


def test_a_field_of_the_same_name_deeper_in_metadata_is_a_difference() -> None:
    nested = NOTE.replace(b"  type: project\n", b"  type: project\n  release:\n    modified: monday\n")
    assert digest(nested) != digest(nested.replace(b"monday", b"friday"))


def test_frontmatter_that_never_ends_is_text() -> None:
    assert digest(b"---\nmetadata:\n  modified: 1\n") != digest(b"---\nmetadata:\n  modified: 2\n")


def test_a_second_version_is_named_after_the_note_and_its_contents() -> None:
    name = conflict_name("build.md", NOTE)
    assert name.startswith("build.conflict-") and name.endswith(".md")
    assert conflict_name("build.md", NOTE) == name != conflict_name("build.md", NOTE + b"x")
    assert original_name(name) == original_name("build.md") == "build.md"


def test_a_second_version_of_a_second_version_belongs_to_the_same_note() -> None:
    assert original_name(conflict_name(conflict_name("build.md", NOTE), b"other")) == "build.md"
    assert conflict_name(conflict_name("build.md", NOTE), b"other") == conflict_name("build.md", b"other")

import pytest

from memloft.frontmatter import fields, machines, with_machines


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
        assert fields(text.encode())["description"] == description


@pytest.mark.parametrize(
    ("frontmatter", "expected"),
    [
        ("name: n", None),
        ("metadata:\n  type: user", None),
        ("metadata:\n  release:\n    machine: deeper", None),
        ("machine: laptop-7", ("laptop-7",)),
        ('machine: "Sam\'s laptop, the old one"', ("Sam's laptop, the old one",)),
        ("metadata:\n  type: user\n  machine: laptop-7\n  modified: 1", ("laptop-7",)),
        ("machine: [laptop-7, \"a, b\", 'it''s']", ("laptop-7", "a, b", "it's")),
        ("machine:\n  - laptop-7\n  - desktop-2\nname: n", ("laptop-7", "desktop-2")),
        ("machine:\n- laptop-7\n- desktop-2\nname: n", ("laptop-7", "desktop-2")),
        ("metadata:\n    machine:\n    - laptop-7\n    type: user", ("laptop-7",)),
        ("machine:", ()),
        ("machine: []", ()),
        ("metadata:\n  machine: null", ()),
    ],
)
def test_the_machines_are_read_however_they_are_written(frontmatter: str, expected: tuple[str, ...] | None) -> None:
    note = f"---\n{frontmatter}\n---\nmachine: not-this-one\n"
    for text in (note, note.replace("\n", "\r\n"), "\ufeff" + note):
        assert machines(text.encode()) == expected


@pytest.mark.parametrize(
    ("note", "expected"),
    [
        ("---\nname: n\n---\nText\n", '---\nname: n\nmetadata:\n  machine: "pc"\n---\nText\n'),
        ("---\nmetadata:\n    type: user\n---\n", '---\nmetadata:\n    machine: "pc"\n    type: user\n---\n'),
        ("---\nmetadata:\n---\n", '---\nmetadata:\n  machine: "pc"\n---\n'),
        ("---\nmetadata: {type: user}\n---\n", '---\nmetadata: {type: user}\nmachine: "pc"\n---\n'),
        ("Only text\n", '---\nmetadata:\n  machine: "pc"\n---\n\nOnly text\n'),
        ("---\nnever ends\n", '---\nmetadata:\n  machine: "pc"\n---\n\n---\nnever ends\n'),
        ("", '---\nmetadata:\n  machine: "pc"\n---\n\n'),
    ],
)
def test_the_machine_is_added_and_nothing_else_changes(note: str, expected: str) -> None:
    assert with_machines(note.encode(), ("pc",)).decode() == expected
    assert with_machines(b"\xef\xbb\xbf" + note.encode(), ("pc",)) == b"\xef\xbb\xbf" + expected.encode()
    if "\n" in note:
        windows = with_machines(note.replace("\n", "\r\n").encode(), ("pc",))
        assert windows.decode() == expected.replace("\n", "\r\n")


@pytest.mark.parametrize(
    "names", [("laptop-7",), ("null-island", "a, b"), ('the "big" one]', "caf\u00e9", "it's", "c:\\d")]
)
def test_the_machines_added_are_the_ones_read_back(names: tuple[str, ...]) -> None:
    assert machines(with_machines(b"---\nname: n\n---\ncaf\xe9\n", names)) == names

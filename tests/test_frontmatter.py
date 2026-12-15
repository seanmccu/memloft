import pytest

from memloft.frontmatter import fields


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

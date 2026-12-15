import pytest

from memloft.sharing import Copy, copy_name, copy_of, listed_projects, tag
from memloft.versions import conflict_name, original_name

APP, SITE = "github.com/you/app", "github.com/you/site"


@pytest.mark.parametrize(
    "field",
    [
        f"repos: [{APP}, {SITE}]",
        f"repos: ['{APP}', \"{SITE}\"]  # both",
        f"repos:\n  - {APP}\n  - {SITE}",
        f"repos:\n- {APP}\n# and\n\n- {SITE}",
        f"repos:\n  [\n    {APP},\n    {SITE}\n  ]",
        f"repos: {APP}, {SITE}",
        f"metadata:\n  type: project\n  repos: [{APP}, {SITE}]\n  modified: 1",
        f"metadata:\n    repos:\n    - {APP}\n    - {SITE}\n    type: project",
        f"repos: {APP}\nmetadata:\n  repos: {SITE}",
        "repos: [https://github.com/You/App.git, git@github.com:you/site.git]",
    ],
)
def test_the_projects_are_found_however_they_are_written(field: str) -> None:
    note = f"---\nname: n\n{field}\ndescription: github.com/you/other\n---\nText\n"
    for text in (note, note.replace("\n", "\r\n")):
        assert listed_projects(text.encode()) == {APP, SITE}


@pytest.mark.parametrize(
    "note",
    [
        "",
        f"repos: {APP}",
        f"---\nrepos: {APP}\n",
        f"---\nname: n\n---\nrepos: {APP}\n",
        f"---\nmetadata:\n  other:\n    repos: {APP}\n---\n",
        f"---\nother:\n  repos: {APP}\n---\n",
        f"---\ndescription: what repos: {APP} means\n---\n",
        "---\nrepos:\n---\n",
        "---\nrepos: []\n---\n",
        "---\nrepos: [app, ~, '../..', >-]\n---\n",
    ],
)
def test_anything_else_lists_no_project(note: str) -> None:
    assert listed_projects(note.encode()) == frozenset()


@pytest.mark.parametrize("note", ["build.md", "a.b c.md", ".md", conflict_name("build.md", b"ours"), "x.from-y.md"])
def test_a_copys_name_says_which_note_it_is_a_copy_of(note: str) -> None:
    name = copy_name(note, tag(APP))
    assert copy_of(name) == Copy(note, tag(APP))
    assert copy_of(note) is None


def test_the_second_version_of_a_copy_is_a_copy_of_the_second_version() -> None:
    copy = copy_name("build.md", tag(APP))
    assert conflict_name(copy, b"ours") == copy_name(conflict_name("build.md", b"ours"), tag(APP))
    assert original_name(conflict_name(copy, b"ours")) == copy


def test_a_tag_has_the_projects_name_and_is_its_own() -> None:
    assert tag(APP).startswith("app-")
    assert tag(APP) != tag("gitlab.com/you/app")
    assert copy_of(copy_name("build.md", tag("host/you/odd.from-né:me"))) is not None

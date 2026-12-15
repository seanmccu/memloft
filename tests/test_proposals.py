import json
from typing import Any

import pytest

from memloft.proposals import CLAUDE_MD, AskError, Change, Proposals, Task, consolidate, find_tasks, project_of, prompt

APP = "claude-code/repos/github.com/you/app/memory"
SITE = "claude-code/repos/github.com/you/site/memory"
CONFLICT = f"{APP}/build.conflict-0123456789ab.md"


def note(name: str, text: str, more: str = "") -> bytes:
    return f"---\nname: {name}\ndescription: {text}\nmetadata:\n  type: project\n{more}---\n\n{text}\n".encode()


BUILD = note("build", "Run make to build the release")
LINT = note("lint", "Ruff checks formatting before every commit")
FILES = {f"{APP}/build.md": BUILD, CONFLICT: note("build", "Run ninja instead"), f"{SITE}/lint.md": LINT}


def change(path: str, content: str | None, reason: str = "why") -> dict[str, Any]:
    return {"path": path, "content": content, "reason": reason}


def settle(files: dict[str, bytes], *changes: dict[str, Any], claude_md: bool = True) -> Proposals:
    """What comes of Claude Code answering the first question with these changes, and the rest with none."""
    answers = iter([{"changes": list(changes)}])
    return consolidate(files, find_tasks(files), lambda _: next(answers, {"changes": []}), claude_md=claude_md)


def problem(files: dict[str, bytes], *changes: dict[str, Any], claude_md: bool = True) -> str:
    done = settle(files, *changes, claude_md=claude_md)
    assert done.files() == {}  # nothing of an answer is used if any of it can't be
    return "".join(done.failed.values())


@pytest.mark.parametrize(
    ("path", "project"),
    [
        (f"{APP}/build.md", "github.com/you/app"),
        ("claude-code/repos/github.com/you/app/CLAUDE.local.md", "github.com/you/app"),
        # A project that is itself called memory
        ("claude-code/repos/github.com/you/memory/CLAUDE.local.md", "github.com/you/memory"),
        ("claude-code/repos/github.com/you/memory/memory/a.md", "github.com/you/memory"),
        (CLAUDE_MD, ""),
        ("claude-code/home/CLAUDE.conflict-0123456789ab.md", ""),
        ("claude-code/home/settings.json", None),
        ("claude-code/repos/github.com/you/app/settings.local.json", None),
        ("claude-code/repos/github.com/you/app/other.md", None),
        (f"{APP}/MEMORY.md", None),
        (f"{APP}/deeper/a.md", None),
        ("README.md", None),
    ],
)
def test_the_files_consolidation_is_about(path: str, project: str | None) -> None:
    assert project_of(path) == project


def test_without_conflicts_or_duplicates_there_is_nothing_to_do() -> None:
    assert find_tasks({f"{APP}/build.md": BUILD, f"{SITE}/lint.md": LINT, CLAUDE_MD: b"Be brief.\n"}) == []


def test_conflicts_and_kept_notes_are_found_by_project_and_claude_md_comes_first() -> None:
    home = "claude-code/home/CLAUDE.conflict-0123456789ab.md"
    files = {**FILES, CLAUDE_MD: b"a", home: b"b"}
    assert find_tasks(files, {f"{SITE}/lint.md", f"{SITE}/gone.md"}) == [
        Task("", conflicts=(home,)),
        Task("github.com/you/app", conflicts=(CONFLICT,)),
        Task("github.com/you/site", kept=(f"{SITE}/lint.md",)),
    ]


def test_a_note_whose_copy_was_deleted_is_settled_in_its_own_project() -> None:
    shared = note("lint", "Ruff", "  repos: [github.com/you/app]\n")
    files = {f"{SITE}/lint.md": shared}
    copies = {(f"{SITE}/lint.md", "github.com/you/app"), (f"{SITE}/gone.md", "github.com/you/app")}
    tasks = find_tasks(files, copies=copies)
    assert tasks == [Task("github.com/you/site", copies=((f"{SITE}/lint.md", "github.com/you/app"),))]
    assert f"- {SITE}/lint.md (deleted from github.com/you/app)\n" in prompt(tasks[0], files, [], claude_md=True)
    unlisted = note("lint", "Ruff").decode()
    answer = {"changes": [change(f"{SITE}/lint.md", unlisted)]}
    done = consolidate(files, tasks, lambda _: answer, claude_md=True)
    assert done.files() == {f"{SITE}/lint.md": unlisted.encode()}
    assert tasks[0].left({}) is None
    # The next sync settles these: nothing to ask
    assert find_tasks({f"{SITE}/lint.md": LINT}, copies={(f"{SITE}/lint.md", "github.com/you/app")}) == []


def test_claude_can_read_but_not_change_the_notes_where_a_copy_was_deleted() -> None:
    files = {f"{SITE}/lint.md": note("lint", "Ruff", "  repos: [github.com/you/app]\n"), f"{APP}/build.md": BUILD}
    tasks = find_tasks(files, copies={(f"{SITE}/lint.md", "github.com/you/app")})
    asked: list[str] = []

    def ask(question: str) -> Any:
        asked.append(question)
        return {"changes": [change(f"{APP}/build.md", "new")]}

    done = consolidate(files, tasks, ask, claude_md=True)
    before, _, after = asked[0].partition("you can't change or delete them")
    assert f'"{SITE}/lint.md"' in before and f'"{APP}/build.md"' not in before and f'"{APP}/build.md"' in after
    assert "wasn't given this file" in done.failed["github.com/you/site"]


SAME = "Always run the whole test suite before pushing a branch"


@pytest.mark.parametrize(
    ("one", "other", "folder", "found"),
    [
        (note("tests", SAME), note("run-tests", SAME + " anywhere"), APP, True),
        (note("tests", SAME), note("run-tests", SAME), SITE, True),
        (note("tests", SAME), LINT, APP, False),
        # Described the same, but not saying the same: only likely in one project
        (
            note("tests", SAME) + b"With pytest, in parallel",
            note("tests", SAME) + b"Using cargo nextest alone",
            APP,
            True,
        ),
        (
            note("tests", SAME) + b"With pytest, in parallel",
            note("tests", SAME) + b"Using cargo nextest alone",
            SITE,
            False,
        ),
        (note("d", SAME, "  machine: a\n"), note("e", SAME, "  machine: b\n"), APP, False),
        (note("d", SAME, "  machine: a\n"), note("e", SAME, "  machine: a\n"), APP, True),
        (b"", b"", APP, False),
    ],
)
def test_likely_duplicates(one: bytes, other: bytes, folder: str, found: bool) -> None:
    files = {f"{APP}/a.md": one, f"{folder}/b.md": other}
    expected = [Task("github.com/you/app", duplicates=((f"{APP}/a.md", f"{folder}/b.md"),))]
    assert find_tasks(files) == (expected if found else [])


def test_a_conflict_is_settled() -> None:
    merged = note("build", "Run ninja: make is gone").decode()
    done = settle(FILES, change(f"{APP}/build.md", merged, "Ninja\nis newer."), change(CONFLICT, None))
    assert done.files() == {f"{APP}/build.md": merged.encode(), CONFLICT: None}
    assert done.changes["github.com/you/app"][0] == Change(f"{APP}/build.md", BUILD, merged.encode(), "Ninja is newer.")


def test_a_note_moves_to_another_project_and_a_rule_to_claude_md() -> None:
    moved = note("build", "x").decode()
    done = settle(FILES, change(f"{SITE}/build.md", moved), change(f"{APP}/build.md", None), change(CLAUDE_MD, "Rule"))
    assert done.files() == {f"{SITE}/build.md": moved.encode(), f"{APP}/build.md": None, CLAUDE_MD: b"Rule\n"}


@pytest.mark.parametrize(
    ("proposed", "expected"),
    [
        (change(f"{SITE}/lint.md", None), "only delete a file it was given"),
        (change(f"{SITE}/lint.md", "new"), "wasn't given this file"),
        (change(f"{APP}/gone.md", None), "only delete a file it was given"),
        (change(CLAUDE_MD, None), "can't be deleted"),
        (change(f"{APP}/build.md", " \n"), "would be empty"),
        (change(CONFLICT, "kept"), "can only be deleted"),
        (change("claude-code/repos/github.com/you/other/memory/a.md", "x"), "a project in the memory repo"),
        (change(f"{APP}/../../../../../../a.md", "x"), "a project in the memory repo"),
        (change(f"{APP}/MEMORY.md", "x"), "a project in the memory repo"),
        (change("claude-code/home/settings.json", "{}"), "a project in the memory repo"),
        (change("claude-code/repos/github.com/you/app/CLAUDE.local.md", "x"), "a project in the memory repo"),
        (change("memloft.json", "{}"), "a project in the memory repo"),
        (change(f"{APP}/con.md", "x"), "Windows"),
        (change(f"{APP}/a\\b.md", "x"), "Windows"),
        (change(f"{APP}/Build.md", "x"), "upper and lower case"),
    ],
)
def test_a_change_claude_may_not_make_drops_its_whole_answer(proposed: dict[str, Any], expected: str) -> None:
    files = {**FILES, CLAUDE_MD: b"Be brief.\n"}
    assert expected in problem(files, change(CONFLICT, None), proposed)


def test_two_changes_to_one_file_drop_the_answer() -> None:
    assert "two changes" in problem(FILES, change(CONFLICT, None), change(CONFLICT, None))


@pytest.mark.parametrize(
    "answer", [None, {}, {"changes": [1]}, {"changes": [{"path": 1, "content": "", "reason": ""}]}]
)
def test_an_answer_in_another_shape_is_refused(answer: Any) -> None:
    done = consolidate(FILES, find_tasks(FILES), lambda _: answer, claude_md=True)
    assert "isn't a list of changes" in done.failed["github.com/you/app"]


def test_claude_md_is_left_alone_if_it_isnt_synced() -> None:
    assert "a project in the memory repo" in problem(FILES, change(CLAUDE_MD, "Rule"), claude_md=False)
    task = find_tasks(FILES)[0]
    assert CLAUDE_MD in prompt(task, FILES, [], claude_md=True)
    assert CLAUDE_MD not in prompt(task, FILES, [], claude_md=False)


def test_a_rewritten_note_keeps_its_machine_and_line_endings() -> None:
    old = note("build", "Runs from D:", "  machine: desktop-2\n").replace(b"\n", b"\r\n")
    done = settle({**FILES, f"{APP}/build.md": old}, change(f"{APP}/build.md", note("build", "Runs from E:").decode()))
    new = done.files()[f"{APP}/build.md"]
    assert new is not None and b'  machine: "desktop-2"\r\n' in new and b"E:" in new
    assert new.count(b"\n") == new.count(b"\r\n")


def test_a_file_written_back_as_it_was_is_not_a_change() -> None:
    assert settle(FILES, change(f"{APP}/build.md", BUILD.decode())).changes == {}


def test_claude_sees_the_projects_notes_and_claude_md_but_no_other_projects() -> None:
    local = "claude-code/repos/github.com/you/app/CLAUDE.local.md"
    files = {**FILES, CLAUDE_MD: b"Be brief.\n", local: b"Private\n"}
    asked: list[str] = []

    def ask(question: str) -> Any:
        asked.append(question)
        return {"changes": []}

    consolidate(files, find_tasks(files), ask, claude_md=True)
    (question,) = asked
    shown = [json.loads(line)["path"] for line in question.splitlines() if line.startswith('{"path"')]
    assert shown == [CLAUDE_MD, CONFLICT, f"{APP}/build.md"]
    assert "- github.com/you/site\n" in question
    assert f"- {CONFLICT} (with {APP}/build.md)\n" in question


def test_later_questions_see_the_earlier_answers() -> None:
    files = {**FILES, f"{SITE}/lint.conflict-0123456789ab.md": b"other", CLAUDE_MD: b"Be brief.\n"}
    asked: list[str] = []

    def ask(question: str) -> Any:
        asked.append(question)
        return {"changes": [change(CLAUDE_MD, f"Rules {len(asked)}")]}

    done = consolidate(files, find_tasks(files), ask, claude_md=True)
    assert "Rules 1" not in asked[0] and "Rules 1" in asked[1]
    assert done.files() == {CLAUDE_MD: b"Rules 2\n"}


def test_what_an_earlier_answer_settled_is_not_asked_again() -> None:
    files = {f"{APP}/a.md": note("tests", SAME), f"{SITE}/b.md": note("tests", SAME)}
    tasks = [*find_tasks(files), Task("github.com/you/site", kept=(f"{SITE}/b.md",))]
    answers = iter([{"changes": [change(f"{SITE}/b.md", None)]}])
    assert consolidate(files, tasks, lambda _: next(answers), claude_md=True).files() == {f"{SITE}/b.md": None}


def test_one_failure_leaves_the_other_projects_proposals() -> None:
    files = {**FILES, f"{SITE}/lint.conflict-0123456789ab.md": b"other"}

    def ask(question: str) -> Any:
        if CONFLICT in question:
            raise AskError("too long")
        return {"changes": [change(f"{SITE}/lint.conflict-0123456789ab.md", None)]}

    done = consolidate(files, find_tasks(files), ask, claude_md=True)
    assert done.failed == {"github.com/you/app": "too long"}
    assert done.files() == {f"{SITE}/lint.conflict-0123456789ab.md": None}

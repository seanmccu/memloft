import json
from typing import Any

import pytest

from memloft.proposals import CLAUDE_MD, AskError, Change, Proposals, Task, consolidate, find_tasks, project_of, prompt

APP = "claude-code/repos/github.com/you/app/memory"
SITE = "claude-code/repos/github.com/you/site/memory"
CONFLICT = f"{APP}/build.conflict-0123456789ab.md"


SKILL = "claude-code/home/skills/release/SKILL.md"
SKILL_CONFLICT = "claude-code/home/skills/release/SKILL.conflict-0123456789ab.md"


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
        ("claude-code/home/rules/code/style.md", ""),
        ("claude-code/home/rules/notes.txt", None),
        ("claude-code/home/settings.json", None),
        (SKILL, "skills"),
        (SKILL_CONFLICT, "skills"),
        ("claude-code/home/skills/release/notes.md", None),
        ("claude-code/repos/github.com/you/app/settings.local.json", None),
        ("claude-code/repos/github.com/you/app/other.md", None),
        (f"{APP}/MEMORY.md", None),
        (f"{APP}/deeper/a.md", "github.com/you/app"),
        (f"{APP}/deeper/MEMORY.md", None),
        ("README.md", None),
        ("copilot-cli/home/copilot-instructions.md", "copilot-cli"),
        ("copilot-cli/home/copilot-instructions.conflict-0123456789ab.md", "copilot-cli"),
        ("copilot-cli/home/instructions/code/style.instructions.md", "copilot-cli"),
        ("copilot-cli/home/instructions/notes.md", None),
        ("copilot-cli/home/CLAUDE.md", None),
        ("copilot-cli/home/skills/release/SKILL.md", "copilot-cli skills"),
        ("copilot-cli/repos/github.com/you/app/memory/a.md", None),
        ("shared/home/skills/release/SKILL.md", "shared skills"),
        ("shared/home/copilot-instructions.md", None),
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


def test_a_question_about_skills_has_only_those_in_conflict() -> None:
    review = "claude-code/home/skills/review/SKILL.md"
    skills = {SKILL: b"Tag it.\n", SKILL_CONFLICT: b"Publish it.\n", review: b"Read the diff.\n"}
    files = {**FILES, **skills, CLAUDE_MD: b"Be brief.\n"}
    del files[CONFLICT]
    asked: list[str] = []

    def ask(question: str) -> Any:
        asked.append(question)
        return {"changes": [change(CLAUDE_MD, "Tag it.")]}

    done = consolidate(files, find_tasks(files), ask, claude_md=True)
    (question,) = asked
    assert "Tag it." in question and "Publish it." in question and "are skills, not notes" in question
    assert "Read the diff." not in question and "Be brief." not in question and "Run make" not in question
    assert "it wasn't shown this file" in done.failed["skills"]


def test_a_question_about_rules_has_claude_md_and_only_the_rules_in_conflict() -> None:
    rules = "claude-code/home/rules"
    second = f"{rules}/style.conflict-0123456789ab.md"
    files = {f"{rules}/style.md": b"Use tabs.\n", second: b"Use spaces.\n", f"{rules}/git.md": b"Rebase.\n"}
    files |= {CLAUDE_MD: b"Be brief.\n", f"{APP}/build.md": BUILD}
    (task,) = find_tasks(files)
    assert task == Task("", conflicts=(second,))
    asked: list[str] = []

    def ask(question: str) -> Any:
        asked.append(question)
        return {"changes": []}

    consolidate(files, [task], ask, claude_md=True)
    (question,) = asked
    assert all(text in question for text in ("Use tabs.", "Use spaces.", "Be brief.", "rules for every project, like"))
    assert "Rebase." not in question and "Run make" not in question
    assert (
        "a new file has to be a note of a project in the memory repo, or the first version of a second version shown"
        in problem(files, change(f"{rules}/new.md", "Run make."))
    )


def test_copilot_clis_files_are_settled_by_themselves() -> None:
    own, style = "copilot-cli/home/copilot-instructions.md", "copilot-cli/home/instructions/style.instructions.md"
    second = "copilot-cli/home/instructions/style.instructions.conflict-0123456789ab.md"
    shared, other = "shared/home/skills/release/SKILL.md", "shared/home/skills/release/SKILL.conflict-0123456789ab.md"
    files = {own: b"Be kind.\n", style: b"Use tabs.\n", second: b"Use spaces.\n", CLAUDE_MD: b"Be brief.\n"}
    files |= {shared: b"Tag it.\n", other: b"Publish it.\n", f"{APP}/build.md": BUILD}
    tasks = find_tasks(files)
    assert tasks == [Task("copilot-cli", conflicts=(second,)), Task("shared skills", conflicts=(other,))]
    asked: list[str] = []

    def ask(question: str) -> Any:
        asked.append(question)
        return {"changes": []}

    consolidate(files, tasks, ask, claude_md=True)
    instructions, skills = asked
    assert "shared/home/skills/<name>/SKILL.md holds steps" in skills and "Publish it." in skills
    assert "another coding agent, GitHub Copilot CLI" in instructions and "Use spaces." in instructions
    for question in asked:
        # A note of Claude Code's doesn't become an instruction of another agent's, or the other way round
        assert not any(text in question for text in ("Be brief.", "Be kind.", "Run make", "belongs in"))


def test_copilot_clis_own_instructions_cant_be_deleted() -> None:
    own = "copilot-cli/home/copilot-instructions.md"
    files = {own: b"Be kind.\n", "copilot-cli/home/copilot-instructions.conflict-0123456789ab.md": b"Be brief.\n"}
    assert "it can't be deleted" in problem(files, change(own, None))


def test_a_note_cant_become_a_skill() -> None:
    files = {**FILES, SKILL: b"Tag it.\n"}
    new = "claude-code/home/skills/build/SKILL.md"
    assert (
        "a new file has to be a note of a project in the memory repo, or the first version of a second version shown"
        in problem(files, change(new, "Run make."))
    )
    assert "it wasn't shown this file" in problem(files, change(SKILL, "Run make."))


SAME = "Always run the whole test suite before pushing a branch"


@pytest.mark.parametrize(
    ("one", "other", "folder", "found"),
    [
        (note("tests", SAME), note("run-tests", SAME + " anywhere"), APP, True),
        # Two projects each have their own note, however alike they are
        (note("tests", SAME), note("tests", SAME), SITE, False),
        (note("tests", SAME), LINT, APP, False),
        # Described the same, but not saying the same
        (
            note("tests", SAME) + b"With pytest, in parallel",
            note("tests", SAME) + b"Using cargo nextest alone",
            APP,
            True,
        ),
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


@pytest.mark.parametrize(
    ("second", "first", "other"),
    [
        (
            "claude-code/home/rules/style.conflict-0123456789ab.md",
            "claude-code/home/rules/style.md",
            "claude-code/home/rules/other.md",
        ),
        (SKILL_CONFLICT, SKILL, "claude-code/home/skills/other/SKILL.md"),
        (
            "claude-code/repos/github.com/you/app/CLAUDE.local.conflict-0123456789ab.md",
            "claude-code/repos/github.com/you/app/CLAUDE.local.md",
            "claude-code/repos/github.com/you/app/other.md",
        ),
        (
            "copilot-cli/home/instructions/style.instructions.conflict-0123456789ab.md",
            "copilot-cli/home/instructions/style.instructions.md",
            "copilot-cli/home/instructions/other.instructions.md",
        ),
        (
            "copilot-cli/home/copilot-instructions.conflict-0123456789ab.md",
            "copilot-cli/home/copilot-instructions.md",
            "copilot-cli/home/instructions/other.instructions.md",
        ),
    ],
    ids=["rule", "skill", "CLAUDE.local.md", "Copilot CLI instructions", "Copilot CLI's own instructions"],
)
def test_a_second_version_whose_first_is_gone_is_settled(second: str, first: str, other: str) -> None:
    files = {second: b"Use spaces.\n"}
    done = settle(files, change(first, "Use tabs."), change(second, None))
    assert done.failed == {} and done.files() == {first: b"Use tabs.\n", second: None}
    assert settle(files, change(first, "Use tabs.")).files() == {first: b"Use tabs.\n"}
    assert (
        "a new file has to be a note of a project in the memory repo, or the first version of a second version shown"
        in problem(files, change(second, None), change(other, "Use tabs."))
    )


def test_a_note_moves_to_another_project_and_a_rule_to_claude_md() -> None:
    moved = note("build", "x").decode()
    done = settle(FILES, change(f"{SITE}/build.md", moved), change(f"{APP}/build.md", None), change(CLAUDE_MD, "Rule"))
    assert done.files() == {f"{SITE}/build.md": moved.encode(), f"{APP}/build.md": None, CLAUDE_MD: b"Rule\n"}


@pytest.mark.parametrize(
    ("proposed", "expected"),
    [
        (change(f"{SITE}/lint.md", None), "only delete a file it was shown"),
        (change(f"{SITE}/lint.md", "new"), "wasn't shown this file"),
        (change(f"{APP}/gone.md", None), "only delete a file it was shown"),
        (change(CLAUDE_MD, None), "can't be deleted"),
        (change(f"{APP}/build.md", " \n"), "would be empty"),
        (change(CONFLICT, "kept"), "can only be deleted"),
        (change("claude-code/repos/github.com/you/other/memory/a.md", "x"), "a project in the memory repo"),
        # Other ways to write the path of a file, one that Claude wasn't shown or one that it was
        (change(f"{SITE}//lint.md", "x"), "an empty part"),
        (change(f"{SITE}/./lint.md", "x"), "an empty part"),
        (change(f"{APP}/../../site/memory/lint.md", "x"), "an empty part"),
        (change(f"{APP}//build.md", "x"), "an empty part"),
        (change(f"{APP}//build.md", None), "an empty part"),
        (change(f"{APP}/build.md/", "x"), "an empty part"),
        (change(f"./{APP}/build.md", "x"), "an empty part"),
        (change(f"/{APP}/build.md", "x"), "an empty part"),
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


@pytest.mark.parametrize(
    ("old", "new"),
    [("Build-Drive.md", "build-drive.md"), ("caf\u00e9.md", "cafe\u0301.md"), ("cafe\u0301.md", "caf\u00e9.md")],
    ids=["case", "accent", "accent back"],
)
def test_a_new_name_that_is_the_same_file_on_some_systems_is_refused(old: str, new: str) -> None:
    """There, deleting the old name after the new one was written would leave neither."""
    files = {**FILES, f"{APP}/{old}": LINT}
    write, delete = change(f"{APP}/{new}", LINT.decode()), change(f"{APP}/{old}", None)
    for changes in ((write, delete), (delete, write)):
        assert "one it deletes, only in upper and lower case or in how accents" in problem(files, *changes)


def test_two_files_that_look_alike_already_are_settled_by_deleting_one() -> None:
    one, other = f"{APP}/Build.md", f"{APP}/build.md"
    files = {**FILES, one: LINT}
    assert settle(files, change(one, None)).files() == {one: None}
    assert settle(files, change(other, "Both."), change(one, None)).files() == {other: b"Both.\n", one: None}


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


@pytest.mark.parametrize("lines", [-1, 2], ids=["windows", "mixed"])
def test_a_rewritten_note_has_linux_line_endings(lines: int) -> None:
    new = note("build", "Runs from E:")
    done = settle(FILES, change(f"{APP}/build.md", new.replace(b"\n", b"\r\n", lines).decode()))
    assert done.files()[f"{APP}/build.md"] == new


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

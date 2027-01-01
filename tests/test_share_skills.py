"""Whole syncs with sync.across_agents: ~/.claude/skills and ~/.agents/skills are the same, wherever it is on."""

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import URL, Machine
from test_machine_sync import last_message
from test_skills import contents, link, put

from memloft import machine_sync
from memloft.agents import CLAUDE, SHARED
from memloft.consolidate import read_files
from memloft.machine_sync import MARK, SHARING, File
from memloft.notes import LINK
from memloft.skills import MORE_FILES
from memloft.sync import Side
from memloft.versions import conflict_name
from memloft.working_copy import git

CLAUDES, EVERYONES = ".claude/skills", ".agents/skills"
BOTH = (CLAUDES, EVERYONES)


@pytest.fixture
def machines(first: Machine, second: Machine) -> tuple[Machine, Machine]:
    """Two machines that share their skills. Only the first uses Copilot CLI."""
    one, two = first, second
    (one.home.user / ".copilot").mkdir()
    one.scope = replace(one.scope, agents=("claude-code", "copilot-cli"), share_skills=True)
    two.scope = replace(two.scope, share_skills=True)
    return one, two


def write(machine: Machine, folder: str, name: str, text: bytes) -> None:
    put(machine.home.user, f"{folder}/{name}/SKILL.md", text)


def skills(machine: Machine, folder: str) -> dict[str, bytes]:
    """Every skill in a folder, by its name, or by its path if it is a second version."""
    path = machine.home.user / folder
    return {name.removesuffix("/SKILL.md"): text for name, text in contents(path).items()} if path.exists() else {}


def stored(machine: Machine) -> set[str]:
    copy = machine_sync.open_repo(machine.home, URL)
    copy.pull()
    return {name for name in git(copy.path, "ls-files").split() if "skills/" in name}


def settled(*machines: Machine) -> None:
    """Nothing is left to do on any of them, and all have the same skills in both folders."""
    for machine in machines:
        assert (machine.state().waiting, machine.look_ahead().edits, machine.sync().changes) == ((), (), ())
    assert len({tuple(sorted(skills(m, folder).items())) for m in machines for folder in BOTH}) == 1


def shown(changes: tuple[machine_sync.Change, ...]) -> set[tuple[str, str, str]]:
    return {(str(change.file), change.kind.value, change.origin.value) for change in changes}


def test_a_skill_in_either_folder_reaches_both_on_every_machine(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, CLAUDES, "release", b"tag it\n")
    write(first, EVERYONES, "review", b"read it\n")
    to_repo = {
        ("~/.claude/skills/release/SKILL.md", "added", "machine"),
        ("~/.agents/skills/review/SKILL.md", "added", "machine"),
    }
    assert shown(first.state().waiting) == to_repo
    assert shown(first.sync().changes) == to_repo | {
        ("~/.agents/skills/release/SKILL.md", "added", "repo"),
        ("~/.claude/skills/review/SKILL.md", "added", "repo"),
    }
    assert last_message(first) == "Sync 2 skills"
    assert stored(first) == {"shared/home/skills/release/SKILL.md", "shared/home/skills/review/SKILL.md"}
    second.sync()
    assert skills(second, CLAUDES) == skills(second, EVERYONES) == {"release": b"tag it\n", "review": b"read it\n"}
    settled(first, second)

    write(second, CLAUDES, "review", b"read it twice\n")
    shutil.rmtree(second.home.user / EVERYONES / "release")
    assert shown(second.state().waiting) == {
        ("~/.claude/skills/review/SKILL.md", "changed", "machine"),
        ("~/.agents/skills/release/SKILL.md", "deleted", "machine"),
    }
    second.sync()
    first.sync()
    assert skills(first, CLAUDES) == {"review": b"read it twice\n"}
    settled(first, second)


def test_a_preview_is_what_the_sync_then_does(machines: tuple[Machine, Machine]) -> None:
    first, _ = machines
    write(first, CLAUDES, "release", b"tag it\r\n")
    write(first, EVERYONES, "release", b"tag it twice\n")
    write(first, EVERYONES, "review", b"read it\n")
    ahead = first.look_ahead()
    done = first.sync()
    assert {(edit.file, edit.kind, edit.folder is None) for edit in ahead.edits} == {
        (change.file, change.kind, change.origin is Side.MACHINE) for change in done.changes
    }
    assert ahead.conflicts == done.conflicts


def test_two_versions_at_the_start_are_one_conflict_and_both_stay(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, CLAUDES, "release", b"tag it\n")
    write(first, EVERYONES, "release", b"tag it twice\n")
    conflict = File(None, "skills/release/SKILL.md", "~/.agents")
    assert first.look_ahead().conflicts == first.sync().conflicts == first.state().conflicts == (conflict,)
    other = f"release/{conflict_name('SKILL.md', b'tag it twice\n')}"
    assert second.sync().conflicts == (conflict,)
    for folder in BOTH:
        assert skills(second, folder) == {"release": b"tag it\n", other: b"tag it twice\n"}
    settled(first, second)


def test_a_change_on_both_machines_is_one_conflict(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, CLAUDES, "release", b"tag it\n")
    first.sync()
    second.sync()
    write(first, CLAUDES, "release", b"one\n")
    write(second, EVERYONES, "release", b"two\n")
    first.sync()
    assert len(second.sync().conflicts) == len(first.sync().conflicts) == 1
    settled(first, second)


def test_a_skill_deleted_in_one_folder_and_changed_in_the_other_stays(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, CLAUDES, "release", b"tag it\n")
    first.sync()
    shutil.rmtree(first.home.user / CLAUDES / "release")
    write(first, EVERYONES, "release", b"tag it twice\n")
    assert len(first.sync().conflicts) == 1
    second.sync()
    assert skills(second, CLAUDES) == {"release": b"tag it twice\n"}
    settled(first, second)


@pytest.mark.parametrize("gone", [EVERYONES, ".agents", CLAUDES])
def test_a_folder_that_was_deleted_comes_back_and_deletes_nothing(machines: tuple[Machine, Machine], gone: str) -> None:
    first, _ = machines
    write(first, CLAUDES, "release", b"tag it\n")
    write(first, CLAUDES, "review", b"read it\n")
    first.sync()
    shutil.rmtree(first.home.user / gone)
    # Deleted one by one in the folder that is still there: that counts
    shutil.rmtree(first.home.user / (EVERYONES if gone == CLAUDES else CLAUDES) / "review")
    first.sync()
    assert skills(first, CLAUDES) == {"release": b"tag it\n"}
    settled(first)


def test_a_skill_one_folder_cant_sync_stays_there_and_the_other_still_syncs(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, CLAUDES, "release", b"tag it\n")
    write(first, EVERYONES, "release", b"run it\n")
    put(first.home.user, f"{EVERYONES}/release/run.sh", b"true\n")
    left_out = {File(None, "skills/release", "~/.agents"): MORE_FILES}
    assert first.state().left_out == first.look_ahead().left_out == first.sync().left_out == left_out
    assert skills(first, EVERYONES)["release"] == b"run it\n"
    second.sync()
    assert skills(second, EVERYONES) == {"release": b"tag it\n"}


@pytest.mark.parametrize(("linked", "to"), [BOTH, BOTH[::-1]])
def test_a_folder_that_is_a_link_to_the_other_is_left_alone(
    machines: tuple[Machine, Machine], linked: str, to: str
) -> None:
    first, second = machines
    write(first, to, "release", b"tag it\n")
    (first.home.user / linked).parent.mkdir(exist_ok=True)
    link(first.home.user / linked, first.home.user / to)
    left_out = {File(None, "skills", f"~/{linked.removesuffix('/skills')}"): LINK}
    assert first.state().left_out == first.sync().left_out == left_out
    second.sync()
    assert skills(second, linked) == {"release": b"tag it\n"}


def test_nothing_is_shared_unless_it_is_on(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, CLAUDES, "release", b"tag it\n")
    for off in (
        replace(first.scope, share_skills=False),
        replace(first.scope, instructions=False),
        replace(first.scope, agents=()),
    ):
        first.scope = off
        first.sync()
        assert not (first.home.user / ".agents").exists()
    assert stored(first) == {"claude-code/home/skills/release/SKILL.md"}
    assert not second.state().others_share


def test_turning_it_on_leaves_what_machines_that_dont_share_use(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    on = first.scope, second.scope
    first.scope, second.scope = (replace(scope, share_skills=False) for scope in on)
    write(first, CLAUDES, "release", b"tag it\n")
    write(first, EVERYONES, "review", b"read it\n")
    first.sync()
    second.sync()

    first.scope = on[0]
    first.sync()
    shutil.rmtree(first.home.user / CLAUDES / "release")
    first.sync()
    assert skills(first, CLAUDES) == skills(first, EVERYONES) == {"review": b"read it\n"}
    assert stored(first) == {"claude-code/home/skills/release/SKILL.md", "shared/home/skills/review/SKILL.md"}

    # The other machine loses nothing, hears that it is the odd one out, and can still use its own
    assert second.sync().changes == ()
    assert second.state().others_share and not first.state().others_share
    assert skills(second, CLAUDES) == {"release": b"tag it\n"}

    # What it still has counts as new once it shares too
    second.scope = on[1]
    second.sync()
    first.sync()
    assert skills(first, CLAUDES) == {"release": b"tag it\n", "review": b"read it\n"}
    settled(first, second)


def records(machine: Machine) -> set[str]:
    """The files in the memory repo that say a machine shares."""
    copy = machine_sync.open_repo(machine.home, URL)
    copy.pull()
    return set(copy.stored([SHARING])[SHARING])


def test_the_memory_repo_says_so_even_if_no_skill_moved(machines: tuple[Machine, Machine]) -> None:
    first, _ = machines
    for folder in BOTH:
        write(first, folder, "release", b"tag it\n")
    on, first.scope = first.scope, replace(first.scope, share_skills=False)
    first.sync()
    first.scope = on
    assert first.sync().changes == ()
    assert last_message(first) == "Share skills between agents"
    assert records(first) == {"first.json"}
    copy = machine_sync.open_repo(first.home, URL)
    last = copy.upstream()
    first.sync()
    assert copy.upstream() == last


def as_older_memloft_left_it(machine: Machine) -> None:
    """The manifest as an earlier memloft wrote it, without the field that says whether skills were shared."""
    saved = json.loads(machine.home.manifest.read_bytes())
    del saved["sharing"]
    machine.home.manifest.write_text(json.dumps(saved), encoding="utf-8")


def test_an_older_manifest_still_tells_that_skills_were_shared(first: Machine) -> None:
    first.scope = replace(first.scope, share_skills=True)
    write(first, CLAUDES, "release", b"tag it\n")
    first.sync()
    as_older_memloft_left_it(first)
    shutil.rmtree(first.home.user / EVERYONES / "release")

    assert shown(first.sync().changes) == {
        ("~/.agents/skills/release/SKILL.md", "deleted", "machine"),
        ("~/.claude/skills/release/SKILL.md", "deleted", "repo"),
    }
    assert skills(first, CLAUDES) == skills(first, EVERYONES) == {}
    assert stored(first) == set()


def test_an_older_manifest_still_tells_that_skills_were_not_shared(first: Machine) -> None:
    first.scope = replace(first.scope, share_skills=True)
    write(first, CLAUDES, "release", b"tag it\n")
    first.sync()
    on, first.scope = first.scope, replace(first.scope, share_skills=False)
    first.sync()
    as_older_memloft_left_it(first)
    shutil.rmtree(first.home.user / EVERYONES / "release")
    first.scope = on

    assert shown(first.sync().changes) == {("~/.agents/skills/release/SKILL.md", "added", "repo")}
    assert skills(first, CLAUDES) == skills(first, EVERYONES) == {"release": b"tag it\n"}


def test_turning_sharing_back_on_deletes_no_skill_deleted_in_agents_while_it_was_off(
    machines: tuple[Machine, Machine],
) -> None:
    first, _ = machines
    write(first, CLAUDES, "release", b"tag it\n")
    first.sync()
    off, first.scope = first.scope, replace(first.scope, share_skills=False)
    first.sync()
    shutil.rmtree(first.home.user / EVERYONES / "release")
    first.scope = off

    assert shown(first.sync().changes) == {("~/.agents/skills/release/SKILL.md", "added", "repo")}
    assert skills(first, CLAUDES) == skills(first, EVERYONES) == {"release": b"tag it\n"}
    assert stored(first) == {
        "claude-code/home/skills/release/SKILL.md",
        "shared/home/skills/release/SKILL.md",
    }


def test_turning_sharing_on_for_the_first_time_after_copilot_synced_agents_deletes_no_skill(
    first: Machine,
) -> None:
    (first.home.user / ".copilot").mkdir()
    first.scope = replace(first.scope, agents=("claude-code", "copilot-cli"), share_skills=False)
    write(first, EVERYONES, "review", b"read it\n")
    first.sync()
    assert stored(first) == {"shared/home/skills/review/SKILL.md"}
    first.scope = replace(first.scope, agents=("claude-code",))
    first.sync()
    shutil.rmtree(first.home.user / EVERYONES / "review")
    first.scope = replace(first.scope, share_skills=True)

    assert shown(first.sync().changes) == {
        ("~/.agents/skills/review/SKILL.md", "added", "repo"),
        ("~/.claude/skills/review/SKILL.md", "added", "repo"),
    }
    assert skills(first, CLAUDES) == skills(first, EVERYONES) == {"review": b"read it\n"}
    assert stored(first) == {"shared/home/skills/review/SKILL.md"}


def test_a_machine_that_stops_sharing_takes_its_record_away(machines: tuple[Machine, Machine]) -> None:
    first, second = machines
    write(first, CLAUDES, "release", b"tag it\n")
    first.sync()
    second.sync()
    assert records(first) == {"first.json", "second.json"}
    assert not first.state().others_share and not second.state().others_share

    second.scope = replace(second.scope, share_skills=False)
    second.sync()
    assert records(second) == {"first.json"}
    assert second.state().others_share and not first.state().others_share

    # Once nobody shares, nobody is warned: not even the machine that shared last
    first.scope = replace(first.scope, share_skills=False)
    assert first.sync().changes == ()
    assert last_message(first) == "Stop sharing skills between agents"
    second.sync()
    assert records(first) == set()
    assert not first.state().others_share and not second.state().others_share


def test_turning_it_off_brings_back_a_skill_deleted_while_it_was_on(machines: tuple[Machine, Machine]) -> None:
    """As docs/multiple-agents.md says: while a machine shares, the skills it had to itself in the memory repo stay as
    they were, and turning it off goes on from them."""
    first, _ = machines
    on, first.scope = first.scope, replace(first.scope, share_skills=False)
    write(first, CLAUDES, "release", b"tag it\n")
    first.sync()
    first.scope = on
    first.sync()
    shutil.rmtree(first.home.user / CLAUDES / "release")
    first.sync()
    assert skills(first, CLAUDES) == skills(first, EVERYONES) == {}

    first.scope = replace(on, share_skills=False)
    assert shown(first.sync().changes) == {("~/.claude/skills/release/SKILL.md", "added", "repo")}
    assert skills(first, CLAUDES) == {"release": b"tag it\n"}


@pytest.mark.parametrize(
    ("machine", "file"),
    [
        ("laptop-7", "laptop-7.json"),
        ("Sam's PC", "Sam%27s PC.json"),
        ("a/b:c", "a%2Fb%3Ac.json"),
        ("con", "%con.json"),
        ("work.", "%work..json"),
    ],
)
def test_each_machine_has_a_record_every_system_can_hold(machine: str, file: str) -> None:
    assert machine_sync.record_name(machine) == file


def test_consolidation_sees_the_shared_skills_and_not_the_old_ones(tmp_path: Path) -> None:
    for folder in (CLAUDE, SHARED):
        put(tmp_path, f"{folder.repo_home}/skills/release/SKILL.md", b"tag it\n")
    put(tmp_path, f"{CLAUDE.repo_home}/CLAUDE.md", b"be brief\n")
    old, shared = (f"{folder.repo_home}/skills/release/SKILL.md" for folder in (CLAUDE, SHARED))
    own = f"{CLAUDE.repo_home}/CLAUDE.md"
    assert set(read_files(tmp_path, ["claude-code"], instructions=True)) == {own, old}
    assert set(read_files(tmp_path, ["claude-code"], instructions=True, share_skills=True)) == {own, shared}
    assert read_files(tmp_path, ["claude-code"], instructions=False, share_skills=True) == {}
    assert read_files(tmp_path, [], instructions=True, share_skills=True) == {}


def test_the_mark_is_left_in_both_folders(machines: tuple[Machine, Machine]) -> None:
    _, second = machines
    write(second, CLAUDES, "release", b"tag it\n")
    second.sync()
    assert {path.parent.name for path in second.home.user.glob(f"*/{MARK}")} == {".agents", ".claude"}

"""Notes that list other projects (repos: in their frontmatter) are copied into those projects' folders."""

import itertools
import random
from pathlib import Path

import pytest

from memloft import files
from memloft.manifest import Manifest, load, save
from memloft.notes import repo_folder
from memloft.sharing import copy_name, tag
from memloft.sync import Result, Side, sync_projects
from memloft.versions import conflict_name

APP, SITE, DOCS = "github.com/you/app", "github.com/you/site", "github.com/you/docs"
COPY = copy_name("build.md", tag(APP))  # of app's build.md
Notes = dict[str, bytes]


def note(text: str, *repos: str) -> bytes:
    return f"---\nname: build\nmetadata:\n  repos: [{', '.join(repos)}]\n---\n{text}\n".encode()


def put(folder: Path, name: str, content: bytes | None) -> None:
    if content is None:
        (folder / name).unlink(missing_ok=True)
    else:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(content)


def notes(folder: Path) -> Notes:
    return {p.name: p.read_bytes() for p in folder.glob("*") if p.name != "MEMORY.md"}


class Machine:
    """A user's ~/.claude, with a folder for each project (named after it) and the memory repo's working copy."""

    def __init__(self, root: Path, repo: Path, *projects: str) -> None:
        self.claude_projects, self.repo = root / ".claude" / "projects", repo
        self.projects = {project: [project.rpartition("/")[2]] for project in projects}
        self.manifest = Manifest("url")
        for project in projects:
            put(self.memory(project), "MEMORY.md", b"index")

    def memory(self, project: str) -> Path:
        return self.claude_projects / project.rpartition("/")[2] / "memory"

    def stored(self, project: str) -> Path:
        return self.repo / repo_folder(project)

    def sync(self, save: bool = True) -> dict[str, Result]:
        manifest, results = sync_projects(self.claude_projects, self.repo, self.projects, self.manifest)
        if save:
            self.manifest = manifest
        return results

    def notes(self, project: str) -> Notes:
        return notes(self.memory(project))


@pytest.fixture(params=[(APP, SITE), (SITE, APP)], ids=["app first", "site first"])
def machine(tmp_path: Path, request: pytest.FixtureRequest) -> Machine:
    return Machine(tmp_path / "home", tmp_path / "repo", *request.param)


def settled(machine: Machine) -> bool:
    return all(not result.writes for result in machine.sync().values())


def shared(machine: Machine, text: bytes | None = None) -> bytes:
    """Sync a note of app's that is about site too."""
    text = text or note("v1", APP, SITE)
    put(machine.memory(APP), "build.md", text)
    machine.sync()
    assert machine.notes(SITE) == {COPY: text}
    return text


def test_a_note_that_lists_two_projects_is_in_both_and_kept_once(machine: Machine) -> None:
    text = shared(machine)
    assert machine.notes(APP) == notes(machine.stored(APP)) == {"build.md": text}
    assert not machine.stored(SITE).exists()
    assert f"[build]({COPY})" in (machine.memory(SITE) / "MEMORY.md").read_text(encoding="utf-8")
    assert settled(machine)


def test_a_note_stays_in_its_own_project_even_if_it_does_not_list_it(machine: Machine) -> None:
    text = shared(machine, note("about site only", SITE))
    assert machine.notes(APP) == {"build.md": text}


def test_a_note_that_lists_no_other_project_is_in_its_own_only(machine: Machine) -> None:
    put(machine.memory(APP), "a.md", b"no frontmatter")
    put(machine.memory(APP), "b.md", note("b", APP, DOCS))
    machine.sync()
    assert machine.notes(SITE) == {}


@pytest.mark.parametrize("edited", [APP, SITE])
def test_an_edit_to_either_copy_updates_the_one_note(machine: Machine, edited: str) -> None:
    shared(machine)
    new = note("v2", APP, SITE)
    put(machine.memory(edited), "build.md" if edited == APP else COPY, new)
    results = machine.sync()
    assert machine.notes(APP) == notes(machine.stored(APP)) == {"build.md": new}
    assert machine.notes(SITE) == {COPY: new}
    assert not machine.stored(SITE).exists()
    assert all(result.conflicts == () for result in results.values())
    assert settled(machine)


def test_it_works_between_machines_that_each_have_one_of_the_projects(tmp_path: Path) -> None:
    one = Machine(tmp_path / "one", tmp_path / "repo", APP)
    two = Machine(tmp_path / "two", tmp_path / "repo", SITE)
    put(one.memory(APP), "build.md", note("v1", SITE))
    one.sync()
    two.sync()
    put(two.memory(SITE), COPY, note("v2", SITE))
    two.sync()
    one.sync()
    assert one.notes(APP) == {"build.md": note("v2", SITE)}


def test_every_checkout_of_a_project_gets_the_copy(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", SITE, APP)
    machine.projects[SITE].append("site2")
    text = shared(machine)
    second = machine.claude_projects / "site2" / "memory"
    assert notes(second) == {COPY: text}
    put(second, COPY, note("v2", SITE))
    machine.sync()
    assert machine.notes(SITE) == notes(second) == {COPY: note("v2", SITE)}
    assert machine.notes(APP) == {"build.md": note("v2", SITE)}


def test_two_projects_notes_of_one_name_do_not_get_in_each_others_way(machine: Machine) -> None:
    put(machine.memory(SITE), "build.md", b"site's own")
    put(machine.memory(APP), "build.md", note("app's", SITE))
    put(machine.stored(DOCS), "build.md", note("docs'", SITE))
    results = machine.sync()
    from_docs = copy_name("build.md", tag(DOCS))
    assert machine.notes(SITE) == {
        "build.md": b"site's own",
        COPY: note("app's", SITE),
        from_docs: note("docs'", SITE),
    }
    assert results[SITE].conflicts == () and settled(machine)


def test_a_deleted_copy_is_flagged_and_the_note_stays(machine: Machine) -> None:
    text = shared(machine)
    put(machine.memory(SITE), COPY, None)
    for _ in range(2):
        results = machine.sync()
        assert results[SITE].conflicts == (COPY,) and results[APP].conflicts == ()
        assert machine.notes(APP) == notes(machine.stored(APP)) == {"build.md": text}
        assert machine.notes(SITE) == {}


@pytest.mark.parametrize(
    ("settled_by", "expected"),
    [(note("v2", SITE), {COPY: note("v2", SITE)}), (note("v1", APP), {}), (None, {})],
    ids=["changing it", "not listing the project", "deleting it"],
)
def test_a_deleted_copy_is_settled_by_touching_the_note(
    machine: Machine, settled_by: bytes | None, expected: Notes
) -> None:
    shared(machine)
    put(machine.memory(SITE), COPY, None)
    machine.sync()
    put(machine.stored(APP), "build.md", settled_by)
    assert machine.sync()[SITE].conflicts == ()
    assert machine.notes(SITE) == expected


@pytest.mark.parametrize("text", [None, note("edited", SITE)], ids=["as it was", "edited"])
def test_putting_a_deleted_copy_back_settles_it(machine: Machine, text: bytes | None) -> None:
    text = text or note("v1", APP, SITE)
    shared(machine)
    put(machine.memory(SITE), COPY, None)
    machine.sync()
    put(machine.memory(SITE), COPY, text)
    assert machine.sync()[SITE].conflicts == ()
    assert machine.notes(SITE) == {COPY: text} and machine.notes(APP) == {"build.md": text}
    assert settled(machine)
    put(machine.memory(SITE), COPY, None)  # deleting it again is a new decision
    assert machine.sync()[SITE].conflicts == (COPY,)


def test_a_copy_deleted_while_the_note_changed_comes_back_flagged(machine: Machine) -> None:
    shared(machine)
    put(machine.memory(SITE), COPY, None)
    put(machine.stored(APP), "build.md", note("v2", SITE))
    for _ in range(2):  # nobody put it back: memloft did
        assert machine.sync()[SITE].conflicts == (COPY,)
    assert machine.notes(SITE) == {COPY: note("v2", SITE)}


def test_deleting_the_note_itself_deletes_its_copies(machine: Machine) -> None:
    shared(machine)
    put(machine.memory(APP), "build.md", None)
    results = machine.sync()
    assert machine.notes(APP) == machine.notes(SITE) == notes(machine.stored(APP)) == {}
    assert results[SITE].conflicts == ()


def test_a_copy_edited_while_the_note_was_deleted_brings_it_back(machine: Machine) -> None:
    shared(machine)
    put(machine.stored(APP), "build.md", None)
    put(machine.memory(SITE), COPY, note("v2", SITE))
    machine.sync()
    assert machine.notes(APP) == notes(machine.stored(APP)) == {"build.md": note("v2", SITE)}
    assert machine.notes(SITE) == {COPY: note("v2", SITE)}


@pytest.mark.parametrize("edited", [APP, SITE])
def test_a_note_that_stops_listing_a_project_leaves_its_folder(machine: Machine, edited: str) -> None:
    shared(machine)
    put(machine.memory(edited), "build.md" if edited == APP else COPY, note("v2", APP))
    results = machine.sync()
    assert machine.notes(APP) == notes(machine.stored(APP)) == {"build.md": note("v2", APP)}
    assert results[SITE].conflicts == ()
    if edited == SITE:
        # If the push fails now, nothing else has the edit
        assert machine.notes(SITE) == {COPY: note("v2", APP)}
        assert machine.sync()[SITE].conflicts == ()
    assert machine.notes(SITE) == {}
    assert settled(machine)


def test_an_edit_that_drops_this_project_survives_a_push_that_fails(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", SITE)
    put(machine.stored(APP), "build.md", note("v1", SITE))
    machine.sync()
    put(machine.memory(SITE), COPY, note("v2", APP))
    for _ in range(2):
        machine.sync(save=False)
        put(machine.stored(APP), "build.md", note("v1", SITE))  # the working copy is reset to what the remote has
    machine.sync()
    assert notes(machine.stored(APP)) == {"build.md": note("v2", APP)}
    machine.sync()
    assert machine.notes(SITE) == {}


def test_both_changed_keeps_both_versions_in_the_notes_own_project(machine: Machine) -> None:
    shared(machine)
    theirs, ours = note("theirs", SITE), note("ours", SITE)
    put(machine.stored(APP), "build.md", theirs)
    put(machine.memory(SITE), COPY, ours)
    results = machine.sync()
    expected = {"build.md": theirs, conflict_name("build.md", ours): ours}
    assert machine.notes(APP) == notes(machine.stored(APP)) == expected
    assert machine.notes(SITE) == {copy_name(name, tag(APP)): text for name, text in expected.items()}
    assert results[SITE].conflicts == (COPY,) and results[APP].conflicts == ("build.md",)
    assert settled(machine)


@pytest.mark.parametrize("ours_lists", [(SITE,), (APP,)])
@pytest.mark.parametrize("theirs_lists", [(SITE,), (APP,)])
def test_both_changed_and_not_both_list_the_project(
    machine: Machine, ours_lists: tuple[str], theirs_lists: tuple[str]
) -> None:
    shared(machine)
    theirs, ours = note("theirs", *theirs_lists), note("ours", *ours_lists)
    put(machine.stored(APP), "build.md", theirs)
    put(machine.memory(SITE), COPY, ours)
    assert all(write.before != write.after for write in machine.sync()[SITE].writes)
    machine.sync()  # a copy with an edit in it leaves once the edit was pushed
    both = {"build.md": theirs, conflict_name("build.md", ours): ours}
    assert machine.notes(APP) == notes(machine.stored(APP)) == both
    assert machine.notes(SITE) == {copy_name(n, tag(APP)): t for n, t in both.items() if SITE.encode() in t}
    assert settled(machine)


def test_claude_codes_bookkeeping_in_a_copy_is_not_a_change(machine: Machine) -> None:
    text = shared(machine)
    put(machine.memory(SITE), COPY, text.replace(b"  repos", b"  modified: 5\n  repos"))
    assert settled(machine)


def test_the_manifest_records_where_a_copy_came_from(machine: Machine, tmp_path: Path) -> None:
    shared(machine)
    save(tmp_path / "manifest.json", machine.manifest)
    machine.manifest = load(tmp_path / "manifest.json", "url")
    origins = {name: e.origin for entries in machine.manifest.folders.values() for name, e in entries.items()}
    assert origins == {"build.md": None, COPY: APP}


def test_an_edit_finds_its_way_back_when_only_the_manifest_knows_the_project(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", SITE)
    put(machine.stored(APP), "build.md", note("v1", SITE))
    machine.sync()
    put(machine.stored(APP), "build.md", None)  # app's only note
    put(machine.memory(SITE), COPY, note("v2", SITE))
    machine.sync()
    assert notes(machine.stored(APP)) == {"build.md": note("v2", SITE)}


def test_without_the_manifest_a_copy_is_still_a_copy(machine: Machine) -> None:
    text = shared(machine)
    machine.manifest = Manifest("url")
    assert settled(machine)
    assert machine.notes(SITE) == {COPY: text} and not machine.stored(SITE).exists()


def test_a_copy_of_a_note_from_nowhere_is_left_out(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", SITE)
    put(machine.memory(SITE), COPY, note("v1", SITE))
    result = machine.sync()[SITE]
    assert list(result.left_out) == [COPY] and result.writes == ()
    assert machine.notes(SITE) == {COPY: note("v1", SITE)} and not machine.repo.exists()


def test_a_memory_folder_made_again_gets_its_copies_back(machine: Machine) -> None:
    text = shared(machine)
    for path in machine.memory(SITE).iterdir():
        path.unlink()
    assert machine.sync()[SITE].conflicts == ()
    assert machine.notes(SITE) == {COPY: text}


def test_a_folder_that_now_belongs_to_the_notes_own_project_keeps_no_copy(tmp_path: Path) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", SITE, APP)
    text = shared(machine)
    machine.projects = {APP: ["app", "site"]}  # the checkout's remote changed
    machine.sync()
    assert machine.notes(SITE) == machine.notes(APP) == notes(machine.stored(APP)) == {"build.md": text}


def test_a_note_left_out_of_the_repo_is_reported_only_where_it_matters(machine: Machine) -> None:
    shared(machine)
    put(machine.stored(APP), "build.md", None)
    (machine.stored(APP) / "build.md").mkdir()
    (machine.stored(APP) / "other.md").mkdir()
    results = machine.sync()
    assert sorted(results[APP].left_out) == ["build.md", "other.md"]
    assert list(results[SITE].left_out) == [COPY]
    assert len(machine.notes(SITE)) == 1


def test_an_edit_to_a_copy_is_reported_as_a_change_to_the_note(machine: Machine) -> None:
    shared(machine)
    put(machine.memory(SITE), COPY, note("v2", SITE))
    results = machine.sync()
    assert results[SITE].writes == ()
    assert [(w.side, w.name) for w in results[APP].writes] == [(Side.REPO, "build.md"), (Side.MACHINE, "build.md")]


VERSIONS = (None, note("last", SITE), note("ours", SITE), note("theirs", SITE), note("not site", APP))


@pytest.mark.parametrize("ours", VERSIONS)
@pytest.mark.parametrize("theirs", VERSIONS)
@pytest.mark.parametrize("crash_at", [1, 2, 3, 4, 5])
def test_a_sync_cut_short_is_finished_by_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ours: bytes | None, theirs: bytes | None, crash_at: int
) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", SITE, APP)
    last = shared(machine, note("last", SITE))
    put(machine.memory(SITE), COPY, ours)
    put(machine.stored(APP), "build.md", theirs)
    real, calls = files.replace, itertools.count(1)

    def failing(path: Path, content: bytes) -> None:
        if next(calls) == crash_at:
            raise OSError("the disk is full")
        real(path, content)

    with monkeypatch.context() as m:
        m.setattr(files, "replace", failing)
        try:
            machine.sync(save=False)
        except OSError:
            pass
    machine.sync()
    stored = notes(machine.stored(APP))
    assert machine.notes(APP) == stored and len(stored) <= 2
    assert {ours, theirs} - {None, last} <= set(stored.values())
    machine.sync()  # a copy with an edit in it leaves once the edit was pushed
    assert settled(machine)


@pytest.mark.parametrize("seed", range(15))
def test_machines_that_sync_at_random_end_up_the_same_and_lose_nothing(tmp_path: Path, seed: int) -> None:
    """Every version ever written is, at the end, in the repo or was replaced or deleted by someone who had it. Each
    project's folders hold its own notes and copies of those that list it, except copies deleted there."""
    rng = random.Random(seed)
    repo, projects = tmp_path / "repo", (APP, SITE, DOCS)
    machines = [Machine(tmp_path / str(n), repo, *rng.sample(projects, rng.randint(1, 3))) for n in range(3)]
    written: set[bytes] = set()
    replaced: set[bytes] = set()
    for number in range(40):
        machine = rng.choice(machines)
        if rng.random() < 0.4:
            machine.sync()
            continue
        project = rng.choice(list(machine.projects))
        name = rng.choice([*machine.notes(project), "a.md", "b.md"])
        if (old := machine.notes(project).get(name)) is not None:
            replaced.add(old)
        new = None if rng.random() < 0.3 else note(f"v{number}", *rng.sample(projects, rng.randint(0, 3)))
        put(machine.memory(project), name, new)
        if new is not None:
            written.add(new)
    for machine in machines * 2:
        machine.sync()
    stored = {project: notes(repo / repo_folder(project)) for project in projects}
    assert written - replaced <= {text for its_notes in stored.values() for text in its_notes.values()}
    for machine in machines:
        results = machine.sync()
        for project in machine.projects:
            expected = dict(stored[project])
            for origin in set(projects) - {project}:
                listed = {n: t for n, t in stored[origin].items() if project.encode() in t}
                expected |= {copy_name(n, tag(origin)): t for n, t in listed.items()}
            found = machine.notes(project)
            deleted = expected.keys() - found.keys()
            assert found == {name: text for name, text in expected.items() if name not in deleted}
            assert deleted.isdisjoint(stored[project]) and deleted <= {
                name
                for name, e in next(
                    entries for pair, entries in machine.manifest.folders.items() if pair.repo == repo_folder(project)
                ).items()
                if e.kept
            }
            assert results[project].writes == () and results[project].busy == ()


ONLY_ON_PC = b'---\nname: build\nmetadata:\n  machine: "pc"\n  repos: [github.com/you/site]\n---\nv1\n'


def test_a_machine_dropped_from_a_copy_is_put_back(machine: Machine) -> None:
    shared(machine, ONLY_ON_PC)
    put(machine.memory(SITE), COPY, note("v2", SITE))
    machine.sync()
    (restored,) = machine.notes(SITE).values()
    assert b'machine: "pc"' in restored and b"v2" in restored
    assert machine.notes(APP) == notes(machine.stored(APP)) == {"build.md": restored}
    assert settled(machine)


@pytest.mark.parametrize("crash", [True, False])
def test_a_copy_that_dropped_its_machine_and_this_project_reaches_the_note_before_it_goes(
    machine: Machine, monkeypatch: pytest.MonkeyPatch, crash: bool
) -> None:
    shared(machine, ONLY_ON_PC)
    put(machine.memory(SITE), COPY, note("v2", APP))
    if crash:
        with monkeypatch.context() as m:
            m.setattr(files, "replace", lambda *_: (_ for _ in ()).throw(OSError("the disk is full")))
            with pytest.raises(OSError, match="full"):
                machine.sync(save=False)
        assert machine.notes(SITE) == {COPY: note("v2", APP)}
    machine.sync()
    (stored,) = notes(machine.stored(APP)).values()
    assert b'machine: "pc"' in stored and b"v2" in stored
    assert machine.notes(APP) == {"build.md": stored}
    machine.sync()
    assert machine.notes(SITE) == {} and notes(machine.stored(APP)) == {"build.md": stored}
    assert settled(machine)


@pytest.mark.parametrize("crash_at", range(1, 9))
def test_a_wiped_folder_gets_its_copies_back_however_often_a_sync_is_cut_short(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, crash_at: int
) -> None:
    machine = Machine(tmp_path / "home", tmp_path / "repo", SITE, APP)
    for name in ("a.md", "b.md"):
        put(machine.memory(APP), name, note(name, SITE))
        put(machine.memory(SITE), name, b"site's own")
    machine.sync()
    before = {project: machine.notes(project) for project in (APP, SITE)}
    assert len(before[SITE]) == 4
    for path in machine.memory(SITE).iterdir():
        path.unlink()
    real, calls = files.replace, itertools.count(1)

    def failing(path: Path, content: bytes) -> None:
        if next(calls) == crash_at:
            raise OSError("the disk is full")
        real(path, content)

    with monkeypatch.context() as m:
        m.setattr(files, "replace", failing)
        try:
            machine.sync(save=False)
        except OSError:
            pass
    # A copy still missing was never deleted by anyone, so it isn't flagged
    assert all(result.conflicts == () for result in machine.sync().values())
    assert {project: machine.notes(project) for project in (APP, SITE)} == before
    assert settled(machine)

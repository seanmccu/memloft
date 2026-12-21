"""A machine set up with the last release, then updated in place, keeps its setup, its hooks run the new memloft, and it
syncs both ways with a machine already on this one.

The last release is the newest on PyPI, before the memloft under test if that is a release: what users update from is
what PyPI has, and git tags can't be read from a wheel, or in WSL from a worktree Windows made. The first machine runs
init on the memloft under test and the second joins with the release, which syncs only what it can. After a session on
the release that changes something, the second machine gets the memloft under test in the release's place, with the
same home folder, settings, hooks and clone of the memory repo, and the release is gone. 0.1.0 is the first release, so
with it there is nothing to update from, and the scenario is skipped. It runs in an agent only if the last release
syncs it."""

import json
import urllib.request
from collections.abc import Sequence

from machines import RELEASE, Agent, Memloft, Results, World, install, needed, put, read

from scenarios import Scenario, Skip

PYPI = "https://pypi.org/pypi/memloft/json"


def last_release(before: tuple[int, ...] | None) -> str | None:
    """The newest release of memloft on PyPI that isn't yanked, before this one if it is a release, or None."""
    try:
        with urllib.request.urlopen(PYPI, timeout=30) as answer:
            releases = json.load(answer)["releases"]
    except (OSError, ValueError, LookupError) as e:
        raise SystemExit(f"couldn't ask PyPI for memloft's releases: {e}") from e
    found = [
        needed(version)[0]
        for version, files in releases.items()
        if RELEASE.fullmatch(version) and any(not file.get("yanked") for file in files)
    ]
    earlier = [release for release in found if before is None or release < before]
    return ".".join(map(str, max(earlier))) if earlier else None


def hook_runs(world: World) -> int:
    return sum(call.startswith("hooks run") for call in world.calls())


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    pc1, pc2 = world.pc1, world.pc2
    new = world.memlofts[pc1]
    version = last_release(new.release)
    if version is None:
        raise Skip(f"PyPI has no release before {new.about} to update from")
    if Memloft("", version, needed(version)[0]).lacks(agent.needs):
        raise Skip(f"the last release, {version}, doesn't sync {agent.title}, which needs memloft {agent.needs}")
    print(f"     the second machine starts on {version}, the last release")
    folder = world.folder / "release"
    folder.mkdir()
    world.use(pc2, install(version, folder))
    world.set_up()
    mine, theirs = pc1 / agent.instructions, pc2 / agent.instructions
    agent.session(pc2, "What is 8 plus 1?", lambda: put(theirs, read(theirs) + "Call me Captain."), "What is 2 plus 2?")
    results.check(f"on {version}, a change made during a session is pushed", "Captain" in world.in_repo(agent.in_repo))

    # Updating in place: the same home folder, with the memloft command now the new one, and the release gone
    settings, hooks = pc2 / ".memloft/config.toml", pc2 / agent.hooks
    before = settings.read_bytes(), hooks.read_bytes()
    world.use(pc2, new)
    folder.rename(world.folder / "release-removed")

    agent.session(pc1, "What is 6 plus 3?", lambda: put(mine, read(mine) + "Say PINEAPPLE."), "What is 3 plus 4?")
    results.check(f"the first machine pulls what {version} pushed", "Captain" in read(mine))
    results.check("and pushes a change of its own", "PINEAPPLE" in world.in_repo(agent.in_repo))

    runs = hook_runs(world)
    session = agent.session(
        pc2, "What is 7 plus 5?", lambda: put(theirs, read(theirs) + "Use metric units."), "What is 1 plus 1?"
    )
    results.check("after the update, the second machine's hooks run the new memloft", hook_runs(world) - runs >= 2)
    results.check("its first session pulls what the first machine changed", "PINEAPPLE" in read(theirs))
    named = world.named(pc2, agent.instructions)
    results.check("and the hook names the file to the model", f"changed: {named}" in session.told)
    results.check("a change made during it is pushed after the turn", "metric" in world.in_repo(agent.in_repo))
    results.check(
        "the update leaves its settings and hooks as they were", (settings.read_bytes(), hooks.read_bytes()) == before
    )
    status = json.loads(world.memloft(pc2, "hooks", "status", "--json"))
    on = any(each["agent"] == agent.name and each["installed"] for each in status["agents"])
    results.check(f"the new memloft finds its hooks in {agent.title}", on)

    agent.session(pc1, "What is 9 plus 9?")
    results.check("the first machine's next session gets the change", "metric" in read(mine))


# 0.1.0 is the first release: with it there is none before to update from
SCENARIO = Scenario(run, needs="after 0.1.0", set_up=False)

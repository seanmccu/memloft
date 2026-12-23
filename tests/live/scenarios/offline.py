"""With the memory repo out of reach, sessions go on, the hook fails in a few seconds and says so, and the first sync
once it is back pushes what waited.

This is a laptop offline: the repo's URL leads to a port on the computer that nothing answers on, so git can't connect,
and leads back to the repo afterwards. That is the same for a folder and for a repo on GitHub. An agent that shows the
user what a hook says shows the failure. One that doesn't, Copilot CLI, asks its model to tell the user. The hooks' logs
say what git did."""

import threading
import time
from collections.abc import Sequence
from types import TracebackType

from machines import LOGS, Agent, Results, World, put, read

from scenarios import Scenario

FAILED = "the sync failed"
# The longest a hook may take while the repo is away. A failed git fetch takes a second, and up to 8 on a computer busy
# with other tests, so this leaves room for a slow one in CI. It is half the hooks' timeout, which a hook that waits for
# the network reaches
LIMIT = 30


class Hooks:
    """Times each hook that runs while it watches, from the note memloft makes as it starts to the one of its answer."""

    def __init__(self, world: World) -> None:
        self.calls, self.answers = world.folder / "calls.log", world.folder / "answers.log"
        self.started: list[float] = []
        self.ended: list[float] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def _counts(self) -> tuple[int, int]:
        """How many hooks started, and how many answered, in whole lines: a hook may be writing one."""
        calls, answers = (_whole_lines(read(path)) for path in (self.calls, self.answers))
        return sum(line.startswith("hooks run") for line in calls), len(answers)

    def __enter__(self) -> "Hooks":
        self._before = self._counts()
        self._thread.start()
        return self

    def _watch(self) -> None:
        while not self._stop.wait(0.05):
            self._look()

    def _look(self) -> None:
        now = time.monotonic()
        (started, before_started), (ended, before_ended) = zip(self._counts(), self._before, strict=True)
        self.started += [now] * (started - before_started - len(self.started))
        self.ended += [now] * (ended - before_ended - len(self.ended))

    def __exit__(self, *_: type[BaseException] | BaseException | TracebackType | None) -> None:
        self._stop.set()
        self._thread.join()
        self._look()

    def took(self) -> list[float]:
        """How long each hook took, in seconds. One that never answered took forever."""
        ended = self.ended + [float("inf")] * (len(self.started) - len(self.ended))
        return [end - start for start, end in zip(self.started, ended, strict=False)]


def _whole_lines(text: str) -> list[str]:
    return text[: text.rfind("\n") + 1].splitlines()


def run(world: World, agents: Sequence[Agent], results: Results) -> None:
    (agent,) = agents
    mine, theirs = world.pc1 / agent.instructions, world.pc2 / agent.instructions
    with world.repo_out_of_reach(), Hooks(world) as hooks:
        session = agent.session(
            world.pc1, "What is 8 plus 1?", lambda: put(mine, read(mine) + "Call me Captain."), "What is 2 plus 2?"
        )
    results.check("a session goes on while the memory repo is out of reach", len(session.said) >= 2)
    took = hooks.took()
    print(f"     the hooks took {', '.join(f'{seconds:.1f}' for seconds in took)} seconds")
    results.check(f"each hook ended in less than {LIMIT} seconds", bool(took) and max(took) < LIMIT)
    if agent.shows_messages:
        results.check("the hook tells the user the sync failed", FAILED in session.shown)
    else:
        results.check("the hook asks the model to tell the user the sync failed", FAILED in session.told)
        results.model(f"{agent.title} tells the user", "fail" in " ".join(session.said).lower())
    if world.memlofts[world.pc1].meets(LOGS):
        # git fetch failed, or on macOS, where the connection isn't refused, got no answer in time
        said = world.logs(world.pc1)
        results.check("the hook's log says why the sync failed", f"{FAILED}: git fetch " in said)
    results.check("the change waits on the machine", "Captain" not in world.in_repo(agent.in_repo))

    back = agent.session(world.pc1, "What is 6 plus 3?")
    results.check(
        "once the repo is back, the next session pushes what waited", "Captain" in world.in_repo(agent.in_repo)
    )
    results.check("and says nothing of the failure", FAILED not in back.told + back.shown)
    agent.session(world.pc2, "What is 7 plus 5?")
    results.check("the other machine's next session gets it", "Captain" in read(theirs))


SCENARIO = Scenario(run)

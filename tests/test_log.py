"""What the log says of each program and web request, and what never gets in it."""

import json
import logging
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from urllib.error import URLError

import pytest
from conftest import APP, Machine
from test_claude_code import fake
from test_github import Gh
from test_remote import Answer, answer_with, status

from memloft import asking, claude_code, copilot_cli, git, github, log, remote
from memloft.agents import CLAUDE_CODE
from memloft.proposals import ANSWER, AskError, check

SECRET = "made-up-5ecret"
NOTE = "The build needs\nthe blue key."
URL = "git@github.com:you/memories.git"

Logged = Callable[[], str]


def test_a_program_gets_one_line_without_its_input_its_environment_or_its_output(
    tmp_path: Path, logged: Logged
) -> None:
    done = git.run(tmp_path, ["hash-object", "--stdin", "--no-filters"], NOTE.encode(), {"MADE_UP": SECRET})
    assert done.returncode == 0
    git.run(tmp_path, ["no-such-command", "two\nlines"])
    first, second = logged().splitlines()
    assert " DEBUG ran git -C " in first and "hash-object --stdin --no-filters: exit 0 after " in first
    assert "no-such-command 'two lines': exit 1 after " in second
    assert done.stdout.decode().strip() not in first
    assert SECRET not in logged() and "blue key" not in logged()


def test_what_signs_in_to_a_host_is_hidden_in_a_url(tmp_path: Path, logged: Logged) -> None:
    for url in (f"https://{SECRET}@example.com/m.git", f"ssh://you:{SECRET}@example.com/m@2.git"):
        git.run(tmp_path, ["check-ref-format", url])
    assert SECRET not in logged()
    assert "https://***@example.com/m.git" in logged() and "ssh://***@example.com/m@2.git" in logged()


def test_a_hidden_text_is_in_no_line_and_no_traceback(logged: Logged) -> None:
    log.hide(NOTE)
    log.hide(" ")
    try:
        raise ValueError(f"it said {NOTE}, at https://{SECRET}@example.com")
    except ValueError:
        logging.getLogger("memloft.anything").exception("said: " + NOTE)
    assert "said: ***\nTraceback" in logged() and "ValueError: it said ***, at https://***@example.com" in logged()
    assert "blue key" not in logged() and SECRET not in logged()


def test_a_long_command_is_cut(logged: Logged) -> None:
    log.ran(["claude", "x" * 5000], "exit 0", 0)
    assert "x..." in logged() and len(logged()) < 1100


def test_a_program_that_isnt_there_gets_a_line_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, logged: Logged
) -> None:
    def missing(*_: object, **__: object) -> None:
        raise FileNotFoundError

    with pytest.raises(AskError):
        asking.run(CLAUDE_CODE, [str(tmp_path / "gone")], NOTE)
    monkeypatch.setattr(subprocess, "Popen", missing)
    monkeypatch.setattr(subprocess, "run", missing)
    with pytest.raises(git.GitError):
        git.run(tmp_path, ["status"])
    with pytest.raises(github.PullRequestError):
        github.open_pull_requests(URL)
    assert "gone" in logged() and ": can't be run after " in logged()
    assert "status: not found after " in logged() and "ran gh auth status" in logged()


def test_gh_gets_a_line_without_the_pull_requests_text(monkeypatch: pytest.MonkeyPatch, logged: Logged) -> None:
    Gh(monkeypatch)
    github.create(URL, "b", "main", "Title", NOTE)
    assert "ran gh auth status --hostname github.com: exit 0 after " in logged()
    assert "ran gh pr create --head=b " in logged() and "blue key" not in logged()


@pytest.mark.parametrize("answer", ["", json.dumps({"is_error": False, "result": NOTE})])
def test_the_agents_own_words_are_told_and_not_logged(tmp_path: Path, answer: str, logged: Logged) -> None:
    """Both what the command wrote as it failed, and an answer that isn't one."""
    with pytest.raises(AskError) as error:
        claude_code.ask(fake(tmp_path, answer), NOTE, ANSWER)
    said = NOTE if answer else "it broke"
    assert said in str(error.value)
    logging.getLogger("memloft.cli").info(str(error.value))
    assert " INFO Claude Code failed: ***\n" in logged()
    assert "--json-schema" in logged() and ": exit 1 after " in logged() and "blue key" not in logged()


def test_copilot_clis_own_words_arent_logged_either(tmp_path: Path, logged: Logged) -> None:
    with pytest.raises(AskError, match="it broke") as error:
        copilot_cli.ask(fake(tmp_path, ""), NOTE, ANSWER)
    logging.getLogger("memloft.cli").info(str(error.value))
    assert "Copilot CLI failed: ***" in logged() and "blue key" not in logged()


MEMORY = "claude-code/repos/github.com/you/app/memory"
FILES = {f"{MEMORY}/build.md": b"Run make."}


@pytest.mark.parametrize("path", [f"{MEMORY}/the blue key/a.txt", "the blue key.md", f"{MEMORY}//the blue key.md"])
def test_a_path_the_agent_made_up_is_told_and_not_logged(path: str, logged: Logged) -> None:
    with pytest.raises(AskError) as error:
        check({"changes": [{"path": path, "content": "x", "reason": "y"}]}, FILES, list(FILES), claude_md=True)
    assert f"won't make, to {path}: " in str(error.value)
    logging.getLogger("memloft.cli").info(str(error.value))
    assert "won't make, to ***: " in logged() and "blue key" not in logged()


def test_a_path_the_agent_made_up_isnt_logged_when_it_cant_be_written(tmp_path: Path, logged: Logged) -> None:
    """As with a name that is too long. The error has the path as the system writes it."""
    path = f"{MEMORY}/the blue key.md"
    assert check({"changes": [{"path": path, "content": "x", "reason": "y"}]}, FILES, list(FILES), claude_md=True)
    with pytest.raises(OSError, match="the blue key") as error:
        (tmp_path / path).write_bytes(b"x")  # its folder isn't there
    logging.getLogger("memloft.cli").info(str(error.value))
    assert "***'" in logged() and "blue key" not in logged()


def test_the_path_of_a_file_that_is_there_is_logged(logged: Logged) -> None:
    (path,) = FILES
    with pytest.raises(AskError) as error:
        check({"changes": [{"path": path, "content": " ", "reason": "y"}]}, FILES, list(FILES), claude_md=True)
    logging.getLogger("memloft.cli").info(str(error.value))
    assert f"won't make, to {path}: it would be empty" in logged()


def test_an_agent_that_doesnt_answer_gets_a_line(monkeypatch: pytest.MonkeyPatch, logged: Logged) -> None:
    monkeypatch.setattr(asking, "TIMEOUT_SECONDS", 0.5)
    with pytest.raises(AskError, match="didn't answer"):
        asking.run(CLAUDE_CODE, [sys.executable, "-c", "import time; time.sleep(5)"], NOTE)
    assert ": no answer after " in logged()


@pytest.mark.parametrize(
    ("answer", "result"),
    [(status(401), "HTTP 401"), (Answer(remote.READABLE), "HTTP 200"), (URLError("no such host"), "no answer")],
)
def test_a_web_request_gets_a_line_without_its_query(
    monkeypatch: pytest.MonkeyPatch, answer: Answer | Exception, result: str, logged: Logged
) -> None:
    answer_with(monkeypatch, answer)
    remote.why_not_private(URL)
    assert f" DEBUG GET https://github.com/you/memories.git/info/refs: {result} after " in logged()
    assert "service" not in logged()


def test_a_sync_names_each_file_that_changed_and_never_what_is_in_it(
    first: Machine, second: Machine, logged: Logged
) -> None:
    first.put("build.md", NOTE)
    first.sync()
    second.put("build.md", "Use the red key.")
    assert second.sync().conflicts
    assert f" INFO added, from the machine: {APP}: memory/build.md\n" in logged()
    assert f" INFO changed, from the repo: {APP}: memory/build.md\n" in logged()
    assert "blue key" not in logged() and "red key" not in logged()


def test_without_a_log_a_warning_isnt_printed() -> None:
    """pytest has a handler of its own, so this asks a Python without one."""
    code = "import logging, memloft.log; logging.getLogger('memloft.hook_events').warning('the sync failed')"
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, check=True)
    assert done.stdout + done.stderr == b""

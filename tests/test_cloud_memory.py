import hashlib
import json
from pathlib import Path

import pytest

from memloft.cloud_memory import RECORDS, in_cloud, warning
from memloft.files import any_length


def put_record(claude: Path, folder: str, number: int, state: str) -> Path:
    """A record of a move, as Claude Code 2.1.353 writes it, with only what memloft reads."""
    name = hashlib.sha256(folder.encode()).hexdigest()
    path = any_length(claude) / RECORDS / name / f"record-{number}" / "record.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 2, "state": state, "folder": f"projects/{folder}/memory"}))
    return path


@pytest.mark.parametrize(
    ("states", "away"),
    [
        (["moved"], True),
        (["moved", "restoring"], True),
        (["moved", "restoring", "restored"], False),
        (["moved", "restoring", "restored"] * 3 + ["moved"], True),  # record-10 is newer than record-9
        (["something new"], False),
    ],
)
def test_the_newest_record_says_where_the_notes_are(tmp_path: Path, states: list[str], away: bool) -> None:
    for number, state in enumerate(states, start=1):
        put_record(tmp_path, "app", number, state)
    assert in_cloud(tmp_path, ["app", "other"]) == ({"app"} if away else set())


def test_without_records_every_note_is_local(tmp_path: Path) -> None:
    assert in_cloud(tmp_path, ["app"]) == set()


@pytest.mark.parametrize("text", ["", "{", "[]", "{}", '{"state": "moved"}', '"moved"', "\xff"])
def test_a_record_it_cant_make_sense_of_hides_no_other(tmp_path: Path, text: str) -> None:
    put_record(tmp_path, "app", 1, "moved").write_bytes(text.encode("latin-1"))
    put_record(tmp_path, "other", 1, "moved")
    (tmp_path / RECORDS / "a-file").write_text("")
    (tmp_path / RECORDS / "empty" / "record-x").mkdir(parents=True)
    assert in_cloud(tmp_path, ["app", "other"]) == {"other"}


def test_case_counts_only_where_paths_differ_by_it(tmp_path: Path) -> None:
    put_record(tmp_path, "c--users-you-app", 1, "moved")
    assert in_cloud(tmp_path, ["C--Users-you-app"], ignore_case=True) == {"C--Users-you-app"}
    assert in_cloud(tmp_path, ["C--Users-you-app"], ignore_case=False) == set()


def test_the_warning_names_each_project_and_the_way_out() -> None:
    said = warning(["host.com/you/b", "host.com/you/a"])
    assert said and "host.com/you/a, host.com/you/b" in said and "/memory" in said
    assert warning([]) is None

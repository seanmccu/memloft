import json
import os
from pathlib import Path

from memloft.transcripts import folders, recorded_paths


def write(folder: Path, name: str, *entries: object, age: int = 0) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / name
    file.write_text("".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries), encoding="utf-8")
    os.utime(file, (1_000_000 - age, 1_000_000 - age))


def test_each_different_path_is_given_once_from_the_newest_transcript_back(tmp_path: Path) -> None:
    write(tmp_path, "a.jsonl", {"cwd": "/old"}, {"cwd": "/new"}, age=10)
    write(tmp_path, "b.jsonl", {"type": "summary"}, {"cwd": "/new"}, {"cwd": "/new"}, {"cwd": r"C:\café"})
    assert list(recorded_paths(tmp_path)) == ["/new", r"C:\café", "/old"]


def test_a_path_quoted_in_a_message_isnt_taken(tmp_path: Path) -> None:
    write(tmp_path, "a.jsonl", {"message": '{"cwd":"/quoted"}', "cwd": "/real"})
    assert list(recorded_paths(tmp_path)) == ["/real"]


def test_a_line_still_being_written_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "a.jsonl").write_text('{"cwd":"/real"}\n{"cwd":"/ha', encoding="utf-8")
    assert list(recorded_paths(tmp_path)) == ["/real"]


def test_every_folder_is_listed_with_or_without_transcripts(tmp_path: Path) -> None:
    write(tmp_path / "-git-app", "a.jsonl", {"cwd": "/git/app"})
    (tmp_path / "-git-other" / "memory").mkdir(parents=True)
    (tmp_path / "notes.txt").touch()
    assert {name: list(paths) for name, paths in folders(tmp_path).items()} == {
        "-git-app": ["/git/app"],
        "-git-other": [],
    }


def test_no_projects_folder_means_no_folders(tmp_path: Path) -> None:
    assert folders(tmp_path / "projects") == {}

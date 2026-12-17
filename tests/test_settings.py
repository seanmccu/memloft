import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from memloft.home import Home
from memloft.settings import Settings, SettingsError, Source, env_name, load, resolve, with_repo_url

USER = Path.cwd().anchor + "home"  # a full path on every system
DEFAULTS = {
    "repo": {"url": ""},
    "machine": {"name": ""},
    "sync": {"claude_md": True, "skills": True},
    "checkouts": {"folders": []},
    "settings": {"never_sync": []},
    "hooks": {"pull_minutes": 15},
}
FILE = Path("config.toml")


def settled(table: Mapping[str, Any] | None = None, environ: Mapping[str, str] | None = None) -> Settings:
    return resolve(DEFAULTS, table or {}, environ or {}, user=Path(USER), host="pc", file=FILE, separator=";")


def sources(settings: Settings) -> dict[str, Source]:
    return {s.key: s.source for s in settings.all}


def test_without_a_file_or_variables_the_defaults_apply() -> None:
    settings = settled()
    assert settings.repo_url is None
    assert settings.checkout_folders == ()
    assert set(sources(settings).values()) == {Source.DEFAULT}


def test_the_machine_is_called_by_its_host_name_unless_set() -> None:
    assert (settled().machine_name, settled().all[1].value) == ("pc", "pc")
    assert settled({"machine": {"name": "laptop-7"}}).machine_name == "laptop-7"


def test_a_secret_in_the_repos_url_is_an_error_that_doesnt_show_it() -> None:
    for table, environ in (
        ({"repo": {"url": "https://secret@example.com/m"}}, {}),
        ({}, {"MEMLOFT_REPO_URL": "https://you:secret@example.com/m"}),
    ):
        with pytest.raises(SettingsError, match="password or token") as error:
            settled(table, environ)
        assert "secret" not in str(error.value)


def test_the_file_wins_over_the_defaults_one_key_at_a_time() -> None:
    settings = settled({"repo": {"url": "file"}})
    assert settings.repo_url == "file"
    assert sources(settings) == {
        "repo.url": Source.FILE,
        "machine.name": Source.DEFAULT,
        "sync.claude_md": Source.DEFAULT,
        "sync.skills": Source.DEFAULT,
        "checkouts.folders": Source.DEFAULT,
        "settings.never_sync": Source.DEFAULT,
        "hooks.pull_minutes": Source.DEFAULT,
    }


def test_a_variable_wins_over_the_file() -> None:
    settings = settled({"repo": {"url": "file"}}, {"MEMLOFT_REPO_URL": "variable"})
    assert settings.repo_url == "variable"
    assert sources(settings)["repo.url"] is Source.ENVIRONMENT


def test_an_empty_variable_counts_as_not_set() -> None:
    settings = settled({"repo": {"url": "file"}}, {"MEMLOFT_REPO_URL": ""})
    assert settings.repo_url == "file"
    assert sources(settings)["repo.url"] is Source.FILE


def test_keys_that_never_sync() -> None:
    assert settled().never_sync == ()
    assert settled({"settings": {"never_sync": ["model", "permissions.defaultMode"]}}).never_sync == (
        "model",
        "permissions.defaultMode",
    )


def test_claude_md_is_synced_unless_a_setting_says_no() -> None:
    off = {"sync": {"claude_md": False}}
    assert settled().sync_claude_md
    assert not settled(off).sync_claude_md
    assert not settled(environ={"MEMLOFT_SYNC_CLAUDE_MD": "false"}).sync_claude_md
    assert settled(off, {"MEMLOFT_SYNC_CLAUDE_MD": "true"}).sync_claude_md


def test_skills_are_synced_unless_a_setting_says_no() -> None:
    off = settled({"sync": {"skills": False}})
    assert settled().sync_skills
    assert (off.sync_skills, off.sync_claude_md) == (False, True)


@pytest.mark.parametrize("value", ["false", 0, []])
def test_only_true_and_false_are_either_in_the_file(value: object) -> None:
    with pytest.raises(SettingsError, match="^config.toml: sync.claude_md must be true or false$"):
        settled({"sync": {"claude_md": value}})


@pytest.mark.parametrize("text", ["no", "0", "False"])
def test_only_true_and_false_are_either_in_a_variable(text: str) -> None:
    with pytest.raises(SettingsError, match="^MEMLOFT_SYNC_CLAUDE_MD must be true or false$"):
        settled(environ={"MEMLOFT_SYNC_CLAUDE_MD": text})


def test_a_list_in_a_variable_is_split_like_path() -> None:
    settings = settled(environ={"MEMLOFT_CHECKOUTS_FOLDERS": "~/git;;~/my work"})
    assert settings.checkout_folders == (Path(USER, "git"), Path(USER, "my work"))


def test_folders_can_start_with_a_tilde_and_are_shown_as_written() -> None:
    elsewhere = str(Path(USER, "elsewhere"))
    settings = settled({"checkouts": {"folders": ["~", "~/git", elsewhere]}})
    assert settings.checkout_folders == (Path(USER), Path(USER, "git"), Path(elsewhere))
    assert {s.key: s.value for s in settings.all}["checkouts.folders"] == ["~", "~/git", elsewhere]


@pytest.mark.parametrize("folder", ["git", "./git", "~someone/git", ""])
def test_a_folder_that_isnt_a_full_path_is_an_error(folder: str) -> None:
    with pytest.raises(SettingsError, match="config.toml: checkouts.folders has .* isn't a full path"):
        settled({"checkouts": {"folders": [folder]}})


def test_a_folder_error_names_the_variable_it_came_from() -> None:
    with pytest.raises(SettingsError, match="^MEMLOFT_CHECKOUTS_FOLDERS has 'git'"):
        settled(environ={"MEMLOFT_CHECKOUTS_FOLDERS": "git"})


def test_every_value_of_the_wrong_type_is_reported_without_printing_it() -> None:
    with pytest.raises(SettingsError) as error:
        settled({"repo": {"url": 12345}, "checkouts": {"folders": "~/git"}})
    assert error.value.problems == [
        "config.toml: repo.url must be text, in quotes",
        'config.toml: checkouts.folders must be a list of text, like ["a", "b"]',
    ]


@pytest.mark.parametrize("table", [{"repo": {"url": {"a": "b"}}}, {"checkouts": {"folders": ["~/git", 1]}}])
def test_a_table_or_a_mixed_list_is_the_wrong_type(table: dict[str, Any]) -> None:
    with pytest.raises(SettingsError, match="must be"):
        settled(table)


def test_a_wrong_type_in_the_file_is_an_error_even_when_a_variable_wins() -> None:
    with pytest.raises(SettingsError, match="repo.url must be text"):
        settled({"repo": {"url": 1}}, {"MEMLOFT_REPO_URL": "variable"})


def test_unknown_keys_and_variables_are_warnings() -> None:
    settings = settled(
        {"repo": {"url": "file", "ulr": "x"}, "other": {"table": {"key": 1}}},
        {"MEMLOFT_REPO_ULR": "x", "PATH": "x"},
    )
    assert settings.repo_url == "file"
    assert settings.warnings == (
        "config.toml: repo.ulr isn't a setting memloft knows",
        "config.toml: other.table.key isn't a setting memloft knows",
        "the environment variable MEMLOFT_REPO_ULR isn't a setting memloft knows",
    )


def write_config(home: Home, data: bytes) -> None:
    home.root.mkdir()
    home.config.write_bytes(data)


def test_load_reads_the_home_folders_config(tmp_path: Path) -> None:
    home = Home(tmp_path)
    write_config(home, b'[repo]\nurl = "file"\n[checkouts]\nfolders = ["~/git"]\n')
    settings = load(home, {})
    assert settings.file == home.config
    assert settings.repo_url == "file"
    assert settings.checkout_folders == (tmp_path / "git",)


def test_load_without_a_config_gives_the_packages_defaults_and_creates_nothing(tmp_path: Path) -> None:
    settings = load(Home(tmp_path), {})
    assert settings.file is None
    assert {s.key: s.value for s in settings.all} == {
        "repo.url": None,
        "machine.name": socket.gethostname(),
        "sync.claude_md": True,
        "sync.skills": True,
        "checkouts.folders": [],
        "settings.never_sync": [],
        "hooks.pull_minutes": 15,
    }
    assert list(tmp_path.iterdir()) == []


def test_load_reads_a_named_file_instead(tmp_path: Path) -> None:
    home = Home(tmp_path)
    write_config(home, b'[repo]\nurl = "home"\n')
    other = tmp_path / "other.toml"
    other.write_text('[repo]\nurl = "other"\n', encoding="utf-8")
    settings = load(home, {}, other)
    assert (settings.file, settings.repo_url) == (other, "other")


def test_a_named_file_has_to_exist(tmp_path: Path) -> None:
    with pytest.raises(SettingsError, match="typo.toml doesn't exist"):
        load(Home(tmp_path), {}, tmp_path / "typo.toml")


def test_a_command_that_writes_the_file_can_name_a_new_one(tmp_path: Path) -> None:
    assert load(Home(tmp_path), {}, tmp_path / "new.toml", config_can_be_new=True).file is None


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, '[repo]\nurl = "URL"\n'),
        ("# mine\n[checkouts]\nfolders = []", '# mine\n[checkouts]\nfolders = []\n\n[repo]\nurl = "URL"\n'),
        ("[repo]  # mine\n\n[machine]\n", '[repo]  # mine\nurl = "URL"\n\n[machine]\n'),
        ("\ufeff[machine]\r\n", '\ufeff[machine]\r\n\r\n[repo]\r\nurl = "URL"\r\n'),
        ('repo.url = "URL"', 'repo.url = "URL"'),
    ],
)
def test_the_repos_url_is_added_and_the_rest_of_the_file_kept(tmp_path: Path, before: str | None, after: str) -> None:
    path = tmp_path / "config.toml"
    if before is not None:
        path.write_bytes(before.encode())
    assert with_repo_url(path, "URL") == after.encode()
    assert path.exists() == (before is not None)  # it is the caller's to write


@pytest.mark.parametrize(
    "text", ["repo = {}", "repo = 1", "[repo]\nurl = ''", 'x = """\n[repo]\n"""', "[[repo]]", "repo.other = 1"]
)
def test_a_file_the_url_cant_be_added_to_is_an_error(tmp_path: Path, text: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SettingsError, match=r"Set url under \[repo\] yourself"):
        with_repo_url(path, "URL")


def test_a_file_that_names_another_repo_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_text('[repo]\nurl = "other"\n', encoding="utf-8")
    with pytest.raises(SettingsError, match="names another memory repo, other"):
        with_repo_url(path, "URL")


def test_a_byte_order_mark_is_skipped(tmp_path: Path) -> None:
    home = Home(tmp_path)
    write_config(home, b'\xef\xbb\xbf[repo]\nurl = "file"\n')
    assert load(home, {}).repo_url == "file"


@pytest.mark.parametrize(
    ("data", "problem"),
    [(b"[repo\n", "isn't valid TOML"), ("[repo]\n".encode("utf-16"), "isn't UTF-8 text")],
)
def test_a_file_that_cant_be_parsed_is_an_error(tmp_path: Path, data: bytes, problem: str) -> None:
    home = Home(tmp_path)
    write_config(home, data)
    with pytest.raises(SettingsError, match=problem):
        load(home, {})


def test_a_file_that_cant_be_read_is_an_error(tmp_path: Path) -> None:
    home = Home(tmp_path)
    home.config.mkdir(parents=True)  # a folder where the file should be
    with pytest.raises(SettingsError, match="can't read"):
        load(home, {})


def test_the_readme_lists_every_setting(tmp_path: Path) -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    for setting in load(Home(tmp_path), {}).all:
        assert f"| `{setting.key}` | `{env_name(setting.key)}` |" in readme


def test_a_whole_number_is_read_from_the_file_or_a_variable() -> None:
    assert settled().pull_minutes == 15
    assert settled({"hooks": {"pull_minutes": 0}}).pull_minutes == 0
    settings = settled({"hooks": {"pull_minutes": 20}}, {"MEMLOFT_HOOKS_PULL_MINUTES": "30"})
    assert settings.pull_minutes == 30
    assert sources(settings)["hooks.pull_minutes"] is Source.ENVIRONMENT


@pytest.mark.parametrize("value", ["15", 1.5, True, -1])
def test_a_wrong_number_in_the_file_is_an_error(value: object) -> None:
    with pytest.raises(SettingsError, match="hooks.pull_minutes must be a whole number, 0 or more"):
        settled({"hooks": {"pull_minutes": value}})


@pytest.mark.parametrize("text", ["soon", "1.5", "-1"])
def test_a_wrong_number_in_a_variable_is_an_error(text: str) -> None:
    with pytest.raises(SettingsError, match="MEMLOFT_HOOKS_PULL_MINUTES must be a whole number, 0 or more"):
        settled(None, {"MEMLOFT_HOOKS_PULL_MINUTES": text})

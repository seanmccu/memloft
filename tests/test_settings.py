from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from memloft.home import Home
from memloft.settings import Settings, SettingsError, Source, env_name, load, resolve

USER = Path.cwd().anchor + "home"  # a full path on every system
DEFAULTS = {"repo": {"url": ""}, "checkouts": {"folders": []}}
FILE = Path("config.toml")


def settled(table: Mapping[str, Any] | None = None, environ: Mapping[str, str] | None = None) -> Settings:
    return resolve(DEFAULTS, table or {}, environ or {}, user=Path(USER), file=FILE, separator=";")


def sources(settings: Settings) -> dict[str, Source]:
    return {s.key: s.source for s in settings.all}


def test_without_a_file_or_variables_the_defaults_apply() -> None:
    settings = settled()
    assert settings.repo_url is None
    assert settings.checkout_folders == ()
    assert sources(settings) == {"repo.url": Source.DEFAULT, "checkouts.folders": Source.DEFAULT}


def test_the_file_wins_over_the_defaults_one_key_at_a_time() -> None:
    settings = settled({"repo": {"url": "file"}})
    assert settings.repo_url == "file"
    assert sources(settings) == {"repo.url": Source.FILE, "checkouts.folders": Source.DEFAULT}


def test_a_variable_wins_over_the_file() -> None:
    settings = settled({"repo": {"url": "file"}}, {"MEMLOFT_REPO_URL": "variable"})
    assert settings.repo_url == "variable"
    assert sources(settings)["repo.url"] is Source.ENVIRONMENT


def test_an_empty_variable_counts_as_not_set() -> None:
    settings = settled({"repo": {"url": "file"}}, {"MEMLOFT_REPO_URL": ""})
    assert settings.repo_url == "file"
    assert sources(settings)["repo.url"] is Source.FILE


def test_a_list_in_a_variable_is_split_like_path() -> None:
    settings = settled(environ={"MEMLOFT_CHECKOUTS_FOLDERS": "~/git;;~/my work"})
    assert settings.checkout_folders == (Path(USER, "git"), Path(USER, "my work"))


def test_folders_can_start_with_a_tilde_and_are_shown_as_written() -> None:
    elsewhere = str(Path(USER, "elsewhere"))
    settings = settled({"checkouts": {"folders": ["~", "~/git", elsewhere]}})
    assert settings.checkout_folders == (Path(USER), Path(USER, "git"), Path(elsewhere))
    assert settings.all[1].value == ["~", "~/git", elsewhere]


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
    assert {s.key: s.value for s in settings.all} == {"repo.url": None, "checkouts.folders": []}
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

import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from memloft.home import Home
from memloft.settings import (
    Chosen,
    Settings,
    SettingsError,
    Source,
    debug_wanted,
    env_name,
    load,
    resolve,
    set_up_with,
    with_repo_url,
)

USER = Path.cwd().anchor + "home"  # a full path on every system
DEFAULTS = {
    "repo": {"url": ""},
    "machine": {"name": ""},
    "sync": {"agents": ["claude-code"], "instructions": True, "across_agents": []},
    "consolidate": {"agent": ""},
    "checkouts": {"folders": []},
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
        "sync.agents": Source.DEFAULT,
        "sync.instructions": Source.DEFAULT,
        "sync.across_agents": Source.DEFAULT,
        "consolidate.agent": Source.DEFAULT,
        "checkouts.folders": Source.DEFAULT,
    }


def test_a_variable_wins_over_the_file() -> None:
    settings = settled({"repo": {"url": "file"}}, {"MEMLOFT_REPO_URL": "variable"})
    assert settings.repo_url == "variable"
    assert sources(settings)["repo.url"] is Source.ENVIRONMENT


def test_an_empty_variable_counts_as_not_set() -> None:
    settings = settled({"repo": {"url": "file"}}, {"MEMLOFT_REPO_URL": ""})
    assert settings.repo_url == "file"
    assert sources(settings)["repo.url"] is Source.FILE


def test_the_users_instructions_are_synced_unless_a_setting_says_no() -> None:
    off = {"sync": {"instructions": False}}
    assert settled().sync_instructions
    assert not settled(off).sync_instructions
    assert not settled(environ={"MEMLOFT_SYNC_INSTRUCTIONS": "false"}).sync_instructions
    assert settled(off, {"MEMLOFT_SYNC_INSTRUCTIONS": "true"}).sync_instructions


@pytest.mark.parametrize("value", ["false", 0, []])
def test_only_true_and_false_are_either_in_the_file(value: object) -> None:
    with pytest.raises(SettingsError, match="^config.toml: sync.instructions must be true or false$"):
        settled({"sync": {"instructions": value}})


@pytest.mark.parametrize("text", ["no", "0", "False"])
def test_only_true_and_false_are_either_in_a_variable(text: str) -> None:
    with pytest.raises(SettingsError, match="^MEMLOFT_SYNC_INSTRUCTIONS must be true or false$"):
        settled(environ={"MEMLOFT_SYNC_INSTRUCTIONS": text})


@pytest.mark.parametrize("text", ["", "0", "false", "no", "off", "False", "NO", "Off"])
def test_a_word_for_no_leaves_the_trace_off(text: str) -> None:
    assert not debug_wanted({"MEMLOFT_DEBUG": text})


@pytest.mark.parametrize("text", ["1", "true", "yes", "on", "2", "00", "none", "offline"])
def test_anything_else_turns_the_trace_on(text: str) -> None:
    assert debug_wanted({"MEMLOFT_DEBUG": text})
    assert not debug_wanted({})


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


def test_an_agent_is_on_if_its_name_is_listed() -> None:
    assert settled().agents == settled({"sync": {"agents": ["claude-code"]}}).agents == ("claude-code",)
    both = settled({"sync": {"agents": ["copilot-cli", "claude-code"]}})
    assert (both.agents, both.warnings) == (("claude-code", "copilot-cli"), ())
    off = settled({"sync": {"agents": []}})
    assert (off.agents, off.warnings) == ((), ())


def test_an_agent_memloft_doesnt_know_is_a_warning_and_the_others_stay_on() -> None:
    says = "has 'codex', which isn't an agent memloft knows: it knows claude-code, copilot-cli"
    listed = settled({"sync": {"agents": ["codex", "claude-code"]}})
    assert (listed.agents, listed.warnings) == (("claude-code",), (f"config.toml: sync.agents {says}",))
    named = settled({}, {"MEMLOFT_SYNC_AGENTS": "codex"})
    assert (named.agents, named.warnings) == ((), (f"MEMLOFT_SYNC_AGENTS {says}",))


def test_skills_are_shared_if_they_are_listed_and_what_cant_be_is_a_warning() -> None:
    assert not settled().share_skills
    on = settled({"sync": {"across_agents": ["skills"]}})
    assert (on.share_skills, on.warnings) == (True, ())
    says = "has 'rules', which isn't something memloft can share: it can share skills"
    more = settled({"sync": {"across_agents": ["rules", "skills"]}})
    assert (more.share_skills, more.warnings) == (True, (f"config.toml: sync.across_agents {says}",))
    named = settled({}, {"MEMLOFT_SYNC_ACROSS_AGENTS": "rules"})
    assert (named.share_skills, named.warnings) == (False, (f"MEMLOFT_SYNC_ACROSS_AGENTS {says}",))


def test_the_agent_that_consolidates_is_the_one_the_user_names() -> None:
    assert settled().consolidate_agent is None
    assert settled({"consolidate": {"agent": "copilot-cli"}}).consolidate_agent == "copilot-cli"
    named = settled({}, {"MEMLOFT_CONSOLIDATE_AGENT": "codex"})
    says = "has 'codex', which isn't an agent memloft knows: it knows claude-code, copilot-cli"
    assert (named.consolidate_agent, named.warnings) == ("codex", (f"MEMLOFT_CONSOLIDATE_AGENT {says}",))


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
        "sync.agents": ["claude-code"],
        "sync.instructions": True,
        "sync.across_agents": [],
        "consolidate.agent": None,
        "checkouts.folders": [],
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
        ("\ufeff[repo]\r\n", '\ufeff[repo]\r\nurl = "URL"\r\n'),
        ("\ufeff", '\ufeff[repo]\nurl = "URL"\n'),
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


BOTH = ["claude-code", "copilot-cli"]
AGENTS_LINE = 'agents = ["claude-code", "copilot-cli"]\n'


@pytest.mark.parametrize(
    ("before", "after"),
    [
        (None, f'[repo]\nurl = "URL"\n\n[sync]\n{AGENTS_LINE}'),
        (
            "[sync]  # mine\ninstructions = true\n",
            f'[sync]  # mine\n{AGENTS_LINE}instructions = true\n\n[repo]\nurl = "URL"\n',
        ),
        # The README's two lines, as Windows PowerShell 5.1 saves them
        (
            "\ufeff[sync]\r\ninstructions = false\r\n",
            f'\ufeff[sync]\r\n{AGENTS_LINE.strip()}\r\ninstructions = false\r\n\r\n[repo]\r\nurl = "URL"\r\n',
        ),
        # Already there, in another order
        ('repo.url = "URL"\nsync.agents = ["copilot-cli", "claude-code"]', None),
    ],
)
def test_the_agents_are_added_with_the_url(tmp_path: Path, before: str | None, after: str | None) -> None:
    path = tmp_path / "config.toml"
    if before is not None:
        path.write_bytes(before.encode())
    assert with_repo_url(path, "URL", Chosen(BOTH)) == (after or before or "").encode()


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ('[sync]\nagents = ["claude-code"]\n', "names other agents: change sync.agents there"),
        ("sync = {}\n", r"Set agents under \[sync\] yourself"),
        ("sync.instructions = true\n", r"Set agents under \[sync\] yourself"),
    ],
)
def test_a_file_the_agents_cant_be_added_to_is_an_error(tmp_path: Path, text: str, problem: str) -> None:
    path = tmp_path / "config.toml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SettingsError, match=problem):
        with_repo_url(path, "URL", Chosen(BOTH, said=frozenset({"sync.agents"})))


def test_a_default_the_file_says_otherwise_about_is_left_to_the_file(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_bytes(b'[sync]\nagents = ["claude-code"]\nacross_agents = []\n')
    assert with_repo_url(path, "URL", Chosen(BOTH, share_skills=True)) == path.read_bytes() + b'\n[repo]\nurl = "URL"\n'


@pytest.mark.parametrize(("share", "line"), [(True, 'across_agents = ["skills"]\n'), (False, "across_agents = []\n")])
def test_whether_skills_are_shared_is_added_with_the_url(tmp_path: Path, share: bool, line: str) -> None:
    path = tmp_path / "config.toml"
    path.write_bytes(b'[repo]\nurl = "URL"\n[sync]\ninstructions = true\n')
    said = frozenset({"sync.across_agents"})
    after = with_repo_url(path, "URL", Chosen(share_skills=share, said=said))
    assert after.decode() == f'[repo]\nurl = "URL"\n[sync]\n{line}instructions = true\n'
    path.write_bytes(after)
    assert with_repo_url(path, "URL", Chosen(share_skills=share, said=said)) == after
    with pytest.raises(SettingsError, match="change sync.across_agents there"):
        with_repo_url(path, "URL", Chosen(share_skills=not share, said=said))


def test_a_machine_is_set_up_with_the_defaults_and_what_the_user_said() -> None:
    assert set_up_with(settled(), frozenset()) == Chosen(("claude-code",), share_skills=False)
    said = frozenset({"sync.agents"})
    by_variable = settled(environ={"MEMLOFT_SYNC_AGENTS": "claude-code", "MEMLOFT_SYNC_ACROSS_AGENTS": "skills"})
    assert set_up_with(by_variable, frozenset()) == Chosen()  # a variable's value isn't saved
    assert set_up_with(by_variable, said) == Chosen(("claude-code",), said=said)
    in_file = settled({"sync": {"agents": ["claude-code"], "across_agents": []}})
    assert set_up_with(in_file, frozenset()) == Chosen()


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


def test_the_docs_list_every_setting(tmp_path: Path) -> None:
    docs = (Path(__file__).parents[1] / "docs" / "cli.md").read_text(encoding="utf-8")
    for setting in load(Home(tmp_path), {}).all:
        assert f"| `{setting.key}` | `{env_name(setting.key)}` |" in docs

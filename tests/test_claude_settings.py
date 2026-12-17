import json
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from memloft import manifest
from memloft.claude_settings import SETTINGS, Copy, Edit, Plan, Result, plan, preview, sync_settings
from memloft.manifest import Manifest

TOKEN = "ghp_" + "a1B2c3D4" * 5  # put together here, so that no secret scan takes these tests for a leak
OWN_HOOK = {"hooks": [{"type": "command", "command": '"C:\\bin\\memloft.exe" --config x.toml hooks run'}]}
LINT = {"matcher": "Edit", "hooks": [{"type": "command", "command": "lint"}]}


@dataclass
class Machine:
    """One machine that shares a memory repo with others."""

    folder: Path
    never_sync: Collection[str] = ()

    @property
    def file(self) -> Path:
        return self.folder / "settings.json"

    @property
    def repo(self) -> Path:
        return self.folder.parent / "repo.json"

    def sync(self, values: dict[str, Any] | None = None) -> Result:
        """Sync, after changing the settings to values."""
        if values is not None:
            self.write(values)
        record = self.folder / "manifest.json"
        new, result = sync_settings(self.file, self.repo, SETTINGS, manifest.load(record, "url"), self.never_sync)
        manifest.save(record, new)
        return result

    def write(self, values: dict[str, Any]) -> None:
        self.folder.mkdir(exist_ok=True)
        self.file.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8", newline="\n")

    def values(self) -> Any:
        return json.loads(self.file.read_text(encoding="utf-8"))

    def shared(self) -> Any:
        return json.loads(self.repo.read_text(encoding="utf-8"))


@pytest.fixture
def pc(tmp_path: Path) -> Machine:
    return Machine(tmp_path / "pc")


@pytest.fixture
def laptop(tmp_path: Path) -> Machine:
    return Machine(tmp_path / "laptop")


def together(pc: Machine, laptop: Machine, values: dict[str, Any]) -> None:
    """Both machines, synced with the same settings."""
    pc.sync(values)
    laptop.sync()
    assert laptop.values() == values


def test_different_changes_on_two_machines_both_arrive(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"model": "opus", "theme": "dark", "sandbox": {"enabled": True, "old": 1}})
    pc.sync({"model": "sonnet", "theme": "dark", "sandbox": {"enabled": True, "old": 1}})
    laptop.sync({"model": "opus", "theme": "light", "sandbox": {"enabled": False}, "new": None})
    pc.sync()
    expected = {"model": "sonnet", "theme": "light", "sandbox": {"enabled": False}, "new": None}
    assert pc.values() == laptop.values() == pc.shared() == expected


def test_lists_merge_item_by_item(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"permissions": {"allow": ["a", "b", "c"], "deny": ["x"]}})
    pc.sync({"permissions": {"allow": ["a", "c", "pc"], "deny": ["x"]}})
    result = laptop.sync({"permissions": {"allow": ["laptop", "b", "a"]}})
    pc.sync()
    assert laptop.values() == {"permissions": {"allow": ["laptop", "a", "pc"]}}
    assert sorted(pc.values()["permissions"]["allow"]) == ["a", "laptop", "pc"]
    assert "deny" not in pc.values()["permissions"]
    assert result.plan.own_values == ()


def test_the_first_sync_of_a_machine_adds_up_both_sides(pc: Machine, laptop: Machine) -> None:
    pc.sync({"model": "opus", "theme": "dark", "permissions": {"allow": ["a", "b"]}})
    result = laptop.sync({"model": "sonnet", "verbose": True, "permissions": {"allow": ["b", "c"]}})
    assert laptop.values() == {
        "model": "sonnet",
        "verbose": True,
        "permissions": {"allow": ["b", "c", "a"]},
        "theme": "dark",
    }
    assert laptop.shared()["model"] == "opus"
    assert result.plan.own_values == ("model",)


def test_a_key_both_changed_keeps_each_machines_value(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"model": "opus", "statusLine": {"type": "command", "command": "old"}})
    pc.sync({"model": "pc", "statusLine": {"type": "command", "command": "pc"}})
    for _ in range(3):  # it stays that way, sync after sync
        assert laptop.sync(
            {"model": "laptop", "statusLine": {"type": "command", "command": "laptop"}}
        ).plan.own_values == ("model", "statusLine.command")
        pc.sync()
        assert laptop.values()["model"] == "laptop"
        assert pc.values()["model"] == pc.shared()["model"] == "pc"
    laptop.sync({"model": "pc"})
    laptop.sync()
    pc.sync({"model": "new"})
    laptop.sync()
    assert laptop.values()["model"] == "new"  # once they agree, it syncs again


def test_deleting_a_machines_own_value_takes_the_others(pc: Machine, laptop: Machine) -> None:
    pc.sync({"model": "pc"})
    laptop.sync({"model": "laptop"})
    laptop.sync({})
    assert laptop.values() == {"model": "pc"}


def test_a_key_one_side_deleted_and_the_other_changed_stays(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"model": "opus", "theme": "dark"})
    pc.sync({"model": "sonnet"})
    laptop.sync({"theme": "light"})
    pc.sync()
    assert pc.values() == laptop.values() == {"model": "sonnet", "theme": "light"}


def test_true_and_one_are_different_values(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"a": 1, "b": [1]})
    pc.sync({"a": True, "b": [True]})
    laptop.sync()
    assert laptop.file.read_text() == pc.file.read_text()


def test_a_settings_file_that_is_gone_comes_back(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"model": "opus"})
    laptop.file.unlink()
    laptop.sync()
    laptop.repo.unlink()
    pc.sync()
    assert laptop.values() == pc.shared() == {"model": "opus"}


def test_secrets_never_reach_the_repo_and_stay_where_they_are(pc: Machine, laptop: Machine) -> None:
    secrets = {
        "env": {"HARMLESS": "1", "KEY": "env-secret"},
        "apiKey": "named-secret",
        "permissions": {"allow": ["Bash(git log:*)", f"Bash(curl -H 'Authorization: Bearer {TOKEN}')"]},
        "hooks": {"Stop": [{"hooks": [{"type": "http", "headers": {"Authorization": "hook-secret"}}]}, LINT]},
        "statusLine": {"type": "command", "command": f"status --token {TOKEN}"},
        "extraKnownMarketplaces": {
            "private": {"source": {"source": "git", "url": f"https://{TOKEN}@example.com/p"}},
            "public": {"source": {"source": "git", "url": "https://example.com/p"}},
        },
    }
    result = pc.sync(secrets)
    text = pc.repo.read_text() + (pc.folder / "manifest.json").read_text()
    for secret in (TOKEN, "env-secret", "HARMLESS", "named-secret", "hook-secret"):
        assert secret not in text
    assert pc.shared() == {
        "permissions": {"allow": ["Bash(git log:*)"]},
        "hooks": {"Stop": [LINT]},
        "extraKnownMarketplaces": {"public": secrets["extraKnownMarketplaces"]["public"]},  # type: ignore[index]
    }
    assert result.plan.held_back == (
        "apiKey",
        "env",
        "extraKnownMarketplaces.private",
        "hooks.Stop",
        "permissions.allow",
        "statusLine",
    )
    assert pc.values() == secrets

    laptop.sync({"env": {"KEY": "laptops"}, "permissions": {"allow": ["Bash(git log:*)"]}})
    laptop.sync({"env": {"KEY": "laptops"}, "permissions": {"allow": ["new"]}, "hooks": {"Stop": [LINT]}})
    pc.sync()
    assert pc.values()["env"] == secrets["env"]
    assert pc.values()["permissions"]["allow"] == [secrets["permissions"]["allow"][1], "new"]  # type: ignore[index]
    assert laptop.values()["env"] == {"KEY": "laptops"}


def test_a_secret_where_a_shared_value_was_doesnt_delete_it_elsewhere(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"statusLine": {"type": "command", "command": "status"}})
    pc.sync({"statusLine": {"type": "command", "command": f"status --token {TOKEN}"}})
    laptop.sync()
    assert laptop.values() == laptop.shared() == {"statusLine": {"type": "command", "command": "status"}}


def test_keys_that_never_sync_stay_as_they_are_on_each_side(pc: Machine, laptop: Machine) -> None:
    together(pc, laptop, {"model": "opus", "permissions": {"defaultMode": "plan", "allow": ["a"]}, "sandbox": {"a": 1}})
    laptop.never_sync = ["permissions.defaultMode", "sandbox", "mod"]
    result = laptop.sync({"model": "new", "permissions": {"defaultMode": "auto", "allow": ["a", "b"]}})
    pc.sync()
    assert pc.values() == {
        "model": "new",
        "permissions": {"defaultMode": "plan", "allow": ["a", "b"]},
        "sandbox": {"a": 1},
    }
    assert laptop.values()["permissions"]["defaultMode"] == "auto"
    assert (result.plan.own_values, result.plan.held_back) == ((), ())


def test_memlofts_own_hooks_never_sync(pc: Machine, laptop: Machine) -> None:
    pc.sync({"hooks": {"Stop": [OWN_HOOK, LINT], "SessionStart": [OWN_HOOK]}})
    assert pc.shared() == {"hooks": {"Stop": [LINT]}}
    laptop.sync({"hooks": {"Stop": [OWN_HOOK]}})
    assert laptop.values() == {"hooks": {"Stop": [OWN_HOOK, LINT]}}
    pc.sync({"hooks": {"Stop": [LINT]}})  # memloft hooks remove
    laptop.sync()
    assert laptop.values() == {"hooks": {"Stop": [OWN_HOOK, LINT]}}


def test_a_hook_in_one_group_with_memlofts_syncs(pc: Machine, laptop: Machine) -> None:
    mixed = {"hooks": {"Stop": [{"hooks": [*OWN_HOOK["hooks"], *LINT["hooks"]]}]}}
    pc.sync(mixed)
    assert pc.shared() == {"hooks": {"Stop": [{"hooks": LINT["hooks"]}]}}
    assert pc.values() == mixed  # nothing arrived, so the file isn't touched
    laptop.sync()
    laptop.sync({})
    pc.sync()
    assert pc.values() == {"hooks": {"Stop": [OWN_HOOK]}}


def test_a_file_that_doesnt_change_keeps_its_bytes() -> None:
    odd = b'{"b":1,\r\n"a" : [ 2,1,1 ]}'
    done = plan(odd, b'{"a": [1, 2], "b": 1}', {})
    assert (done.machine, done.repo) == (odd, b'{"a": [1, 2], "b": 1}')


def test_a_preview_leaves_out_a_file_that_ends_up_with_the_settings_it_had() -> None:
    def copy(values: dict[str, Any], last: dict[str, Any]) -> Copy:
        return Copy(json.dumps(values).encode(), last)

    model = {"model": "opus"}
    # The first one deleted the model, which takes it from the second, until the third brings it back
    copies = {"one": copy({}, model), "two": copy({**model, "theme": "dark"}, model), "three": copy(model, {})}
    seen = preview(copies, json.dumps(model).encode())
    assert seen.machine == {
        "one": Edit(creates=False, added=("model", "theme"), changed=(), deleted=()),
        "three": Edit(creates=False, added=("theme",), changed=(), deleted=()),
    }


def test_a_file_that_changes_keeps_its_layout() -> None:
    old = b'\xef\xbb\xbf{\r\n    "name": "caf\xc3\xa9"\r\n}\r\n'
    new = plan(old, b'{"name": "caf\xc3\xa9", "new": 1.0}', {"name": "caf\u00e9"}).machine
    assert new == b'\xef\xbb\xbf{\r\n    "name": "caf\xc3\xa9",\r\n    "new": 1.0\r\n}\r\n'


@pytest.mark.parametrize("bad", [b"", b"{", b"[]", b"// text\n{}", b'{"a": NaN}', b'{"a": "\\ud800"}', b"\xff"])
def test_a_file_memloft_cant_read_is_left_alone(bad: bytes) -> None:
    good, last = b'{"a": 1}', {"a": 2}
    for machine, repo in ((bad, good), (good, bad)):
        left = plan(machine, repo, last)
        assert (left.machine, left.repo, left.values) == (machine, repo, last)
        assert left.left_out


def test_no_files_at_all_stays_that_way() -> None:
    assert plan(None, None, {}) == Plan(None, None, {})
    assert plan(b'{"env": {"A": "1"}}', None, {}).repo is None


def test_a_link_is_left_to_the_tool_that_made_it(pc: Machine, monkeypatch: pytest.MonkeyPatch) -> None:
    pc.write({"model": "opus"})
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == pc.file)
    assert pc.sync().plan.left_out
    assert not pc.repo.exists()


def test_a_file_claude_code_changes_during_the_sync_waits(
    pc: Machine, laptop: Machine, monkeypatch: pytest.MonkeyPatch
) -> None:
    together(pc, laptop, {"model": "opus"})
    pc.sync({"model": "new"})
    real_plan = plan

    def slow_plan(*arguments: Any) -> Plan:
        laptop.write({"model": "opus", "theme": "dark"})
        return real_plan(*arguments)

    with monkeypatch.context() as patch:
        patch.setattr("memloft.claude_settings.plan", slow_plan)
        assert laptop.sync().busy
    assert laptop.values() == {"model": "opus", "theme": "dark"}
    laptop.sync()
    assert laptop.values() == laptop.shared() == {"model": "new", "theme": "dark"}


def test_a_manifest_from_before_settings_synced_still_loads(tmp_path: Path) -> None:
    file = tmp_path / "manifest.json"
    manifest.save(file, Manifest("url"))
    data = json.loads(file.read_text())
    del data["settings"]
    file.write_text(json.dumps(data))
    assert manifest.load(file, "url") == Manifest("url")

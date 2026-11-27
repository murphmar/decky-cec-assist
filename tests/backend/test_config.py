"""The settings file: validation, loading and atomic saving."""

from __future__ import annotations

import json
import os

import pytest
from cecassist import config as cfg

# ---- normalize_config -------------------------------------------------------


def test_defaults_for_garbage():
    for data in (None, [], "x", 3, {"enabled": "yes"}):
        assert cfg.normalize_config(data) == cfg.default_config()


def test_defaults():
    c = cfg.default_config()
    assert c["enabled"] and c["streamGuard"] and "armBeforeSleep" not in c
    assert not c["unknownWakeBlocks"] and not c["pauseCecd"]
    assert c["block"] is None and c["sourceOverrides"] == {}


def test_keeps_valid_values():
    data = {
        "version": 1,
        **{k: not v for k, v in cfg.TOGGLES.items()},
        "sourceOverrides": {"0000:00:02.1": "remote", "PNP0C0D:00": "ignore", "xhci": "person"},
        "block": {
            "since": 1795564389300,
            "bootId": "1b2c",
            "reason": "Woken by network",
            "causes": ["network", "stream"],
        },
    }
    assert cfg.normalize_config(data) == data


@pytest.mark.parametrize("value", ["", "Remote", "user", "block", None, 1, True])
def test_drops_invalid_overrides(value):
    c = cfg.normalize_config({"sourceOverrides": {"a": value, "b": "remote"}})
    assert c["sourceOverrides"] == {"b": "remote"}


def test_drops_invalid_override_names():
    c = cfg.normalize_config({"sourceOverrides": {"": "remote", "x" * 201: "remote", "ok": "ignore"}})
    assert c["sourceOverrides"] == {"ok": "ignore"}


@pytest.mark.parametrize(
    "block",
    [
        {"since": "1", "bootId": "b", "reason": "r"},
        {"since": True, "bootId": "b", "reason": "r"},
        {"since": float("nan"), "bootId": "b", "reason": "r"},
        {"since": float("inf"), "bootId": "b", "reason": "r"},
        {"since": 1, "bootId": "", "reason": "r"},
        {"since": 1, "bootId": "b", "reason": None},
        {"since": 1, "bootId": 5, "reason": "r"},
        "blocking",
        [],
    ],
)
def test_drops_invalid_blocks(block):
    assert cfg.normalize_config({"block": block})["block"] is None


def test_unknown_keys_are_dropped():
    c = cfg.normalize_config({"runAsRoot": True, "enabled": False})
    assert "runAsRoot" not in c and c["enabled"] is False


def test_normalize_is_stable():
    c = cfg.normalize_config({"enabled": False, "sourceOverrides": {"a": "remote"}})
    assert cfg.normalize_config(c) == c


# ---- loading and saving -----------------------------------------------------


def test_missing_file_gives_defaults(tmp_path):
    assert cfg.load_config(str(tmp_path / "nope.json")) == cfg.default_config()


@pytest.mark.parametrize("content", ["", "{", "not json", '{"enabled": tru'])
def test_corrupt_or_truncated_file_gives_defaults(tmp_path, content):
    path = tmp_path / "config.json"
    path.write_text(content)
    errors = []
    assert cfg.load_config(str(path), on_error=errors.append) == cfg.default_config()
    assert errors and "Couldn't read" in errors[0]


def test_unreadable_file_without_error_callback(tmp_path):
    path = tmp_path / "config.json"
    path.mkdir()  # reading a directory fails with an OSError
    assert cfg.load_config(str(path)) == cfg.default_config()


def test_round_trip(tmp_path):
    path = str(tmp_path / "sub" / "config.json")
    data = cfg.normalize_config({"enabled": False, "sourceOverrides": {"a": "remote"}})
    cfg.write_json_atomic(path, data)
    assert cfg.load_config(path) == data
    assert [f for f in os.listdir(tmp_path / "sub") if f.startswith(".config-")] == []


def test_save_that_fails_halfway_keeps_the_old_file(tmp_path, monkeypatch):
    path = str(tmp_path / "config.json")
    cfg.write_json_atomic(path, {"enabled": True})

    def broken_dump(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(json, "dump", broken_dump)
    with pytest.raises(OSError):
        cfg.write_json_atomic(path, {"enabled": False})
    monkeypatch.undo()
    assert json.loads(open(path).read()) == {"enabled": True}
    assert [f for f in os.listdir(tmp_path) if f.startswith(".config-")] == []


def test_cleanup_failure_after_a_failed_save_is_ignored(tmp_path, monkeypatch):
    path = str(tmp_path / "config.json")
    monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("no")))
    monkeypatch.setattr(os, "unlink", lambda p: (_ for _ in ()).throw(OSError("also no")))
    with pytest.raises(OSError):
        cfg.write_json_atomic(path, {})


def test_block_causes():
    base = {"since": 1, "bootId": "b", "reason": "r"}
    # Saved before causes existed: it was a network block.
    assert cfg.normalize_config({"block": base})["block"]["causes"] == ["network"]
    assert cfg.normalize_config({"block": {**base, "causes": ["stream", "bogus", "stream"]}})["block"]["causes"] == [
        "stream"
    ]
    # No valid cause left: no block.
    assert cfg.normalize_config({"block": {**base, "causes": ["bogus"]}})["block"] is None
    assert cfg.normalize_config({"block": {**base, "causes": []}})["block"] is None

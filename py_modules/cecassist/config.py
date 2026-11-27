"""The settings file.

Everything loaded or saved goes through ``normalize_config``, which drops
anything invalid, and files are written atomically, so a crash can never
leave a broken file behind.
"""

from __future__ import annotations

import json
import os
import tempfile

CONFIG_VERSION = 1

# What the user can set a wakeup source to in the panel. "remote" blocks the
# TV wake, "person" allows it, "ignore" leaves the source out of the decision.
OVERRIDES = ("remote", "person", "ignore")

# On/off settings and their defaults.
TOGGLES = {
    "enabled": True,
    # Block before every sleep and allow again on wakes a person caused.
    # Closes the race with steamos-manager's Wake() call after resume.
    "armBeforeSleep": True,
    # Block when no wakeup counter moved, so the cause is unknown.
    "unknownWakeBlocks": False,
    # When the block ends because someone is using the machine, wake the TV.
    "wakeTvOnRelease": True,
    "releaseOnButton": True,
    "releaseOnNewDevice": True,
    "releaseOnSteamInput": True,
    # Also pause cecd while blocking, for TVs that still switch input.
    "pauseCecd": False,
    # Register as a recording device (CEC address 1) instead of a playback
    # device (address 4), so a sleeping Apple TV or other player can't lose
    # its address to the Steam Machine. Independent of "enabled".
    "keepAddress4Free": True,
    # Leave the TV alone while a Steam Link / Remote Play stream is running,
    # however the machine woke. Independent of "enabled" (the wake guard).
    "streamGuard": True,
}

# Why a block is in place: a network wake, a stream, or both.
CAUSES = ("network", "stream")

MAX_NAME = 200


def default_config() -> dict:
    return {
        "version": CONFIG_VERSION,
        **TOGGLES,
        # Wakeup source name -> "remote" | "person" | "ignore".
        "sourceOverrides": {},
        # Present only while blocking: what to pick up again after a restart.
        "block": None,
    }


def _number(value) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):  # NaN / inf
        return None
    return value


def _name(value) -> bool:
    return isinstance(value, str) and 0 < len(value) <= MAX_NAME


def normalize_config(data) -> dict:
    """Returns a valid config built from `data`, dropping anything invalid."""
    config = default_config()
    if not isinstance(data, dict):
        return config

    for key in TOGGLES:
        if isinstance(data.get(key), bool):
            config[key] = data[key]

    overrides = data.get("sourceOverrides")
    if isinstance(overrides, dict):
        config["sourceOverrides"] = {
            name: mode for name, mode in overrides.items() if _name(name) and mode in OVERRIDES
        }

    block = data.get("block")
    if isinstance(block, dict):
        since = _number(block.get("since"))
        boot_id = block.get("bootId")
        reason = block.get("reason")
        if since is not None and _name(boot_id) and _name(reason):
            causes = block.get("causes")
            if isinstance(causes, list):
                causes = sorted({c for c in causes if c in CAUSES})
            else:
                causes = ["network"]  # records from before causes were saved
            if causes:
                config["block"] = {"since": since, "bootId": boot_id, "reason": reason, "causes": causes}
    return config


def write_json_atomic(path: str, data: dict) -> None:
    """Writes `data` to `path` so readers only ever see the old or new file."""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".config-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, sort_keys=True)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_config(path: str, on_error=None) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return normalize_config(json.load(f))
    except FileNotFoundError:
        return default_config()
    except (OSError, ValueError) as exc:
        if on_error:
            on_error(f"Couldn't read {path} ({exc}); starting with default settings")
        return default_config()

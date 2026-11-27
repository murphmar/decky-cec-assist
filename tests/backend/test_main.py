"""The plugin's wiring: Decky lifecycle, frontend methods, sleep/wake loops."""

from __future__ import annotations

import asyncio
import json
import os

import pytest
from conftest import BEFORE, BY_NETWORK


class FakeSystem:
    """Replaces the machine-facing parts of cecassist.system."""

    def __init__(self):
        self.counts = BEFORE
        self.gap = 0.0
        self.guard = False
        self.wakes = 0
        self.watching = False
        self.held = False
        self.sleep_callback = None
        self.legacy_ok = True


@pytest.fixture
def fake(main, monkeypatch):
    from cecassist import system

    f = FakeSystem()
    monkeypatch.setattr(system, "read_wakeup_sources", lambda: f.counts)
    monkeypatch.setattr(system, "suspend_gap", lambda: f.gap)
    monkeypatch.setattr(system, "boot_id", lambda: "boot-1")

    class Cecd:
        def __init__(self, user):
            self.user = user

        def find(self):
            return {"bus": "system", "pid": 5}

        def wakes_tv(self):
            return True

        def remove_legacy(self):
            f.legacy_removed = getattr(f, "legacy_removed", 0) + 1
            return f.legacy_ok

        def set_address_override(self, on):
            f.address = on
            return True

        def guard_installed(self):
            return f.guard

        def install_guard(self):
            f.guard = True
            return True

        def remove_guard(self):
            f.guard = False
            return True

        def wake(self):
            if f.guard:
                return False, "Access denied"
            f.wakes += 1
            return True, ""

        def pause(self):
            return True

        def resume(self):
            pass

    class SleepHook:
        async def hold(self):
            f.held = True
            return True

        async def release(self):
            f.held = False

    class InputWatcher:
        def __init__(self, on_activity):
            f.on_activity = on_activity

        def start(self):
            f.watching = True

        def stop(self):
            f.watching = False

    async def watch_sleep(on_change, on_error):
        f.sleep_callback = on_change
        f.sleep_error = on_error
        await asyncio.Future()

    monkeypatch.setattr(system, "Cecd", Cecd)
    monkeypatch.setattr(system, "SleepHook", SleepHook)
    monkeypatch.setattr(system, "InputWatcher", InputWatcher)
    monkeypatch.setattr(system, "watch_sleep", watch_sleep)
    return f


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


def test_lifecycle_and_network_wake(main, fake, decky):
    async def go():
        plugin = main.Plugin()
        await plugin._main()
        await settle()
        state = await plugin.get_state()
        assert state["state"] == "idle" and state["sleepHook"] and fake.held
        assert fake.address  # address 4 kept free by default
        assert state["cecd"] == {"bus": "system", "pid": 5}

        # logind: going to sleep, then awake after a network wake.
        await fake.sleep_callback(True)
        assert fake.guard and (await plugin.get_state())["state"] == "armed"
        fake.counts, fake.gap = BY_NETWORK, 600.0
        await fake.sleep_callback(False)
        state = await plugin.get_state()
        assert state["state"] == "blocking" and fake.guard and fake.watching
        assert state["lastWake"]["sleptS"] == 600.0

        # The clock loop sees the same wake and ignores it.
        await asyncio.sleep(0.4)
        assert (await plugin.get_state())["lastWake"]["sleptS"] == 600.0

        # Someone presses a button.
        plugin.engine.since -= 60_000
        fake.on_activity("button", "button on pad")
        await asyncio.sleep(0.5)
        assert (await plugin.get_state())["state"] == "idle"
        assert fake.wakes == 1 and not fake.guard

        events = [e[0] for e in decky.emitted]
        assert "state" in events
        assert ("notify", "CEC Assist", "Left the TV alone: woken over the network") in decky.emitted

        saved = json.load(open(os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "config.json")))
        assert saved["block"] is None

        await plugin._unload()
        assert not fake.held

    asyncio.run(go())


def test_clock_loop_catches_a_missed_logind_signal(main, fake):
    async def go():
        plugin = main.Plugin()
        await plugin._main()
        fake.counts, fake.gap = BY_NETWORK, 30.0
        await asyncio.sleep(0.6)
        assert (await plugin.get_state())["state"] == "blocking"
        await plugin._unload()

    asyncio.run(go())


def test_clock_loop_looks_for_a_missing_cecd(main, fake, monkeypatch):
    async def go():
        monkeypatch.setattr(main, "CECD_RETRY_S", 0.0)
        plugin = main.Plugin()
        await plugin._main()
        calls = []

        async def check():
            calls.append(1)

        plugin.engine.cecd = None
        monkeypatch.setattr(plugin.engine, "check_cecd", check)
        await asyncio.sleep(0.6)
        assert calls
        await plugin._unload()

    asyncio.run(go())


def test_frontend_methods(main, fake, decky):
    async def go():
        plugin = main.Plugin()
        await plugin._main()
        state = await plugin.set_setting("pauseCecd", True)
        assert state["config"]["pauseCecd"] is True
        state = await plugin.set_source_override("acpi", "ignore")
        assert state["config"]["sourceOverrides"] == {"acpi": "ignore"}
        state = await plugin.simulate_network_wake()
        assert state["state"] == "blocking"
        plugin.engine.since -= 60_000
        await plugin.steam_input("controller button")
        assert (await plugin.get_state())["state"] == "idle"
        assert (await plugin.test_guard())["blocked"]
        assert (await plugin.wake_tv_now())["ok"]
        await plugin.simulate_network_wake()
        assert (await plugin.release_now())["state"] == "idle"
        await plugin.set_streaming("iPhone")
        state = await plugin.get_state()
        assert state["streaming"] == "iPhone" and state["state"] == "blocking"
        await plugin.steam_input("Steam: controller 1 button 0")
        assert (await plugin.get_state())["state"] == "blocking"  # streamed input ignored
        await plugin.set_streaming("")
        assert (await plugin.get_state())["state"] == "idle"
        await plugin.log("warning", "hello")
        await plugin.log("bogus", "hi")
        await plugin._unload()

    asyncio.run(go())


def test_clock_loop_survives_errors(main, fake, monkeypatch):
    from cecassist import system

    async def go():
        plugin = main.Plugin()
        await plugin._main()
        calls = []

        def broken():
            calls.append(1)
            raise OSError("sysfs gone")

        monkeypatch.setattr(system, "read_wakeup_sources", broken)
        real_sleep = asyncio.sleep
        monkeypatch.setattr(main.asyncio, "sleep", lambda s: real_sleep(min(s, 0.01)))
        await real_sleep(0.1)
        assert calls
        fake.sleep_error("Sleep watcher error: boom")
        await plugin._unload()

    asyncio.run(go())


def test_uninstall_cleans_up(main, fake):
    async def go():
        fake.guard = True
        fake.address = True
        await main.Plugin()._uninstall()
        assert not fake.guard and not fake.address

    asyncio.run(go())


def test_unload_before_start(main):
    asyncio.run(main.Plugin()._unload())


def test_removes_cec_wake_guard_leftovers_after_starting(main, fake, decky, caplog):
    async def go():
        plugin = main.Plugin()
        await plugin._main()
        assert fake.legacy_removed == 1
        await plugin._unload()
        fake.legacy_ok = False
        plugin = main.Plugin()
        await plugin._main()
        await plugin._unload()

    asyncio.run(go())
    assert "Couldn't remove every file left by CEC Wake Guard" in caplog.text


def test_migrates_settings_from_cec_wake_guard(main, decky):
    import json as _json

    old_dir = os.path.join(decky.DECKY_HOME, "settings", "cec-wake-guard")
    os.makedirs(old_dir)
    with open(os.path.join(old_dir, "config.json"), "w") as fh:
        _json.dump({"enabled": False, "keepAddress4Free": True}, fh)
    plugin = main.Plugin()
    asyncio.run(plugin._migration())
    with open(plugin.config_path) as fh:
        assert _json.load(fh)["enabled"] is False
    assert not os.path.exists(os.path.join(old_dir, "config.json"))


def test_never_migrates_over_newer_settings(main, decky):
    old_dir = os.path.join(decky.DECKY_HOME, "settings", "cec-wake-guard")
    os.makedirs(old_dir)
    with open(os.path.join(old_dir, "config.json"), "w") as fh:
        fh.write('{"enabled": false}')
    plugin = main.Plugin()
    with open(plugin.config_path, "w") as fh:
        fh.write('{"enabled": true}')
    asyncio.run(plugin._migration())
    with open(plugin.config_path) as fh:
        assert '"enabled": true' in fh.read()

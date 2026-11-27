"""Every situation the engine handles. Each test is a short story."""

from __future__ import annotations

import pytest
from cecassist.engine import BUTTON_GRACE_MS, DEVICE_GRACE_MS, Engine, diff_wake
from conftest import (
    BEFORE,
    BY_CONTROLLER,
    BY_NETWORK,
    BY_NOTHING,
    FakeHost,
    run,
    sleep_and_wake,
    snapshot,
    started,
)

# ---- working out what woke the machine --------------------------------------


def test_network_counter_means_remote():
    r = diff_wake(BEFORE, BY_NETWORK, {})
    assert r["kind"] == "remote"
    assert r["counter"] == "wakeupCount"
    assert r["sources"] == [{"name": "nic", "delta": 1, "category": "network", "override": "", "decision": "remote"}]


def test_input_counter_means_person():
    assert diff_wake(BEFORE, BY_CONTROLLER, {})["kind"] == "person"


def test_nothing_moved_is_unknown():
    r = diff_wake(BEFORE, BY_NOTHING, {})
    assert r == {"kind": "unknown", "counter": None, "sources": []}


def test_a_person_wins_over_the_network():
    # If both moved, someone was there: never leave them without a TV.
    assert diff_wake(BEFORE, snapshot(nic=1, usb=1, acpi=0), {})["kind"] == "person"


def test_other_sources_are_ignored():
    # On a Steam Machine the Wi-Fi port and serio0 tick on every wake.
    assert diff_wake(BEFORE, snapshot(nic=0, usb=0, acpi=3), {})["kind"] == "unknown"
    assert diff_wake(BEFORE, snapshot(nic=1, usb=0, acpi=3), {})["kind"] == "remote"


def test_real_steam_machine_wakes():
    """Counters recorded on a Steam Machine (SteamOS 3.10.0, 2026-11-25)."""

    def snap(counts):
        cats = {
            "0000:00:02.1": "network",
            "device:0b": "network",
            "0000:05:00.0": "network",
            "0000:00:02.2": "other",
            "device:0e": "other",
            "serio0": "other",
            "0000:07:00.3": "input",
            "device:26": "input",
            "1-3": "input",
        }
        return {n: {"wakeupCount": 0, "eventCount": counts.get(n, 0), "category": c} for n, c in cats.items()}

    base = {
        "0000:00:02.1": 10,
        "device:0b": 10,
        "0000:05:00.0": 5,
        "0000:00:02.2": 16,
        "device:0e": 16,
        "serio0": 10,
        "0000:07:00.3": 5,
        "device:26": 3,
        "1-3": 2,
    }
    magic_packet = dict(
        base,
        **{"0000:00:02.1": 12, "device:0b": 12, "0000:05:00.0": 6, "0000:00:02.2": 18, "device:0e": 18, "serio0": 11},
    )
    controller = dict(
        base, **{"0000:00:02.2": 18, "device:0e": 18, "serio0": 11, "0000:07:00.3": 7, "device:26": 4, "1-3": 3}
    )
    assert diff_wake(snap(base), snap(magic_packet), {})["kind"] == "remote"
    assert diff_wake(snap(base), snap(controller), {})["kind"] == "person"


def test_overrides():
    after = snapshot(nic=0, usb=0, acpi=1)
    assert diff_wake(BEFORE, after, {"acpi": "remote"})["kind"] == "remote"
    assert diff_wake(BEFORE, after, {"acpi": "person"})["kind"] == "person"
    assert diff_wake(BEFORE, after, {"acpi": "ignore"})["kind"] == "unknown"
    both = snapshot(nic=1, usb=0, acpi=1)
    assert diff_wake(BEFORE, both, {"acpi": "ignore"})["kind"] == "remote"
    assert diff_wake(BEFORE, BY_NETWORK, {"nic": "person"})["kind"] == "person"


def test_event_count_is_the_fallback():
    before = {"nic": {"wakeupCount": 0, "eventCount": 5, "category": "network"}}
    after = {"nic": {"wakeupCount": 0, "eventCount": 6, "category": "network"}}
    r = diff_wake(before, after, {})
    assert (r["kind"], r["counter"]) == ("remote", "eventCount")


def test_new_and_missing_sources_are_skipped():
    assert diff_wake({}, BY_NETWORK, {})["kind"] == "unknown"
    assert diff_wake(BY_NETWORK, {}, {})["kind"] == "unknown"


# ---- the main promise -------------------------------------------------------


def test_network_wake_leaves_the_tv_alone():
    async def go():
        host, engine = await started()
        await sleep_and_wake(engine, host, BY_NETWORK)
        assert not host.tv_on
        assert engine.state == "blocking"
        assert host.guard and host.watching
        assert host.toasts == ["Left the TV alone: woken over the network"]
        assert engine.view()["lastWake"]["kind"] == "remote"

    run(go())


def test_controller_wake_wakes_the_tv_as_usual():
    async def go():
        host, engine = await started()
        await sleep_and_wake(engine, host, BY_CONTROLLER)
        # cecd skipped its own wake while armed, so the plugin wakes the TV;
        # steamos-manager's Wake() then goes through too (harmless).
        assert host.wakes == ["plugin", "steamos-manager"]
        assert engine.state == "idle"
        assert not host.guard and not host.watching
        assert host.toasts == []

    run(go())


def test_person_wake_respects_steams_wake_tv_setting():
    async def go():
        host, engine = await started()
        host.steam_wakes_tv = False
        await engine.on_prepare_sleep(BEFORE)
        await engine.on_resume(BY_CONTROLLER, 60)
        assert engine.state == "idle" and not host.guard
        assert "plugin" not in host.wakes

    run(go())


def test_person_wake_while_turned_off_leaves_the_wake_to_steamos():
    async def go():
        host, engine = await started({"enabled": False})
        await sleep_and_wake(engine, host, BY_CONTROLLER)
        assert host.wakes == ["steamos-manager"]

    run(go())


def test_blocks_before_sleep_and_allows_after_a_person_wake():
    async def go():
        host, engine = await started()
        await engine.on_prepare_sleep(BEFORE)
        assert engine.state == "armed" and host.guard
        assert not host.sleep_held  # released so the sleep can go ahead
        await engine.on_resume(BY_CONTROLLER, 60)
        assert engine.state == "idle" and not host.guard
        assert host.sleep_held  # taken again for the next sleep

    run(go())


def test_unknown_wake_follows_the_setting():
    async def go():
        host, engine = await started()
        await sleep_and_wake(engine, host, BY_NOTHING)
        assert host.tv_on and engine.state == "idle"

        host, engine = await started({"unknownWakeBlocks": True})
        await sleep_and_wake(engine, host, BY_NOTHING)
        assert not host.tv_on and engine.state == "blocking"

    run(go())


def test_turned_off_never_blocks():
    async def go():
        host, engine = await started({"enabled": False})
        await sleep_and_wake(engine, host, BY_NETWORK)
        assert host.tv_on and engine.state == "idle" and not host.guard
        assert not host.sleep_held

    run(go())


def test_saves_the_block_before_installing_it():
    async def go():
        host, engine = await started()
        host.events.clear()
        await engine.on_resume(BY_NETWORK, 60)
        assert host.events.index("save block=yes") < host.events.index("install")
        assert host.last_saved["block"]["bootId"] == "boot-1"

    run(go())


# ---- someone sits down -------------------------------------------------------


async def blocked(config=None):
    host, engine = await started(config)
    await sleep_and_wake(engine, host, BY_NETWORK)
    assert engine.state == "blocking"
    host.time += 60_000
    return host, engine


def test_button_press_restores_cec_and_wakes_the_tv():
    async def go():
        host, engine = await blocked()
        await engine.on_activity("button", "button on Xbox Controller")
        assert engine.state == "idle"
        assert not host.guard and not host.watching
        assert host.wakes == ["plugin"]
        assert host.last_saved["block"] is None
        assert engine.view()["lastRelease"]["why"] == "button on Xbox Controller"
        assert host.toasts[-1] == "TV turned on"

    run(go())


@pytest.mark.parametrize(
    ("kind", "setting"),
    [("button", "releaseOnButton"), ("device", "releaseOnNewDevice"), ("steam", "releaseOnSteamInput")],
)
def test_each_kind_of_activity_can_be_turned_off(kind, setting):
    async def go():
        host, engine = await blocked({setting: False})
        await engine.on_activity(kind, "x")
        assert engine.state == "blocking"
        host2, engine2 = await blocked()
        await engine2.on_activity(kind, "x")
        assert engine2.state == "idle"

    run(go())


@pytest.mark.parametrize(("kind", "grace"), [("button", BUTTON_GRACE_MS), ("device", DEVICE_GRACE_MS)])
def test_input_right_after_waking_is_ignored(kind, grace):
    async def go():
        host, engine = await started()
        await sleep_and_wake(engine, host, BY_NETWORK)
        engine.since = host.time
        host.time += grace - 1
        await engine.on_activity(kind, "x")
        assert engine.state == "blocking"
        host.time += 1
        await engine.on_activity(kind, "x")
        assert engine.state == "idle"

    run(go())


def test_unknown_activity_kinds_and_idle_activity_do_nothing():
    async def go():
        host, engine = await blocked()
        await engine.on_activity("telepathy", "x")
        assert engine.state == "blocking"
        host, engine = await started()
        await engine.on_activity("button", "x")
        assert engine.state == "idle" and host.wakes == []

    run(go())


def test_restore_button():
    async def go():
        host, engine = await blocked()
        await engine.release_now()
        assert engine.state == "idle" and host.wakes == ["plugin"]

    run(go())


def test_wake_tv_now_while_blocking_restores_first():
    async def go():
        host, engine = await blocked()
        r = await engine.wake_tv_now()
        assert r["ok"] and engine.state == "idle" and host.tv_on

    run(go())


def test_wake_tv_now_while_idle():
    async def go():
        host, engine = await started()
        assert await engine.wake_tv_now() == {"ok": True, "message": ""}
        host.fail_wake = True
        assert (await engine.wake_tv_now())["ok"] is False

    run(go())


def test_failed_tv_wake_is_reported():
    async def go():
        host, engine = await blocked()
        host.fail_wake = True
        await engine.on_activity("button", "x")
        assert engine.state == "idle"
        assert host.toasts[-1] == "Couldn't turn the TV on"
        assert host.has_log("warning", "Wake TV: failed")

    run(go())


# ---- sleeping again ---------------------------------------------------------


def test_blocking_stays_through_another_network_wake():
    async def go():
        host, engine = await blocked()
        since = engine.since
        await sleep_and_wake(engine, host, snapshot(nic=2, usb=0, acpi=0))
        assert engine.state == "blocking" and not host.tv_on and host.watching
        assert engine.since != since
        assert host.toasts == ["Left the TV alone: woken over the network"]  # not repeated

    run(go())


def test_person_wake_after_a_blocked_session_wakes_the_tv():
    async def go():
        host, engine = await blocked()
        await engine.on_prepare_sleep(BY_NETWORK)
        assert host.guard and not host.watching  # stays blocked through the sleep
        await engine.on_resume(snapshot(nic=1, usb=1, acpi=0), 60)
        host.steamos_manager_wake()
        assert engine.state == "idle" and host.wakes == ["plugin", "steamos-manager"]
        assert engine.view()["lastRelease"]["why"] == "woken by a person"

    run(go())


def test_snapshots_while_armed_are_ignored():
    async def go():
        host, engine = await started()
        await engine.on_prepare_sleep(BEFORE)
        engine.note_snapshot(BY_NETWORK)  # a late snapshot after the wake
        await engine.on_resume(BY_NETWORK, 60)
        assert engine.view()["lastWake"]["kind"] == "remote"

    run(go())


# ---- settings ---------------------------------------------------------------


def test_turning_off_while_blocking_restores_without_waking_the_tv():
    async def go():
        host, engine = await blocked()
        await engine.set_setting("enabled", False)
        assert engine.state == "idle" and not host.guard and not host.tv_on
        assert not host.sleep_held
        await engine.set_setting("enabled", True)
        assert host.sleep_held

    run(go())


def test_turning_off_while_armed():
    async def go():
        host, engine = await started()
        await engine.on_prepare_sleep(BEFORE)
        await engine.set_setting("enabled", False)
        assert engine.state == "idle" and not host.guard

    run(go())


def test_wake_guard_setting_takes_and_drops_the_hook():
    async def go():
        host, engine = await started()
        await engine.set_setting("enabled", False)
        assert not host.sleep_held and not engine.sleep_hook
        await engine.set_setting("enabled", True)
        assert host.sleep_held and engine.sleep_hook

    run(go())


def test_invalid_settings_are_ignored():
    async def go():
        host, engine = await started()
        await engine.set_setting("enabled", "yes")
        await engine.set_setting("rootShell", True)
        assert engine.config["enabled"] is True and "rootShell" not in engine.config
        assert host.has_log("warning", "Ignoring invalid setting")

    run(go())


def test_pause_cecd_while_blocking():
    async def go():
        host, engine = await blocked({"pauseCecd": True})
        assert host.paused
        await engine.set_setting("pauseCecd", False)
        assert not host.paused
        await engine.set_setting("pauseCecd", True)
        assert host.paused
        await engine.on_activity("button", "x")
        assert not host.paused and host.tv_on

    run(go())


def test_pause_cecd_stops_it_claiming_the_tv():
    async def go():
        host, engine = await started({"pauseCecd": True})
        await sleep_and_wake(engine, host, BY_NETWORK)
        host.guard_works = False  # even if the block didn't work...
        host.steamos_manager_wake()
        assert not host.tv_on  # ...a paused cecd can't wake the TV

    run(go())


def test_source_overrides_change_the_next_decision_and_the_shown_one():
    async def go():
        host, engine = await started()
        acpi_wake = snapshot(nic=0, usb=0, acpi=1)
        await sleep_and_wake(engine, host, acpi_wake)
        assert engine.state == "idle"  # unknown: the TV wakes
        await engine.set_override("acpi", "remote")
        assert engine.view()["lastWake"]["sources"][0]["decision"] == "remote"
        assert host.last_saved["sourceOverrides"] == {"acpi": "remote"}
        await sleep_and_wake(engine, host, snapshot(nic=0, usb=0, acpi=2))
        assert engine.state == "blocking"
        await engine.set_override("acpi", "")
        assert engine.config["sourceOverrides"] == {}
        assert engine.view()["lastWake"]["sources"][0]["decision"] == "ignore"

    run(go())


def test_invalid_overrides_are_ignored():
    async def go():
        host, engine = await started()
        await engine.set_override("acpi", "maybe")
        await engine.set_override("", "remote")
        assert engine.config["sourceOverrides"] == {}

    run(go())


# ---- tests from the panel -----------------------------------------------------


def test_simulate_network_wake():
    async def go():
        host, engine = await started()
        await engine.simulate_network_wake()
        assert engine.state == "blocking" and host.guard
        host, engine = await started({"enabled": False})
        await engine.simulate_network_wake()
        assert engine.state == "idle"

    run(go())


def test_guard_test_passes_and_leaves_nothing_behind():
    async def go():
        host, engine = await started()
        r = await engine.test_guard()
        assert r == {"blocked": True, "message": "Call failed: Access denied"}
        assert not host.guard and not host.tv_on

    run(go())


def test_guard_test_while_blocking_keeps_the_block():
    async def go():
        host, engine = await blocked()
        assert (await engine.test_guard())["blocked"]
        assert host.guard

    run(go())


def test_guard_test_failure_warns():
    async def go():
        host, engine = await started()
        host.guard_works = False
        r = await engine.test_guard()
        assert not r["blocked"] and host.tv_on
        assert "guard-ineffective" in {w["kind"] for w in engine.view()["warnings"]}
        host.guard_works = True
        await engine.test_guard()
        assert engine.view()["warnings"] == []

    run(go())


def test_guard_test_without_cecd_or_install():
    async def go():
        host, engine = await started()
        host.cecd_running = False
        assert (await engine.test_guard())["message"] == "cecd isn't running"
        host.cecd_running = True
        host.fail_install = 1
        assert (await engine.test_guard())["message"] == "Couldn't install the block"

    run(go())


# ---- failures ---------------------------------------------------------------


def test_block_that_cant_be_installed():
    async def go():
        host, engine = await started()
        host.fail_install = 1
        await engine.on_resume(BY_NETWORK, 60)
        assert engine.state == "idle"
        assert host.last_saved["block"] is None
        assert "guard-failed" in {w["kind"] for w in engine.view()["warnings"]}
        assert host.toasts == ["Couldn't keep the TV from waking"]
        await engine.on_resume(snapshot(nic=2, usb=0, acpi=0), 60)
        assert engine.state == "blocking" and engine.view()["warnings"] == []

    run(go())


def test_arming_that_fails_still_blocks_after_a_network_wake():
    async def go():
        host, engine = await started()
        host.fail_install = 1
        await engine.on_prepare_sleep(BEFORE)
        assert engine.state == "idle"
        await engine.on_resume(BY_NETWORK, 60)
        assert engine.state == "blocking"

    run(go())


def test_block_that_cant_be_removed_is_retried():
    async def go():
        host, engine = await blocked()
        host.fail_remove = 1
        await engine.on_activity("button", "x")
        assert engine.state == "blocking" and host.guard
        assert host.last_saved["block"] is not None
        assert "release-failed" in {w["kind"] for w in engine.view()["warnings"]}
        await engine.release_now()
        assert engine.state == "idle" and not host.guard and host.tv_on
        assert engine.view()["warnings"] == []

    run(go())


def test_sleep_hook_failure_warns():
    async def go():
        host = FakeHost()
        host.fail_hold = True
        host, engine = await started(host=host)
        assert "no-sleep-hook" in {w["kind"] for w in engine.view()["warnings"]}
        await engine.set_setting("enabled", False)
        assert engine.view()["warnings"] == []

    run(go())


def test_save_failures_are_logged_not_fatal():
    async def go():
        host, engine = await started()
        host.save_fails = True
        await sleep_and_wake(engine, host, BY_NETWORK)
        assert engine.state == "blocking" and not host.tv_on
        assert host.has_log("error", "Couldn't save settings")

    run(go())


def test_one_error_cant_stop_later_events():
    async def go():
        host, engine = await started()

        async def boom():
            raise RuntimeError("bad sysfs")

        host.install_guard = boom
        await engine.on_resume(BY_NETWORK, 60)
        assert host.has_log("error", "Unexpected error")
        del host.install_guard
        await engine.on_resume(snapshot(nic=2, usb=0, acpi=0), 60)
        assert engine.state == "blocking"

    run(go())


def test_panel_update_errors_are_logged():
    async def go():
        host, engine = await started()

        def boom(view):
            raise RuntimeError("panel gone")

        host.changed = boom
        await engine.on_resume(BY_CONTROLLER, 60)
        assert host.has_log("error", "Panel update failed")

    run(go())


# ---- restarts ---------------------------------------------------------------


def test_cecd_missing_at_start_warns():
    async def go():
        host = FakeHost()
        host.cecd_running = False
        host, engine = await started(host=host)
        assert "cecd-missing" in {w["kind"] for w in engine.view()["warnings"]}
        assert engine.view()["cecd"] is None

    run(go())


def test_cecd_starting_after_the_plugin_is_picked_up():
    async def go():
        host = FakeHost()
        host.cecd_running = False
        host, engine = await started(host=host)
        await engine.check_cecd()
        assert engine.view()["cecd"] is None  # still not there
        host.cecd_running = True
        await engine.check_cecd()
        assert engine.view()["cecd"] and engine.view()["warnings"] == []
        assert host.has_log("info", "cecd appeared")
        await engine.check_cecd()  # nothing more to do

    run(go())


def test_cecd_appearing_retries_a_leftover_block():
    async def go():
        host = FakeHost()
        host.cecd_running = False
        host.guard = True  # left behind by a reboot
        host.fail_remove = 1
        host, engine = await started(host=host)
        kinds = {w["kind"] for w in engine.view()["warnings"]}
        assert kinds == {"cecd-missing", "release-failed"} and engine.state == "idle"
        host.cecd_running = True
        await engine.check_cecd()
        assert engine.view()["warnings"] == [] and not host.guard

    run(go())


def test_cecd_appearing_keeps_a_block_that_still_wont_come_off():
    async def go():
        host = FakeHost()
        host.cecd_running = False
        host.guard = True
        host.fail_remove = 2
        host, engine = await started(host=host)
        host.cecd_running = True
        await engine.check_cecd()
        assert {w["kind"] for w in engine.view()["warnings"]} == {"release-failed"}

    run(go())


def test_restart_while_blocking_keeps_blocking():
    async def go():
        host, engine = await blocked()
        await engine.stop()  # e.g. updating the plugin
        assert not host.guard and not host.watching and not host.sleep_held
        config = host.last_saved
        assert config["block"] is not None
        engine2 = Engine(host, config)
        await engine2.start()
        assert engine2.state == "blocking" and host.guard and host.watching
        assert engine2.since == config["block"]["since"]
        assert host.has_log("info", "Still blocking after a restart")

    run(go())


def test_block_from_before_a_reboot_is_dropped():
    async def go():
        host, engine = await blocked()
        config = host.last_saved
        host.boot = "boot-2"
        host.paused = True
        engine2 = Engine(host, config)
        await engine2.start()  # the crashed one never cleaned up
        assert engine2.state == "idle" and not host.guard and not host.paused
        assert host.last_saved["block"] is None

    run(go())


def test_leftover_block_without_a_record_is_removed():
    async def go():
        host = FakeHost()
        host.guard = True
        host, engine = await started(host=host)
        assert not host.guard

    run(go())


def test_leftover_block_that_cant_be_removed_warns():
    async def go():
        host = FakeHost()
        host.guard = True
        host.fail_remove = 1
        host, engine = await started(host=host)
        assert "release-failed" in {w["kind"] for w in engine.view()["warnings"]}

    run(go())


def test_block_record_when_turned_off_is_dropped():
    async def go():
        host, engine = await blocked()
        config = dict(host.last_saved, enabled=False)
        engine2 = Engine(host, config)
        await engine2.start()
        assert engine2.state == "idle" and not host.guard

    run(go())


# ---- found by the stress tests ----------------------------------------------


def test_guard_test_that_cant_remove_its_block_warns():
    async def go():
        host, engine = await started()
        host.fail_remove = 1
        await engine.test_guard()
        assert host.guard
        assert "release-failed" in {w["kind"] for w in engine.view()["warnings"]}
        # The next person wake (or Restore) removes it.
        await sleep_and_wake(engine, host, BY_CONTROLLER)
        assert not host.guard and host.tv_on

    run(go())


def test_block_already_in_place_counts_even_if_reinstalling_fails():
    async def go():
        host, engine = await blocked()
        host.cecd_running = False
        await engine.simulate_network_wake()
        assert engine.state == "blocking" and host.guard

    run(go())


# ---- keeping address 4 free ---------------------------------------------------


def test_keeps_address_4_free_by_default_and_independently_of_enabled():
    async def go():
        host, engine = await started()
        assert host.address_override
        host, engine = await started({"enabled": False})
        assert host.address_override  # a separate setting from the wake guard

    run(go())


def test_address_setting_can_be_turned_off_and_on():
    async def go():
        host, engine = await started()
        await engine.set_setting("keepAddress4Free", False)
        assert not host.address_override
        assert host.last_saved["keepAddress4Free"] is False
        await engine.set_setting("keepAddress4Free", True)
        assert host.address_override

    run(go())


def test_address_setting_is_kept_when_unloading():
    # Removing it reloads cecd, and re-registering is when it could take
    # address 4 from a sleeping player, so unloading leaves it in place.
    async def go():
        host, engine = await started()
        await engine.stop()
        assert host.address_override

    run(go())


def test_address_setting_that_fails_warns():
    async def go():
        host = FakeHost()
        host.fail_address = True
        host, engine = await started(host=host)
        assert "address-failed" in {w["kind"] for w in engine.view()["warnings"]}
        host.fail_address = False
        await engine.set_setting("keepAddress4Free", True)
        assert engine.view()["warnings"] == []

    run(go())


# ---- streaming ------------------------------------------------------------------


def test_guide_button_on_a_steam_link_controller_doesnt_switch_the_tv():
    """Found in use: WoL, then Steam Link from a phone, then its Guide button."""

    async def go():
        host, engine = await blocked()
        await engine.on_stream("iPhone")
        await engine.on_activity("steam", "Steam: controller 1 button")
        assert engine.state == "blocking" and not host.tv_on and host.wakes == []
        assert host.has_log("info", "Ignoring Steam: controller 1 button while streaming to iPhone")
        # The stream ends: the network wake's block stays until someone's at the TV.
        await engine.on_stream("")
        assert engine.state == "blocking" and engine.causes == {"network"}
        await engine.on_activity("steam", "Steam: controller 0 button")
        assert engine.state == "idle" and host.wakes == ["plugin"]

    run(go())


def test_ignored_steam_input_is_logged_once_per_stream():
    async def go():
        host, engine = await blocked()
        await engine.on_stream("iPhone")
        for _ in range(5):
            await engine.on_activity("steam", "Steam: controller 1 button")
        assert sum("Ignoring" in m for _, m in host.logs) == 1

    run(go())


def test_stream_while_awake_leaves_the_tv_alone_and_ends_quietly():
    async def go():
        host, engine = await started()
        await engine.on_stream("iPhone")
        assert engine.state == "blocking" and engine.causes == {"stream"} and host.guard
        assert host.toasts == ["Left the TV alone while streaming"]
        assert host.last_saved["block"]["causes"] == ["stream"]
        await engine.on_activity("steam", "Steam: controller 1 button")
        assert engine.state == "blocking"
        await engine.on_stream("")
        assert engine.state == "idle" and not host.guard
        assert host.wakes == []  # the TV is left as it is

    run(go())


def test_same_stream_reported_twice_changes_nothing():
    async def go():
        host, engine = await started()
        await engine.on_stream("iPhone")
        since = engine.since
        host.time += 5000
        await engine.on_stream("iPhone")
        assert engine.since == since and host.toasts == ["Left the TV alone while streaming"]

    run(go())


def test_stream_guard_off():
    async def go():
        host, engine = await started({"streamGuard": False})
        await engine.on_stream("iPhone")
        assert engine.state == "idle"
        # Streamed input still never counts as someone at the TV.
        host, engine = await blocked({"streamGuard": False})
        await engine.on_stream("iPhone")
        assert engine.causes == {"network"}
        await engine.on_activity("steam", "x")
        assert engine.state == "blocking"

    run(go())


def test_physical_input_during_a_stream_still_wakes_the_tv():
    async def go():
        host, engine = await blocked()
        await engine.on_stream("iPhone")
        await engine.on_activity("button", "button on Xbox Wireless Controller")
        assert engine.state == "idle" and host.wakes == ["plugin"]

    run(go())


def test_turning_guards_off_only_drops_their_own_cause():
    async def go():
        host, engine = await blocked()
        await engine.on_stream("iPhone")
        assert engine.causes == {"network", "stream"}
        await engine.set_setting("enabled", False)
        assert engine.state == "blocking" and engine.causes == {"stream"}
        assert host.last_saved["block"]["causes"] == ["stream"]
        await engine.set_setting("streamGuard", False)
        assert engine.state == "idle" and not host.guard and not host.tv_on
        await engine.set_setting("streamGuard", True)  # stream still running
        assert engine.state == "blocking" and engine.causes == {"stream"}

    run(go())


def test_restart_during_a_stream():
    async def go():
        host, engine = await started()
        await engine.on_stream("iPhone")
        await engine.stop()
        config = host.last_saved
        engine2 = Engine(host, config)
        await engine2.start()
        assert engine2.state == "blocking" and engine2.causes == {"stream"}
        # Steam reports right away that the stream is still running...
        await engine2.on_stream("iPhone")
        assert engine2.state == "blocking"
        # ...or that it ended while the plugin wasn't running.
        engine3 = Engine(host, config)
        await engine3.start()
        await engine3.on_stream("")
        assert engine3.state == "idle" and not host.guard

    run(go())


def test_restart_keeps_only_the_causes_still_turned_on():
    async def go():
        host, engine = await blocked()
        await engine.on_stream("iPhone")
        config = dict(host.last_saved, enabled=False)
        engine2 = Engine(host, config)
        await engine2.start()
        assert engine2.causes == {"stream"}
        config = dict(host.last_saved, enabled=False, streamGuard=False)
        host.guard = True
        engine3 = Engine(host, config)
        await engine3.start()
        assert engine3.state == "idle" and not host.guard

    run(go())


def test_view_shows_the_stream():
    async def go():
        host, engine = await started()
        await engine.on_stream("iPhone")
        v = engine.view()
        assert v["streaming"] == "iPhone" and v["causes"] == ["stream"]
        await engine.on_stream(None)  # odd data from Steam counts as no stream
        assert engine.view()["streaming"] == ""

    run(go())


def test_restore_during_a_stream_isnt_undone_by_the_same_stream():
    async def go():
        host, engine = await started()
        await engine.on_stream("iPhone")
        await engine.release_now()
        await engine.on_stream("iPhone")  # Steam reporting the same stream again
        assert engine.state == "idle"
        await engine.on_stream("")
        await engine.on_stream("steamdeck")  # a new stream
        assert engine.state == "blocking"

    run(go())


def test_turning_off_retries_a_block_that_couldnt_be_removed():
    async def go():
        host, engine = await started()
        host.fail_remove = 2
        await sleep_and_wake(engine, host, BY_CONTROLLER)
        await engine.release_now()
        assert engine.state == "blocking" and not engine.causes
        await engine.set_setting("enabled", False)
        assert engine.state == "idle" and not host.guard

    run(go())

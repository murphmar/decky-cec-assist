"""Randomized stress tests.

Hypothesis generates thousands of random sequences of events: sleeps ending
in network, person or unknown wakes, input arriving, settings changing, the
panel's buttons, the plugin restarting or crashing, the machine rebooting,
cecd disappearing, and the block failing to install or come off. After every
step it checks CEC Assist's promises. When a sequence breaks one, it's
shrunk to the shortest sequence that still does.

STRESS_RUNS sets how many sequences to try (CI uses more than local runs).
"""

from __future__ import annotations

import asyncio
import os

from cecassist.config import TOGGLES, normalize_config
from cecassist.engine import Engine
from conftest import BEFORE, FakeHost
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

RUNS = int(os.environ.get("STRESS_RUNS", "300"))
SOURCES = ("nic", "usb", "acpi")


class CecAssistMachine(RuleBasedStateMachine):
    def __init__(self):
        super().__init__()
        self.loop = asyncio.new_event_loop()
        self.host = FakeHost()
        self.config = {}
        self.counts = dict.fromkeys(SOURCES, 0)
        self.engine = self._new_engine()
        self.do(self.engine.start())

    def teardown(self):
        self.loop.close()

    # -- helpers ------------------------------------------------------------

    def do(self, coro):
        return self.loop.run_until_complete(coro)

    def snapshot(self):
        category = {"nic": "network", "usb": "input", "acpi": "other"}
        return {n: {"wakeupCount": c, "eventCount": c, "category": category[n]} for n, c in self.counts.items()}

    def _new_engine(self):
        config = self.host.last_saved if self.host.last_saved is not None else self.config
        engine = Engine(self.host, config)
        engine.note_snapshot(self.snapshot())
        return engine

    def warned(self, kind):
        return kind in {w["kind"] for w in self.engine.view()["warnings"]}

    @property
    def enabled(self):
        return self.engine.config["enabled"]

    # -- rules --------------------------------------------------------------

    @rule(
        cause=st.sampled_from(["network", "person", "unknown", "both", "other"]),
        slept=st.sampled_from([5.0, 600.0, 36_000.0]),
    )
    def sleep_and_wake(self, cause, slept):
        host = self.host
        self.engine.note_snapshot(self.snapshot())
        self.do(self.engine.on_prepare_sleep(self.snapshot()))
        if self.engine.state != "blocking":
            assert not host.watching, "watching input while asleep"
        moved = {"network": ["nic"], "person": ["usb"], "unknown": [], "both": ["nic", "usb"], "other": ["acpi"]}
        for name in moved[cause]:
            self.counts[name] += 1
        host.time += slept * 1000
        fail_install, fail_remove = host.fail_install, host.fail_remove
        guard_before = host.guard
        self.do(self.engine.on_resume(self.snapshot(), slept))
        kind = self.engine.view()["lastWake"]["kind"]
        host.time += 3000
        wakes_before = len(host.wakes)
        host.steamos_manager_wake()
        tv_woken = len(host.wakes) > wakes_before

        blocks = self.enabled and (kind == "remote" or (kind == "unknown" and self.engine.config["unknownWakeBlocks"]))
        if blocks and host.cecd_running and not fail_install:
            # THE promise: a network wake leaves the TV alone...
            assert not tv_woken, f"TV woken after a {kind} wake"
            assert self.engine.state == "blocking"
        if not blocks and host.cecd_running and not (fail_remove and guard_before):
            # ...and every other wake turns it on as usual.
            assert tv_woken, f"TV not woken after a {kind} wake"
            assert self.engine.state == "idle"

    @rule(kind=st.sampled_from(["button", "device", "steam"]), after_ms=st.sampled_from([0, 1_000, 10_000, 600_000]))
    def activity(self, kind, after_ms):
        self.host.time += after_ms
        was = self.engine.state
        plugin_wakes = self.host.wakes.count("plugin")
        self.do(self.engine.on_activity(kind, f"{kind} input"))
        if was != "blocking":
            assert self.engine.state == was, "input changed the state while not blocking"
            assert self.host.wakes.count("plugin") == plugin_wakes, "input woke the TV while not blocking"
        if kind == "steam" and self.engine.streaming:
            # Found in use: a Steam Link controller's Guide button switched the TV.
            assert self.engine.state == was, "streamed input changed the state"
            assert self.host.wakes.count("plugin") == plugin_wakes, "streamed input woke the TV"

    @rule(device=st.sampled_from(["iPhone", "steamdeck", ""]))
    def stream(self, device):
        was_causes = set(self.engine.causes)
        was_streaming = self.engine.streaming
        plugin_wakes = self.host.wakes.count("plugin")
        install_fails = self.host.fail_install > 0
        remove_fails = self.host.fail_remove > 0
        self.do(self.engine.on_stream(device))
        assert self.host.wakes.count("plugin") == plugin_wakes, "a stream starting or ending woke the TV"
        new_stream = device and device != was_streaming
        if new_stream and self.engine.config["streamGuard"] and self.host.cecd_running and not install_fails:
            assert self.engine.state == "blocking", "a stream didn't block the TV wake"
        if not device and was_causes == {"stream"} and not remove_fails:
            assert self.engine.state == "idle", "the block outlived the stream"

    @rule(key=st.sampled_from(sorted(TOGGLES)), value=st.booleans())
    def set_setting(self, key, value):
        remove_fails = self.host.fail_remove > 0
        self.do(self.engine.set_setting(key, value))
        if key == "enabled" and not value and not remove_fails:
            # The wake guard's own cause goes; a stream's block (its own switch) stays.
            assert "network" not in self.engine.causes
            if not self.engine.causes:
                assert self.engine.state == "idle"
        if key == "streamGuard" and not value and not remove_fails:
            assert "stream" not in self.engine.causes

    @rule(name=st.sampled_from(SOURCES), mode=st.sampled_from(["", "remote", "person", "ignore"]))
    def override(self, name, mode):
        self.do(self.engine.set_override(name, mode))

    @rule()
    def release_now(self):
        self.do(self.engine.release_now())

    @rule()
    def simulate(self):
        self.do(self.engine.simulate_network_wake())

    @rule()
    def test_guard(self):
        was_guard = self.host.guard
        remove_fails = self.host.fail_remove > 0
        self.do(self.engine.test_guard())
        if not remove_fails:
            assert self.host.guard == was_guard, "the guard test changed the block"

    @rule()
    def wake_tv_now(self):
        self.do(self.engine.wake_tv_now())

    @rule(crash=st.booleans(), reboot=st.booleans())
    def restart(self, crash, reboot):
        host = self.host
        remove_fails = host.fail_remove > 0
        if not crash:
            self.do(self.engine.stop())
            # Unloading never leaves anything behind (unless removal fails).
            assert not host.watching and not host.paused and not host.sleep_held
            assert remove_fails or not host.guard, "block left behind after unloading"
        # The plugin process is gone either way: no input watching, no lock.
        host.watching = False
        host.sleep_held = False
        if reboot:
            host.boot = f"{host.boot}+"
            host.paused = False  # cecd restarted
        self.engine = self._new_engine()
        self.do(self.engine.start())
        if reboot and not remove_fails:
            assert self.engine.state == "idle" and not host.guard, "block survived a reboot"

    @rule(n=st.integers(min_value=1, max_value=3))
    def fail_install(self, n):
        self.host.fail_install = n

    @rule(n=st.integers(min_value=1, max_value=2))
    def fail_remove(self, n):
        self.host.fail_remove = n

    @rule(running=st.booleans())
    def cecd(self, running):
        self.host.cecd_running = running

    @rule(fails=st.booleans())
    def disk(self, fails):
        self.host.save_fails = fails

    # -- promises checked after every step -----------------------------------

    @invariant()
    def blocking_means_blocked(self):
        if self.engine.state == "blocking":
            assert self.host.guard, "blocking without the block in place"

    @invariant()
    def idle_means_cec_works(self):
        if self.engine.state == "idle" and not self.warned("release-failed"):
            assert not self.host.guard, "block left in place while idle"
            assert not self.host.paused, "cecd left paused while idle"

    @invariant()
    def blocking_has_a_cause(self):
        if self.engine.state == "blocking" and not self.warned("release-failed"):
            assert self.engine.causes, "blocking with no reason to"
        if self.engine.state != "blocking":
            assert not self.engine.causes

    @invariant()
    def only_watches_while_blocking(self):
        if self.host.watching:
            assert self.engine.state == "blocking"

    @invariant()
    def never_blocks_when_off(self):
        if not self.enabled and not self.engine.config["streamGuard"]:
            assert self.engine.state != "blocking" or self.warned("release-failed")
        if not self.enabled:
            assert "network" not in self.engine.causes or self.warned("release-failed")

    @rule(fails=st.booleans())
    def address_fails(self, fails):
        self.host.fail_address = fails

    @invariant()
    def address_follows_its_setting(self):
        if not self.warned("address-failed"):
            assert self.host.address_override == self.engine.config["keepAddress4Free"]

    @invariant()
    def saved_config_is_always_valid(self):
        if self.host.last_saved is not None:
            assert normalize_config(self.host.last_saved) == self.host.last_saved

    @invariant()
    def panel_state_always_builds(self):
        view = self.engine.view()
        assert view["state"] in ("idle", "armed", "blocking")


CecAssistMachine.TestCase.settings = settings(
    max_examples=RUNS,
    stateful_step_count=40,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
TestCecAssist = CecAssistMachine.TestCase


def test_starts_clean():
    # A sanity check the machine above relies on.
    host = FakeHost()
    engine = Engine(host, {})
    engine.note_snapshot(BEFORE)
    asyncio.run(engine.start())
    assert engine.state == "idle" and not host.guard

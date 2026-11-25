"""Test setup: a stand-in for the `decky` module that Decky Loader provides,
and a pretend machine for the engine."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "py_modules"))

from cecassist.engine import Engine  # noqa: E402

BOOT = "boot-1"


def run(coro):
    return asyncio.run(coro)


class FakeHost:
    """A pretend machine: cecd, the D-Bus block, the TV, input and logind.

    ``steamos_manager_wake()`` plays steamos-manager calling Wake() after a
    resume: the TV only turns on if the block isn't in place.
    """

    def __init__(self):
        self.guard = False
        self.cecd_running = True
        self.paused = False
        self.watching = False
        self.sleep_held = False
        self.tv_on = False
        self.wakes: list[str] = []  # who woke the TV: "plugin" or "steamos-manager"
        self.fail_install = 0
        self.fail_remove = 0
        self.fail_hold = False
        self.fail_wake = False
        self.guard_works = True
        self.steam_wakes_tv = True
        self.address_override = False
        self.fail_address = False
        self.saved: list[dict] = []
        self.save_fails = False
        self.logs: list[tuple[str, str]] = []
        self.toasts: list[str] = []
        self.views: list[dict] = []
        self.time = 1_000_000.0
        self.boot = BOOT
        self.events: list[str] = []

    # -- Host interface -----------------------------------------------------

    async def install_guard(self):
        self.events.append("install")
        if self.fail_install > 0:
            self.fail_install -= 1
            return False
        if not self.cecd_running:
            return False
        self.guard = True
        return True

    async def remove_guard(self):
        self.events.append("remove")
        if self.fail_remove > 0:
            self.fail_remove -= 1
            return False
        self.guard = False
        return True

    def guard_installed(self):
        return self.guard

    async def call_wake(self):
        if not self.cecd_running:
            return False, "cecd isn't running"
        if self.guard and self.guard_works:
            return False, "Call failed: Access denied"
        if self.fail_wake:
            return False, "Call failed: Timeout"
        self.tv_on = True
        self.wakes.append("plugin")
        return True, ""

    async def set_address_override(self, on):
        if self.fail_address:
            return False
        self.address_override = on
        return True

    async def user_wakes_tv(self):
        return self.steam_wakes_tv

    async def find_cecd(self):
        return {"bus": "system", "pid": 1234} if self.cecd_running else None

    async def pause_cecd(self):
        self.paused = True
        return True

    async def resume_cecd(self):
        self.paused = False

    def start_watching(self):
        self.watching = True

    def stop_watching(self):
        self.watching = False

    async def hold_sleep(self):
        if self.fail_hold:
            return False
        self.sleep_held = True
        return True

    async def release_sleep(self):
        self.sleep_held = False

    async def save_config(self, config):
        if self.save_fails:
            raise OSError("disk full")
        self.saved.append(config)
        self.events.append(f"save block={'yes' if config['block'] else 'no'}")

    def log(self, level, message):
        self.logs.append((level, message))

    def notify(self, title, body):
        self.toasts.append(body)

    def changed(self, view):
        self.views.append(view)

    def now(self):
        return self.time

    def boot_id(self):
        return self.boot

    async def sleep(self, ms):
        self.time += ms

    # -- helpers ------------------------------------------------------------

    def steamos_manager_wake(self):
        """What steamos-manager does about 3 s after every resume."""
        if self.cecd_running and not (self.guard and self.guard_works) and not self.paused:
            self.tv_on = True
            self.wakes.append("steamos-manager")

    def has_log(self, level, fragment):
        return any(lv == level and fragment in m for lv, m in self.logs)

    @property
    def last_saved(self):
        return self.saved[-1] if self.saved else None


def snapshot(**counts):
    """A wakeup snapshot. snapshot(nic=1, xhci=0) -> categories by name prefix."""
    out = {}
    for name, n in counts.items():
        category = (
            "network" if name.startswith("nic") else "input" if name.startswith(("usb", "xhci", "bt")) else "other"
        )
        out[name] = {"wakeupCount": n, "eventCount": n, "category": category}
    return out


BEFORE = snapshot(nic=0, usb=0, acpi=0)
BY_NETWORK = snapshot(nic=1, usb=0, acpi=0)
BY_CONTROLLER = snapshot(nic=0, usb=1, acpi=0)
BY_NOTHING = BEFORE


async def sleep_and_wake(engine, host, after, slept=600.0):
    """A full sleep: logind's PrepareForSleep, the wake, then steamos-manager."""
    await engine.on_prepare_sleep(dict(engine.snapshot or BEFORE))
    host.time += slept * 1000
    await engine.on_resume(after, slept)
    host.time += 3000
    host.steamos_manager_wake()


async def started(config=None, host=None):
    host = host or FakeHost()
    engine = Engine(host, config or {})
    engine.note_snapshot(BEFORE)
    await engine.start()
    return host, engine


@pytest.fixture
def decky(tmp_path, monkeypatch):
    home = tmp_path / "home"
    decky_home = home / "homebrew"
    settings = decky_home / "settings" / "cec-assist"
    settings.mkdir(parents=True)

    mod = types.ModuleType("decky")
    mod.DECKY_USER = "deck"
    mod.DECKY_USER_HOME = str(home)
    mod.DECKY_HOME = str(decky_home)
    mod.DECKY_PLUGIN_SETTINGS_DIR = str(settings)
    mod.logger = logging.getLogger("cec-assist-test")
    mod.emitted = []

    async def emit(event, *args):
        mod.emitted.append((event, *args))

    def migrate_settings(*paths):
        import shutil

        moved = {}
        for p in paths:
            if os.path.isfile(p):
                dest = os.path.join(mod.DECKY_PLUGIN_SETTINGS_DIR, os.path.basename(p))
                shutil.move(p, dest)
                moved[p] = dest
        return moved

    mod.emit = emit
    mod.migrate_settings = migrate_settings
    monkeypatch.setitem(sys.modules, "decky", mod)
    monkeypatch.syspath_prepend(ROOT)
    sys.modules.pop("main", None)
    yield mod
    sys.modules.pop("main", None)


@pytest.fixture
def main(decky):
    import main as module

    return module

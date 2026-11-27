"""CEC Assist backend.

When the machine is woken over the network (Wake-on-LAN), SteamOS still
turns the TV on and switches it to this machine's input: about 3 seconds
after every wake, steamos-manager asks Valve's CEC service (cecd) to wake
the TV. This plugin blocks that one request when the wake came from the
network, and lets it through for every other wake.

The decisions live in ``cecassist.engine``; the machine-facing parts in
``cecassist.system``. This file connects the two to Decky and the frontend:

* ``SystemHost`` gives the engine the real machine;
* two loops tell the engine about sleep and wake: logind's PrepareForSleep
  signal, and a clock check that catches a wake even if that signal is missed;
* the ``Plugin`` methods are what the frontend can call.
"""

from __future__ import annotations

import asyncio
import os
import time

from cecassist import config as cfg
from cecassist import system
from cecassist.engine import Engine

import decky

# How often to look for cecd while it's missing, e.g. at boot.
CECD_RETRY_S = 5.0


class SystemHost:
    """The engine's ``Host``: the real machine, through ``cecassist.system``."""

    def __init__(self, plugin: Plugin):
        self.plugin = plugin
        self.cecd = system.Cecd(decky.DECKY_USER)
        self.sleep_hook = system.SleepHook()
        self.watcher = system.InputWatcher(self._activity)

    def _activity(self, kind: str, detail: str) -> None:
        asyncio.get_running_loop().create_task(self.plugin.engine.on_activity(kind, detail))

    async def install_guard(self) -> bool:
        return await asyncio.to_thread(self.cecd.install_guard)

    async def remove_guard(self) -> bool:
        return await asyncio.to_thread(self.cecd.remove_guard)

    def guard_installed(self) -> bool:
        return self.cecd.guard_installed()

    async def call_wake(self) -> tuple[bool, str]:
        return await asyncio.to_thread(self.cecd.wake)

    async def user_wakes_tv(self) -> bool:
        return await asyncio.to_thread(self.cecd.wakes_tv)

    async def set_address_override(self, on: bool) -> bool:
        return await asyncio.to_thread(self.cecd.set_address_override, on)

    async def find_cecd(self) -> dict | None:
        return await asyncio.to_thread(self.cecd.find)

    async def pause_cecd(self) -> bool:
        return await asyncio.to_thread(self.cecd.pause)

    async def resume_cecd(self) -> None:
        await asyncio.to_thread(self.cecd.resume)

    def start_watching(self) -> None:
        self.watcher.start()

    def stop_watching(self) -> None:
        self.watcher.stop()

    async def hold_sleep(self) -> bool:
        return await self.sleep_hook.hold()

    async def release_sleep(self) -> None:
        await self.sleep_hook.release()

    async def save_config(self, config: dict) -> None:
        await asyncio.to_thread(cfg.write_json_atomic, self.plugin.config_path, config)

    def log(self, level: str, message: str) -> None:
        {"warning": decky.logger.warning, "error": decky.logger.error}.get(level, decky.logger.info)(message)

    def notify(self, title: str, body: str) -> None:
        asyncio.get_running_loop().create_task(decky.emit("notify", title, body))

    def changed(self, view: dict) -> None:
        asyncio.get_running_loop().create_task(decky.emit("state", view))

    def now(self) -> float:
        return time.time() * 1000

    def boot_id(self) -> str:
        return system.boot_id()

    async def sleep(self, ms: float) -> None:
        await asyncio.sleep(ms / 1000)


class Plugin:
    def __init__(self):
        self.engine: Engine | None = None
        self._tasks: list[asyncio.Task] = []
        self._handled_gap = 0.0

    @property
    def config_path(self) -> str:
        return os.path.join(decky.DECKY_PLUGIN_SETTINGS_DIR, "config.json")

    # ---- called from the frontend ----------------------------------------

    async def get_state(self) -> dict:
        return self.engine.view()

    async def set_setting(self, key: str, value: bool) -> dict:
        await self.engine.set_setting(key, value)
        return self.engine.view()

    async def set_source_override(self, name: str, mode: str) -> dict:
        await self.engine.set_override(name, mode)
        return self.engine.view()

    async def release_now(self) -> dict:
        await self.engine.release_now()
        return self.engine.view()

    async def simulate_network_wake(self) -> dict:
        await self.engine.simulate_network_wake()
        return self.engine.view()

    async def test_guard(self) -> dict:
        return await self.engine.test_guard()

    async def wake_tv_now(self) -> dict:
        return await self.engine.wake_tv_now()

    async def set_streaming(self, client: str) -> None:
        await self.engine.on_stream(client)

    async def steam_input(self, detail: str) -> None:
        await self.engine.on_activity("steam", detail if detail.startswith("Steam: ") else f"Steam: {detail}")

    async def log(self, level: str, message: str) -> None:
        self.host.log(level if level in ("warning", "error") else "info", f"[frontend] {message}")

    # ---- sleep and wake --------------------------------------------------

    async def _sleep_changed(self, going_to_sleep: bool) -> None:
        if going_to_sleep:
            await self.engine.on_prepare_sleep(await asyncio.to_thread(system.read_wakeup_sources))
        else:
            await self._woke("logind")

    async def _woke(self, via: str) -> None:
        gap = system.suspend_gap()
        if gap - self._handled_gap <= 1.0:
            return  # already handled through the other path
        slept = gap - self._handled_gap
        self._handled_gap = gap
        self.host.log("info", f"Wake noticed via {via}")
        await self.engine.on_resume(await asyncio.to_thread(system.read_wakeup_sources), slept)

    async def _clock_loop(self) -> None:
        last_snapshot = last_cecd_check = 0.0
        while True:
            try:
                await asyncio.sleep(0.25)
                if system.suspend_gap() - self._handled_gap > 1.0:
                    await self._woke("clock")
                elif time.monotonic() - last_snapshot > 1.0:
                    self.engine.note_snapshot(await asyncio.to_thread(system.read_wakeup_sources))
                    last_snapshot = time.monotonic()
                if self.engine.cecd is None and time.monotonic() - last_cecd_check > CECD_RETRY_S:
                    # At boot the plugin can start before cecd does.
                    last_cecd_check = time.monotonic()
                    await self.engine.check_cecd()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # keep watching whatever happens
                self.host.log("error", f"Clock loop error: {exc!r}")
                await asyncio.sleep(2)

    # ---- lifecycle -------------------------------------------------------

    async def _migration(self):
        # Up to 0.1 this plugin was called "CEC Wake Guard". Carry its settings
        # over, but only if CEC Assist has none of its own yet, so an old copy
        # can never overwrite newer settings.
        old = os.path.join(decky.DECKY_HOME, "settings", "cec-wake-guard", "config.json")
        if os.path.exists(old) and not os.path.exists(self.config_path):
            decky.migrate_settings(old)

    async def _main(self):
        self.host = SystemHost(self)
        config = cfg.load_config(self.config_path, on_error=decky.logger.error)
        self.engine = Engine(self.host, config)
        self._handled_gap = system.suspend_gap()
        self.engine.note_snapshot(await asyncio.to_thread(system.read_wakeup_sources))
        await self.engine.start()
        # Only now that CEC Assist's own files are in place: remove what
        # CEC Wake Guard (the earlier name) left behind.
        if not await asyncio.to_thread(self.host.cecd.remove_legacy):
            decky.logger.warning("Couldn't remove every file left by CEC Wake Guard")
        loop = asyncio.get_running_loop()
        self._tasks = [
            loop.create_task(self._clock_loop()),
            loop.create_task(system.watch_sleep(self._sleep_changed, on_error=lambda m: self.host.log("error", m))),
        ]
        decky.logger.info(f"Started; settings in {self.config_path}")

    async def _unload(self):
        for task in self._tasks:
            task.cancel()
        if self.engine:
            await self.engine.stop()
        decky.logger.info("Unloaded; TV wake no longer blocked")

    async def _uninstall(self):
        # The settings (and any block record) go with the plugin; make sure
        # nothing is left in /etc either.
        cecd = system.Cecd(decky.DECKY_USER)
        cecd.remove_guard()
        cecd.set_address_override(False)
        cecd.resume()
        decky.logger.info("Uninstalled")

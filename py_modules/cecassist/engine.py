"""CEC Assist's decision-making.

Kept free of any system access so it can be tested in isolation. Everything
it needs from the machine (installing the D-Bus block, calling cecd, watching
input, saving) comes through the ``Host`` interface; everything that happens
to it arrives through the public ``on_…`` methods and user actions.
"""

from __future__ import annotations

import asyncio
from typing import Protocol

from .config import OVERRIDES, TOGGLES, normalize_config

# Ignore input this soon after the block starts: key-up events and devices
# re-appearing straight after a resume aren't a person sitting down.
BUTTON_GRACE_MS = 1_500
DEVICE_GRACE_MS = 8_000
STEAM_GRACE_MS = 1_500
# Gap between lifting the block and asking cecd to wake the TV.
WAKE_DELAY_MS = 300

# Activity kind -> the setting that allows it to end the block, and its grace.
ACTIVITY = {
    "button": ("releaseOnButton", BUTTON_GRACE_MS),
    "device": ("releaseOnNewDevice", DEVICE_GRACE_MS),
    "steam": ("releaseOnSteamInput", STEAM_GRACE_MS),
}

# What a wakeup source's category means when the user hasn't overridden it.
# "other" sources are ignored: on a Steam Machine some tick on every wake.
CATEGORY_DECISION = {"network": "remote", "input": "person", "other": "ignore"}


class Host(Protocol):
    async def install_guard(self) -> bool:
        """Blocks cecd's Wake() on D-Bus. True once it's in effect."""

    async def remove_guard(self) -> bool:
        """Removes the block. True once Wake() works again."""

    def guard_installed(self) -> bool: ...

    async def call_wake(self) -> tuple[bool, str]:
        """Calls cecd's Wake() (TV on + switch input). Returns (ok, message)."""

    async def user_wakes_tv(self) -> bool:
        """Steam's own "wake the TV" setting."""

    async def set_address_override(self, on: bool) -> bool:
        """Registers cecd as a recording device (on) or as SteamOS does (off)."""

    async def find_cecd(self) -> dict | None:
        """{"bus": "system"|"user", "pid": int|None}, or None if cecd isn't running."""

    async def pause_cecd(self) -> bool: ...

    async def resume_cecd(self) -> None: ...

    def start_watching(self) -> None:
        """Starts reporting input activity (see ``Engine.on_activity``)."""

    def stop_watching(self) -> None: ...

    async def hold_sleep(self) -> bool:
        """Takes a logind delay lock so ``on_prepare_sleep`` runs before sleep."""

    async def release_sleep(self) -> None: ...

    async def save_config(self, config: dict) -> None: ...

    def log(self, level: str, message: str) -> None: ...

    def notify(self, title: str, body: str) -> None: ...

    def changed(self, view: dict) -> None:
        """The panel's view changed."""

    def now(self) -> float:
        """Milliseconds since the epoch."""

    def boot_id(self) -> str: ...

    async def sleep(self, ms: float) -> None: ...


def diff_wake(before: dict, after: dict, overrides: dict) -> dict:
    """Works out what woke the machine from two wakeup-source snapshots.

    Snapshots map a source name to {"wakeupCount", "eventCount", "category"}.
    ``wakeupCount`` only moves for events that woke the system, so it's used
    when any moved; otherwise ``eventCount`` is the fallback.

    Returns {"kind": "remote"|"person"|"unknown", "counter", "sources": [...]}.
    """
    sources: list[dict] = []
    counter = None
    for field in ("wakeupCount", "eventCount"):
        for name in sorted(after):
            if name not in before:
                continue
            delta = after[name].get(field, 0) - before[name].get(field, 0)
            if delta > 0:
                category = after[name].get("category", "other")
                override = overrides.get(name, "")
                sources.append(
                    {
                        "name": name,
                        "delta": delta,
                        "category": category,
                        "override": override,
                        "decision": override or CATEGORY_DECISION.get(category, "person"),
                    }
                )
        if sources:
            counter = field
            break

    decisions = {s["decision"] for s in sources} - {"ignore"}
    if "person" in decisions:
        kind = "person"
    elif "remote" in decisions:
        kind = "remote"
    else:
        kind = "unknown"
    return {"kind": kind, "counter": counter, "sources": sources}


class Engine:
    def __init__(self, host: Host, config: dict):
        self.host = host
        self.config = normalize_config(config)
        # "idle": CEC works normally. "armed": blocked while going to sleep.
        # "blocking": a network wake; the TV wake stays blocked.
        self.state = "idle"
        self.reason = ""
        self.since: float | None = None
        self.snapshot: dict = {}
        self.last_wake: dict | None = None
        self.last_release: dict | None = None
        self.cecd: dict | None = None
        self.sleep_hook = False
        self.paused = False
        # What keeps the block in place: "network" and/or "stream".
        self.causes: set[str] = set()
        # The device Steam is streaming to, or "".
        self.streaming = ""
        self._stream_reported = False
        self._ignored_steam_input = False
        self.warnings: dict[str, str] = {}
        self._lock = asyncio.Lock()

    # ---------------------------------------------------------------- inputs

    async def start(self) -> None:
        """Called once the plugin loads."""
        await self._run(self._start)

    def note_snapshot(self, snapshot: dict) -> None:
        """The latest wakeup counters, taken while awake."""
        if self.state != "armed":
            self.snapshot = snapshot

    async def on_prepare_sleep(self, snapshot: dict) -> None:
        """The machine is about to sleep."""
        await self._run(lambda: self._prepare_sleep(snapshot))

    async def on_resume(self, snapshot: dict, slept_s: float) -> None:
        """The machine woke up. `snapshot` is the wakeup counters right now."""
        await self._run(lambda: self._resume(snapshot, slept_s))

    async def on_stream(self, client: str) -> None:
        """Steam reported the stream state: the client's name, or "" when none."""
        await self._run(lambda: self._stream(client if isinstance(client, str) else ""))

    async def on_activity(self, kind: str, detail: str) -> None:
        """Someone used an input ("button", "device" or "steam")."""
        await self._run(lambda: self._activity(kind, detail))

    # --------------------------------------------------------- user actions

    async def set_setting(self, key: str, value) -> None:
        await self._run(lambda: self._set_setting(key, value))

    async def set_override(self, name: str, mode: str) -> None:
        await self._run(lambda: self._set_override(name, mode))

    async def release_now(self) -> None:
        await self._run(lambda: self._unblock("turned on from the panel", wake_tv=True))

    async def simulate_network_wake(self) -> None:
        async def go():
            if self.config["enabled"]:
                await self._block("Simulated network wake", "network")

        await self._run(go)

    async def wake_tv_now(self) -> dict:
        result = {}

        async def go():
            if self.state == "blocking":
                await self._unblock("turned on from the panel", wake_tv=True)
                result.update(ok=self.state == "idle", message="TV turned on")
            else:
                ok, message = await self.host.call_wake()
                result.update(ok=ok, message=message)

        await self._run(go)
        return result

    async def test_guard(self) -> dict:
        """Calls Wake() with the block in place; it should be refused."""
        result = {"blocked": False, "message": "Test didn't run"}

        async def go():
            self.cecd = await self.host.find_cecd()
            if not self.cecd:
                self._warn("cecd-missing", CECD_MISSING)
                result.update(message="cecd isn't running")
                return
            self._clear("cecd-missing")
            temporary = not self.host.guard_installed()
            if temporary and not await self.host.install_guard():
                self._warn("guard-failed", GUARD_FAILED)
                result.update(message="Couldn't install the block")
                return
            ok, message = await self.host.call_wake()
            if temporary and not await self.host.remove_guard():
                # Never leave the TV wake blocked by a test.
                self._warn("release-failed", RELEASE_FAILED)
                self.host.log("error", "Guard test: couldn't remove the block")
            blocked = not ok and "denied" in message.lower()
            result.update(blocked=blocked, message=message or ("Wake() went through" if ok else "No reply"))
            if blocked:
                self._clear("guard-ineffective")
                self.host.log("info", f"Guard test passed: {message}")
            else:
                self._warn("guard-ineffective", GUARD_INEFFECTIVE)
                self.host.log("warning", f"Guard test failed: ok={ok} {message}")

        await self._run(go)
        return result

    async def stop(self) -> None:
        """The plugin is unloading: never leave the TV wake blocked behind us.

        The block record is kept, so a newer version installed mid-block
        picks it up again (same boot only).
        """

        async def go():
            self.host.stop_watching()
            await self.host.resume_cecd()
            self.paused = False
            if self.host.guard_installed():
                await self.host.remove_guard()
            if self.sleep_hook:
                await self.host.release_sleep()
                self.sleep_hook = False
            self.state = "idle"

        await self._run(go)

    # ------------------------------------------------------------- outputs

    def view(self) -> dict:
        return {
            "state": self.state,
            "reason": self.reason,
            "since": self.since,
            "config": dict(self.config, sourceOverrides=dict(self.config["sourceOverrides"])),
            "lastWake": self.last_wake,
            "lastRelease": self.last_release,
            "cecd": self.cecd,
            "guardInstalled": self.host.guard_installed(),
            "sleepHook": self.sleep_hook,
            "streaming": self.streaming,
            "causes": sorted(self.causes),
            "warnings": [{"kind": k, "message": m} for k, m in self.warnings.items()],
        }

    # ------------------------------------------------------------ internals

    async def _run(self, fn) -> None:
        # One event at a time, in order, so a quick sleep/wake/input can never
        # interleave. Nothing may escape, or later events would be lost.
        async with self._lock:
            try:
                await fn()
            except Exception as exc:  # noqa: BLE001
                self.host.log("error", f"Unexpected error: {exc!r}")
            try:
                self.host.changed(self.view())
            except Exception as exc:  # noqa: BLE001
                self.host.log("error", f"Panel update failed: {exc!r}")

    async def _save(self) -> None:
        try:
            await self.host.save_config(normalize_config(self.config))
        except Exception as exc:  # noqa: BLE001
            self.host.log("error", f"Couldn't save settings: {exc!r}")

    def _warn(self, kind: str, message: str) -> None:
        self.warnings[kind] = message

    def _clear(self, kind: str) -> None:
        self.warnings.pop(kind, None)

    async def check_cecd(self) -> None:
        """Looks for cecd again if it was missing, e.g. when the plugin starts before it at boot."""
        await self._run(self._check_cecd)

    async def _check_cecd(self) -> None:
        if self.cecd:
            return
        self.cecd = await self.host.find_cecd()
        if not self.cecd:
            return
        self._clear("cecd-missing")
        self.host.log("info", f"cecd appeared on the {self.cecd['bus']} bus (pid {self.cecd.get('pid')})")
        if self.state == "idle" and "release-failed" in self.warnings:
            if not self.host.guard_installed() or await self.host.remove_guard():
                self._clear("release-failed")
        await self._update_address()

    async def _start(self) -> None:
        self.cecd = await self.host.find_cecd()
        if self.cecd:
            self.host.log("info", f"cecd found on the {self.cecd['bus']} bus (pid {self.cecd.get('pid')})")
        else:
            self._warn("cecd-missing", CECD_MISSING)
            self.host.log("warning", "cecd not found on D-Bus yet; checking again every few seconds")

        block = self.config["block"]
        wanted = {"network": self.config["enabled"], "stream": self.config["streamGuard"]}
        causes = [c for c in block["causes"] if wanted[c]] if block else []
        if block and block["bootId"] == self.host.boot_id() and causes:
            self.host.log("info", f"Still blocking after a restart ({block['reason']})")
            for cause in causes:
                await self._block(block["reason"], cause, since=block["since"])
        else:
            if block:
                self.config["block"] = None
                await self._save()
            # A block or a paused cecd left behind by a crash or a reboot.
            await self.host.resume_cecd()
            if self.host.guard_installed() and not await self.host.remove_guard():
                self._warn("release-failed", RELEASE_FAILED)
        await self._update_sleep_hook()
        await self._update_address()

    async def _update_address(self) -> None:
        if await self.host.set_address_override(self.config["keepAddress4Free"]):
            self._clear("address-failed")
        else:
            self._warn("address-failed", ADDRESS_FAILED)
            self.host.log("warning", "Couldn't change cecd's CEC address type")

    async def _prepare_sleep(self, snapshot: dict) -> None:
        self.snapshot = snapshot
        if self.state == "blocking":
            # Stay blocked through the sleep; the wake decides what's next.
            self.host.stop_watching()
        elif self.config["enabled"]:
            if await self.host.install_guard():
                self.state = "armed"
                self.reason = "Going to sleep"
                self._clear("guard-failed")
            else:
                self._warn("guard-failed", GUARD_FAILED)
        if self.sleep_hook:
            await self.host.release_sleep()  # let the sleep go ahead
            self.sleep_hook = False

    async def _resume(self, snapshot: dict, slept_s: float) -> None:
        report = diff_wake(self.snapshot, snapshot, self.config["sourceOverrides"])
        report.update(time=self.host.now(), sleptS=round(slept_s, 1))
        self.snapshot = snapshot
        self.last_wake = report
        names = ", ".join(f"{s['name']} ({s['decision']})" for s in report["sources"]) or "no counter moved"
        self.host.log("info", f"Woke after {report['sleptS']}s: {report['kind']} [{names}]")

        remote = report["kind"] == "remote" or (report["kind"] == "unknown" and self.config["unknownWakeBlocks"])
        if self.config["enabled"] and remote:
            await self._block("Woken over the network", "network")
        else:
            # Lift the block straight away. While it was in place cecd skipped
            # its own TV wake on resume, so do that wake for it, if Steam's
            # setting says to wake the TV.
            guarded = self.state in ("armed", "blocking")
            wake_tv = guarded and await self.host.user_wakes_tv()
            await self._unblock(WOKEN_BY[report["kind"]], wake_tv=wake_tv)
        await self._update_sleep_hook()

    async def _stream(self, client: str) -> None:
        first, self._stream_reported = not self._stream_reported, True
        if client == self.streaming and not first:
            return
        previous, self.streaming = self.streaming, client
        if client:
            self._ignored_steam_input = False
            self.host.log("info", f"Streaming to {client}")
            if self.config["streamGuard"]:
                await self._block(f"Streaming to {client}", "stream")
        else:
            if previous:
                self.host.log("info", f"Stream to {previous} ended")
            # Also clears a stream block picked up again after a restart, if
            # the stream ended while the plugin wasn't running.
            await self._drop_cause("stream", f"stream to {previous or 'a device'} ended")

    async def _drop_cause(self, cause: str, reason: str) -> None:
        """Stops `cause` keeping the block in place, never waking the TV."""
        if self.state == "blocking" and not self.causes:
            # A block whose removal failed earlier: try again.
            await self._unblock(reason, wake_tv=False)
            return
        if self.state != "blocking" or cause not in self.causes:
            return
        self.causes.discard(cause)
        if self.causes:
            if self.config["block"]:
                self.config["block"]["causes"] = sorted(self.causes)
                await self._save()
        else:
            await self._unblock(reason, wake_tv=False)

    async def _activity(self, kind: str, detail: str) -> None:
        if self.state != "blocking" or kind not in ACTIVITY:
            return
        if kind == "steam" and self.streaming:
            # Steam reports a streamed controller (Steam Link, Remote Play)
            # just like a real one, so while a stream runs it's not a sign
            # that someone is at the TV.
            if not self._ignored_steam_input:
                self._ignored_steam_input = True
                self.host.log("info", f"Ignoring {detail} while streaming to {self.streaming}")
            return
        setting, grace = ACTIVITY[kind]
        if not self.config[setting]:
            return
        if self.since is not None and self.host.now() - self.since < grace:
            return
        await self._unblock(detail, wake_tv=True)

    async def _set_setting(self, key: str, value) -> None:
        if key not in TOGGLES or not isinstance(value, bool):
            self.host.log("warning", f"Ignoring invalid setting {key!r}={value!r}")
            return
        self.config[key] = value
        await self._save()
        self.host.log("info", f"{key}: {value}")
        if key == "enabled" and not value:
            if self.state == "armed":
                await self._unblock("turned off", wake_tv=False)
            else:
                await self._drop_cause("network", "wake guard turned off")
        if key == "streamGuard":
            if value and self.streaming:
                await self._block(f"Streaming to {self.streaming}", "stream")
            elif not value:
                await self._drop_cause("stream", "stream guard turned off")
        if key == "pauseCecd" and self.state == "blocking":
            if value and not self.paused:
                self.paused = await self.host.pause_cecd()
            elif not value and self.paused:
                await self.host.resume_cecd()
                self.paused = False
        if key == "enabled":
            await self._update_sleep_hook()
        if key == "keepAddress4Free":
            await self._update_address()

    async def _set_override(self, name: str, mode: str) -> None:
        if not isinstance(name, str) or not name:
            return
        if mode in OVERRIDES:
            self.config["sourceOverrides"][name] = mode
        elif mode == "":
            self.config["sourceOverrides"].pop(name, None)
        else:
            self.host.log("warning", f"Ignoring invalid override {mode!r} for {name}")
            return
        await self._save()
        if self.last_wake:
            # Show the effect on the last wake straight away.
            for s in self.last_wake["sources"]:
                if s["name"] == name:
                    s["override"] = mode
                    s["decision"] = mode or CATEGORY_DECISION.get(s["category"], "person")

    async def _block(self, reason: str, cause: str, since: float | None = None) -> None:
        joining = self.state == "blocking"
        if since is None:
            # A different cause joining an existing block keeps its start time;
            # the same cause again (another network wake) starts it afresh.
            keep = joining and cause not in self.causes and self.since is not None
            since = self.since if keep else self.host.now()
        causes = sorted(self.causes | {cause}) if joining else [cause]
        # Record the block BEFORE changing anything, so a restart mid-way
        # knows to pick it up (or clean it up after a reboot).
        self.config["block"] = {"since": since, "bootId": self.host.boot_id(), "reason": reason, "causes": causes}
        await self._save()
        # A block already in place still counts, even if re-installing failed
        # (cecd gone, say): reporting idle would hide it.
        if not await self.host.install_guard() and not self.host.guard_installed():
            self._warn("guard-failed", GUARD_FAILED)
            self.host.log("error", f"{reason}; couldn't block the TV wake")
            self.host.notify("CEC Assist", "Couldn't keep the TV from waking")
            self.config["block"] = None
            await self._save()
            self.state, self.reason, self.since = "idle", "", None
            return
        self._clear("guard-failed")
        if self.config["pauseCecd"] and not self.paused:
            self.paused = await self.host.pause_cecd()
        self.host.start_watching()
        was = self.state
        self.causes = set(causes)
        self.state, self.reason, self.since = "blocking", reason, since
        if was != "blocking":
            self.host.log("info", f"{reason}; blocking the TV wake")
            self.host.notify("CEC Assist", NOTICES[cause])

    async def _unblock(self, reason: str, wake_tv: bool) -> None:
        was = self.state
        self.host.stop_watching()
        if self.paused:
            await self.host.resume_cecd()
            self.paused = False
        if self.host.guard_installed() and not await self.host.remove_guard():
            # Keep the record so it's retried on the next wake, the next
            # start, or the Restore button.
            self._warn("release-failed", RELEASE_FAILED)
            self.host.log("error", f"{reason}; couldn't remove the block")
            self.host.notify("CEC Assist", "Couldn't let the TV wake again")
            self.state = "blocking"
            self.reason = "Couldn't let the TV wake again"
            return
        self._clear("release-failed")
        self.causes = set()
        self.state, self.reason, self.since = "idle", "", None
        if self.config["block"]:
            self.config["block"] = None
            await self._save()
        if was == "blocking":
            self.last_release = {"why": reason, "time": self.host.now()}
            self.host.log("info", f"HDMI-CEC restored: {reason}")
        if wake_tv:
            await self.host.sleep(WAKE_DELAY_MS)
            ok, message = await self.host.call_wake()
            self.host.log("info" if ok else "warning", f"Wake TV: {'ok' if ok else 'failed'} {message}".strip())
            if was == "blocking" or not ok:
                self.host.notify("CEC Assist", "TV turned on" if ok else "Couldn't turn the TV on")

    async def _update_sleep_hook(self) -> None:
        want = self.config["enabled"]
        if want and not self.sleep_hook:
            self.sleep_hook = await self.host.hold_sleep()
            if self.sleep_hook:
                self._clear("no-sleep-hook")
            else:
                self._warn("no-sleep-hook", NO_SLEEP_HOOK)
        elif not want:
            self._clear("no-sleep-hook")
            if self.sleep_hook:
                await self.host.release_sleep()
                self.sleep_hook = False


NOTICES = {"network": "Left the TV alone: woken over the network", "stream": "Left the TV alone while streaming"}
WOKEN_BY = {"remote": "woken over the network", "person": "woken by a person", "unknown": "woken by something unknown"}
CECD_MISSING = "HDMI-CEC seems to be off, so there's nothing to do. Check that it's on in Steam's settings."
GUARD_FAILED = "Couldn't keep the TV from waking. It may turn on after network wakes and while streaming."
GUARD_INEFFECTIVE = "The self-test failed, so the TV may still wake. A SteamOS update may have changed something."
RELEASE_FAILED = "The TV can't be woken right now. Press Turn the TV on to try again."
ADDRESS_FAILED = "Couldn't stop interfering with other players. An Apple TV's remote may stop switching the TV."
NO_SLEEP_HOOK = "Couldn't hook into sleep. Network wakes are still caught, just a moment later."

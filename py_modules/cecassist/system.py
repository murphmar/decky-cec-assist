"""The parts of CEC Assist that touch the machine.

None of what's used here is documented by Valve, so everything is defensive.
Each piece is small and used in one place, so a SteamOS change means a small
fix:

* wakeup counters in ``/sys/class/wakeup`` and the device tree in ``/sys``;
* cecd on D-Bus (``com.steampowered.CecDaemon1``) and a D-Bus policy file
  that blocks its ``Wake`` method;
* input devices in ``/dev/input``;
* logind's ``PrepareForSleep`` signal and a delay lock.

Programs are only ever run through ``run`` / ``spawn``, which refuse
anything outside ``ALLOWED_PROGRAMS``, and never through a shell.
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import pwd
import signal
import struct
import subprocess
import time

CEC_DEST = "com.steampowered.CecDaemon1"
CEC_PATH = "/com/steampowered/CecDaemon1/Daemon"
CEC_IFACE = "com.steampowered.CecDaemon1.Daemon1"

POLICY_FILENAME = "zz-cec-assist.conf"
POLICY_DIRS = {"system": "/etc/dbus-1/system.d", "user": "/etc/dbus-1/session.d"}

# A "mandatory" policy applies after every other rule, so this deny wins even
# for root (steamos-manager). The bus rejects a member rule that names neither
# an interface nor a path, so there are two rules: by interface, and by path
# for calls sent without an interface.
POLICY_XML = f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<!-- Added by the CEC Assist Decky plugin while it blocks the TV wake
     after a network (Wake-on-LAN) wake. It removes this file itself; deleting
     it by hand is safe. -->
<busconfig>
  <policy context="mandatory">
    <deny send_destination="{CEC_DEST}" send_interface="{CEC_IFACE}" send_member="Wake"/>
    <deny send_destination="{CEC_DEST}" send_path="{CEC_PATH}" send_member="Wake"/>
  </policy>
</busconfig>
"""

CEC_CONFIG_IFACE = "com.steampowered.CecDaemon1.Config1"
# cecd's drop-in config folder, under the home of the user it runs as. Files
# are read in name order, so "zz-" comes after steamos-manager's "99-".
CECD_CONFIG_PARTS = (".config", "cecd", "config.d")
CECD_OVERRIDE_NAME = "zz-cec-assist.toml"
CECD_OVERRIDE = """# Added by the CEC Assist Decky plugin while it leaves the TV alone after
# a network (Wake-on-LAN) wake. It removes this file itself; deleting it by
# hand is safe.
wake_tv = false
allow_standby = false
"""

# A second drop-in, kept for as long as "Keep address 4 free" is on: cecd
# registers as a recording device, which uses CEC address 1, so it can't take
# address 4 from an Apple TV or other player that's asleep.
CECD_ADDRESS_NAME = "zz-cec-assist-address.toml"

# Files written by this plugin's earlier name, CEC Wake Guard, removed at
# start-up so an upgrade leaves nothing behind.
LEGACY_POLICY_FILENAME = "zz-cec-wake-guard.conf"
LEGACY_CECD_NAMES = ("zz-cec-wake-guard.toml", "zz-cec-wake-guard-address.toml")
CECD_ADDRESS = """# Added by the CEC Assist Decky plugin ("Keep address 4 free"): register
# as a recording device (CEC address 1) instead of a playback device
# (address 4), so other players keep their address. Turn the setting off in
# the plugin, or delete this file, to go back to SteamOS's default.
logical_address = "record"
"""

# Every program CEC Assist may run. scripts/check_safety.py checks this list.
ALLOWED_PROGRAMS = ("busctl", "systemd-inhibit", "pgrep")

LOGIND_MATCH = (
    "type='signal',sender='org.freedesktop.login1',interface='org.freedesktop.login1.Manager',member='PrepareForSleep'"
)

# Input devices that never mean a person is using the machine.
IGNORED_INPUT_NAMES = (
    "power button",
    "sleep button",
    "lid switch",
    "video bus",
    "pc speaker",
    "hd-audio",
    "hda ",
    "motion sensors",
    "accelerometer",
    "gyro",
    "headphone",
)
# Virtual (uinput) devices are ignored, so Remote Play and Sunshine input
# doesn't count, except these: cecd's TV-remote device.
VIRTUAL_INPUT_ALLOWED = ("cec",)
IGNORED_KEYCODES = {116, 142, 143}  # KEY_POWER, KEY_SLEEP, KEY_WAKEUP
EV_KEY, EV_REL = 0x01, 0x02
INPUT_EVENT = struct.Struct("llHHi")  # struct input_event, 64-bit


# ---------------------------------------------------------------- programs


def clean_env(uid: int | None = None) -> dict:
    """The environment for programs we run.

    Decky is a PyInstaller bundle: don't leak its libraries into system tools.
    """
    env = dict(os.environ)
    original = env.pop("LD_LIBRARY_PATH_ORIG", None)
    if original:
        env["LD_LIBRARY_PATH"] = original
    else:
        env.pop("LD_LIBRARY_PATH", None)
    if uid:
        user = pwd.getpwuid(uid)
        env.update(
            HOME=user.pw_dir,
            USER=user.pw_name,
            XDG_RUNTIME_DIR=f"/run/user/{uid}",
            DBUS_SESSION_BUS_ADDRESS=f"unix:path=/run/user/{uid}/bus",
        )
    return env


def _check_program(argv: list[str]) -> None:
    if not argv or argv[0] not in ALLOWED_PROGRAMS:
        raise PermissionError(f"not allowed to run {argv[:1]}")


def run(argv: list[str], uid: int | None = None, timeout: float = 6.0) -> subprocess.CompletedProcess:
    """Runs an allowed program (as `uid` if given) and returns its result."""
    _check_program(argv)
    kwargs = {}
    if uid:
        kwargs.update(user=uid, group=pwd.getpwuid(uid).pw_gid)
    try:
        return subprocess.run(argv, env=clean_env(uid), capture_output=True, text=True, timeout=timeout, **kwargs)
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(argv, 255, "", str(exc))


async def spawn(argv: list[str], stdout=None) -> asyncio.subprocess.Process:
    """Starts a long-running allowed program."""
    _check_program(argv)
    return await asyncio.create_subprocess_exec(
        *argv,
        env=clean_env(),
        stdin=asyncio.subprocess.DEVNULL,
        stdout=stdout if stdout is not None else asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )


# ---------------------------------------------------------------- sysfs


def _read(path: str, default: str = "") -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return default


def suspend_gap() -> float:
    """Seconds spent asleep since boot. CLOCK_BOOTTIME counts sleep, CLOCK_MONOTONIC doesn't."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) - time.clock_gettime(time.CLOCK_MONOTONIC)


def boot_id(root: str = "/") -> str:
    return _read(os.path.join(root, "proc/sys/kernel/random/boot_id")) or "unknown"


def _under(child: str, parent: str) -> bool:
    parent = parent.rstrip("/")
    return child == parent or child.startswith(parent + "/")


# Devices that only wake the machine when a person uses them, besides USB:
# the power button and HDMI-CEC (the TV or its remote).
PERSON_DEVICES = ("PNP0C0C", "LNXPWRBN", "cros-ec-cec", "cec")


def categorize(device: str, net_devices: list[str], usb_roots: list[str]) -> str:
    """ "network", "input" or "other" for the device behind a wakeup source.

    * "network": a network card that can wake the machine (Wake-on-LAN
      enabled), or a bridge whose devices include one and no USB controller.
      On AMD the PCIe port above the card is often what reports the wake.
    * "input": a USB controller or device (controllers, their dongles,
      Bluetooth), the power button, or HDMI-CEC.
    * "other": everything else. On a Steam Machine some of these, such as the
      Wi-Fi port and the i8042 keyboard controller (serio0), tick on every
      wake, whatever caused it, so they say nothing about the cause.
    """
    if not device:
        return "other"
    base = os.path.basename(device)
    if base.startswith(("pci0000", "LNXSYSTM", "LNXSYBUS")):
        return "other"  # contains everything, so says nothing
    has_net = any(_under(n, device) for n in net_devices)
    has_usb = any(_under(u, device) or _under(device, u) for u in usb_roots)
    if has_net and not has_usb:
        return "network"
    if has_usb and not has_net:
        return "input"
    if not has_net and any(part in device for part in PERSON_DEVICES):
        return "input"
    return "other"


def wake_enabled_net_devices(sys_root: str = "/sys") -> list[str]:
    """Device paths of physical network cards with Wake-on-LAN armed."""
    devices = []
    for n in glob.glob(os.path.join(sys_root, "class/net/*")):
        real = os.path.realpath(n)
        if "/devices/virtual/" in real:
            continue
        if _read(os.path.join(n, "device/power/wakeup")) != "enabled":
            continue  # can't wake the machine (e.g. Wi-Fi without WoWLAN)
        devices.append(os.path.dirname(os.path.dirname(real)))  # strip net/<name>
    return devices


def read_wakeup_sources(sys_root: str = "/sys") -> dict:
    """name -> {"wakeupCount", "eventCount", "category", "device"}."""
    net_devices = wake_enabled_net_devices(sys_root)
    usb_roots = [os.path.realpath(p) for p in glob.glob(os.path.join(sys_root, "bus/usb/devices/usb*"))]

    sources = {}
    for d in sorted(glob.glob(os.path.join(sys_root, "class/wakeup/wakeup*"))):
        try:
            wakeups = int(_read(f"{d}/wakeup_count", "0") or 0)
            events = int(_read(f"{d}/event_count", "0") or 0)
        except ValueError:
            continue
        device = ""
        if os.path.exists(f"{d}/device"):
            device = os.path.realpath(f"{d}/device")
            # An ACPI node points at the real device here.
            if os.path.exists(f"{device}/physical_node"):
                device = os.path.realpath(f"{device}/physical_node")
        name = _read(f"{d}/name") or os.path.basename(d)
        sources[name] = {
            "wakeupCount": wakeups,
            "eventCount": events,
            "category": categorize(device, net_devices, usb_roots),
            "device": os.path.relpath(device, sys_root) if device else "",
        }
    return sources


# ---------------------------------------------------------------- user files
#
# The plugin runs as root but writes one file in the user's home. Every step
# goes through directory file descriptors opened with O_NOFOLLOW, so a symlink
# anywhere on the way can't redirect the write elsewhere, and the file ends
# up owned by the user.

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def _open_user_dir(home: str, parts: tuple[str, ...], uid: int, gid: int, create: bool) -> int:
    fd = os.open(home, _DIR_FLAGS)
    try:
        for part in parts:
            try:
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                os.mkdir(part, 0o755, dir_fd=fd)
                os.chown(part, uid, gid, dir_fd=fd, follow_symlinks=False)
                child = os.open(part, _DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
    except BaseException:
        os.close(fd)
        raise
    return fd


def _write_user_file(home: str, parts: tuple[str, ...], name: str, content: str, uid: int, gid: int) -> None:
    """Atomically writes home/parts/name as the user's file, refusing symlinks."""
    dir_fd = _open_user_dir(home, parts, uid, gid, create=True)
    tmp = f".{name}.tmp"
    try:
        try:
            os.unlink(tmp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=dir_fd)
        try:
            os.write(fd, content.encode())
            os.fchown(fd, uid, gid)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, name, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    finally:
        os.close(dir_fd)


def _remove_user_file(home: str, parts: tuple[str, ...], name: str) -> None:
    try:
        dir_fd = _open_user_dir(home, parts, 0, 0, create=False)
    except FileNotFoundError:
        return
    try:
        os.unlink(name, dir_fd=dir_fd)
    except FileNotFoundError:
        pass
    finally:
        os.close(dir_fd)


# ---------------------------------------------------------------- cecd


class Cecd:
    """cecd on D-Bus, and the policy file that blocks its Wake() call."""

    def __init__(self, user: str, runner=run):
        self.user = user
        self.run = runner
        self.bus: str | None = None
        self.uid: int | None = None
        self.paused_pid: int | None = None

    def _busctl(self, bus: str, uid: int | None, *args: str) -> subprocess.CompletedProcess:
        flag = "--user" if bus == "user" else "--system"
        return self.run(["busctl", flag, "--no-pager", *args], uid=uid if bus == "user" else None)

    def _user_ids(self) -> list[int]:
        ids = []
        try:
            ids.append(pwd.getpwnam(self.user).pw_uid)
        except KeyError:
            pass
        for d in sorted(glob.glob("/run/user/*")):
            try:
                uid = int(os.path.basename(d))
            except ValueError:
                continue
            if uid and uid not in ids:
                ids.append(uid)
        return ids

    def find(self) -> dict | None:
        if self._busctl("system", None, "status", CEC_DEST).returncode == 0:
            self.bus, self.uid = "system", None
        else:
            self.bus = None
            for uid in self._user_ids():
                if os.path.exists(f"/run/user/{uid}/bus") and (
                    self._busctl("user", uid, "status", CEC_DEST).returncode == 0
                ):
                    self.bus, self.uid = "user", uid
                    break
        return {"bus": self.bus, "pid": self.pid()} if self.bus else None

    def pid(self) -> int | None:
        result = self.run(["pgrep", "-x", "cecd"])
        try:
            return int(result.stdout.split()[0])
        except (IndexError, ValueError):
            return None

    # -- cecd's own config ------------------------------------------------
    #
    # cecd (a user service on SteamOS 3.10) also wakes the TV by itself after
    # a resume (wake_tv), and puts the machine to sleep when the TV doesn't
    # answer (allow_standby). A drop-in that sorts after steamos-manager's
    # 99-steamos-manager.toml turns both off while the block is in place.

    def _owner(self) -> tuple[str, int, int] | None:
        try:
            user = pwd.getpwuid(self.uid) if self.uid else pwd.getpwnam(self.user)
        except KeyError:
            return None
        return user.pw_dir, user.pw_uid, user.pw_gid

    def _config_dir(self) -> str | None:
        owner = self._owner()
        return os.path.join(owner[0], *CECD_CONFIG_PARTS) if owner else None

    def override_installed(self) -> bool:
        directory = self._config_dir()
        return bool(directory) and os.path.lexists(os.path.join(directory, CECD_OVERRIDE_NAME))

    def wakes_tv(self) -> bool:
        """Steam's "wake TV" setting, as written to cecd's config (last file wins)."""
        directory = self._config_dir()
        value = True
        if not directory:
            return value
        try:
            names = sorted(n for n in os.listdir(directory) if n.endswith(".toml") and n != CECD_OVERRIDE_NAME)
        except OSError:
            return value
        for name in names:
            for line in _read(os.path.join(directory, name)).splitlines():
                key, _, raw = line.partition("=")
                if key.strip() == "wake_tv" and raw.strip() in ("true", "false"):
                    value = raw.strip() == "true"
        return value

    def _reload_cecd(self) -> bool:
        if not self.bus and not self.find():
            # Not running (yet): it reads its config when it starts.
            return True
        return self._busctl(self.bus, self.uid, "call", CEC_DEST, CEC_PATH, CEC_CONFIG_IFACE, "Reload").returncode == 0

    def install_override(self) -> bool:
        owner = self._owner()
        if not owner:
            return False
        home, uid, gid = owner
        try:
            _write_user_file(home, CECD_CONFIG_PARTS, CECD_OVERRIDE_NAME, CECD_OVERRIDE, uid, gid)
        except OSError:
            return False
        return self._reload_cecd()

    def remove_override(self) -> bool:
        owner = self._owner()
        if not owner or not self.override_installed():
            return True
        try:
            _remove_user_file(owner[0], CECD_CONFIG_PARTS, CECD_OVERRIDE_NAME)
        except OSError:
            return False
        return self._reload_cecd()

    # -- keeping address 4 free -----------------------------------------------

    def address_override_installed(self) -> bool:
        directory = self._config_dir()
        return bool(directory) and os.path.lexists(os.path.join(directory, CECD_ADDRESS_NAME))

    def set_address_override(self, on: bool) -> bool:
        """Adds or removes the recording-device drop-in, reloading cecd only if that changed anything."""
        owner = self._owner()
        if not owner:
            return not on
        if on == self.address_override_installed():
            return True
        home, uid, gid = owner
        try:
            if on:
                _write_user_file(home, CECD_CONFIG_PARTS, CECD_ADDRESS_NAME, CECD_ADDRESS, uid, gid)
            else:
                _remove_user_file(home, CECD_CONFIG_PARTS, CECD_ADDRESS_NAME)
        except OSError:
            return False
        return self._reload_cecd()

    # -- the D-Bus block --------------------------------------------------

    def guard_installed(self) -> bool:
        policy = any(os.path.exists(os.path.join(d, POLICY_FILENAME)) for d in POLICY_DIRS.values())
        return policy or self.override_installed()

    def _reload(self, bus: str) -> bool:
        result = self._busctl(
            bus,
            self.uid,
            "call",
            "org.freedesktop.DBus",
            "/org/freedesktop/DBus",
            "org.freedesktop.DBus",
            "ReloadConfig",
        )
        return result.returncode == 0

    def install_guard(self) -> bool:
        """Blocks steamos-manager's Wake() and cecd's own TV wake. True if both are in place."""
        if not self.bus and not self.find():
            return False
        path = os.path.join(POLICY_DIRS[self.bus], POLICY_FILENAME)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(POLICY_XML)
            os.replace(tmp, path)
        except OSError:
            return False
        if not self._reload(self.bus):
            return False
        # cecd as a user service reads its config from the user's home.
        return self.install_override() if self.bus == "user" else True

    def remove_legacy(self) -> bool:
        """Removes files left by CEC Wake Guard, this plugin's earlier name.

        Run after the plugin's own files are in place, so cecd never reloads
        without the recording-device setting (and briefly takes address 4).
        """
        ok = True
        for bus, directory in POLICY_DIRS.items():
            path = os.path.join(directory, LEGACY_POLICY_FILENAME)
            if not os.path.exists(path):
                continue
            try:
                os.remove(path)
            except OSError:
                ok = False
                continue
            if bus == "user" and self.uid is None:
                self.find()
            ok = self._reload(bus) and ok
        owner = self._owner()
        directory = self._config_dir()
        if owner and directory:
            removed = False
            for name in LEGACY_CECD_NAMES:
                if not os.path.lexists(os.path.join(directory, name)):
                    continue
                try:
                    _remove_user_file(owner[0], CECD_CONFIG_PARTS, name)
                    removed = True
                except OSError:
                    ok = False
            if removed:
                ok = self._reload_cecd() and ok
        return ok

    def remove_guard(self) -> bool:
        ok = self.remove_override()
        for bus, directory in POLICY_DIRS.items():
            path = os.path.join(directory, POLICY_FILENAME)
            if not os.path.exists(path):
                continue
            try:
                os.remove(path)
            except OSError:
                ok = False
                continue
            if bus == "user" and self.uid is None:
                self.find()
            ok = self._reload(bus) and ok
        return ok

    def wake(self) -> tuple[bool, str]:
        if not self.bus and not self.find():
            return False, "cecd isn't running"
        result = self._busctl(self.bus, self.uid, "call", CEC_DEST, CEC_PATH, CEC_IFACE, "Wake")
        if result.returncode != 0:
            self.bus = None  # look again next time
        return result.returncode == 0, (result.stderr or result.stdout).strip()

    def pause(self) -> bool:
        pid = self.pid()
        if not pid:
            return False
        try:
            os.kill(pid, signal.SIGSTOP)
        except OSError:
            return False
        self.paused_pid = pid
        return True

    def resume(self) -> None:
        for pid in {p for p in (self.paused_pid, self.pid()) if p}:
            try:
                os.kill(pid, signal.SIGCONT)
            except OSError:
                pass
        self.paused_pid = None


# ---------------------------------------------------------------- input


def is_person_input(name: str, virtual: bool, has_input: bool) -> bool:
    """Whether input from this device means someone is at the machine."""
    lower = name.lower()
    if not has_input or any(part in lower for part in IGNORED_INPUT_NAMES):
        return False
    if virtual:
        return any(part in lower for part in VIRTUAL_INPUT_ALLOWED)
    return True


def describe_input(event_path: str, sys_root: str = "/sys") -> tuple[str, bool, bool]:
    """(name, virtual, has keys or relative axes) for /dev/input/eventN."""
    base = os.path.join(sys_root, "class/input", os.path.basename(event_path), "device")
    name = _read(f"{base}/name")
    virtual = "/devices/virtual/" in os.path.realpath(base)
    keys = _read(f"{base}/capabilities/key", "0").replace(" ", "").strip("0")
    rel = _read(f"{base}/capabilities/rel", "0").replace(" ", "").strip("0")
    return name, virtual, bool(keys or rel)


def person_pressed(data: bytes) -> bool:
    """Whether raw input events contain a key press or mouse movement."""
    for offset in range(0, len(data) - INPUT_EVENT.size + 1, INPUT_EVENT.size):
        _, _, kind, code, value = INPUT_EVENT.unpack_from(data, offset)
        if kind == EV_KEY and value == 1 and code not in IGNORED_KEYCODES:
            return True
        if kind == EV_REL and value != 0:
            return True
    return False


class InputWatcher:
    """Reports ("button", name) on a press and ("device", name) when a device appears."""

    def __init__(self, on_activity, dev_root: str = "/dev/input", sys_root: str = "/sys"):
        self.on_activity = on_activity
        self.dev_root = dev_root
        self.sys_root = sys_root
        self.fds: dict[str, int] = {}
        self.known: set[str] = set()
        self.task: asyncio.Task | None = None

    def _devices(self) -> set[str]:
        return set(glob.glob(os.path.join(self.dev_root, "event*")))

    def _open(self, path: str) -> None:
        if path in self.fds:
            return
        name, virtual, has_input = describe_input(path, self.sys_root)
        if not is_person_input(name, virtual, has_input):
            return
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except OSError:
            return
        self.fds[path] = fd
        asyncio.get_running_loop().add_reader(fd, self._readable, path, fd, name)

    def _close(self, path: str) -> None:
        fd = self.fds.pop(path, None)
        if fd is None:
            return
        try:
            asyncio.get_running_loop().remove_reader(fd)
        finally:
            os.close(fd)

    def _readable(self, path: str, fd: int, name: str) -> None:
        try:
            data = os.read(fd, INPUT_EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            data = b""
        if not data:
            self._close(path)
            return
        if person_pressed(data):
            self.on_activity("button", f"button on {name}")

    async def _hotplug(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            current = self._devices()
            for gone in set(self.fds) - current:
                self._close(gone)
            for new in sorted(current - self.known):
                self.known.add(new)
                name, virtual, has_input = describe_input(new, self.sys_root)
                if is_person_input(name, virtual, has_input):
                    self._open(new)
                    if not virtual:
                        self.on_activity("device", f"{name} connected")

    def start(self) -> None:
        self.stop()
        self.known = self._devices()
        for path in sorted(self.known):
            self._open(path)
        self.task = asyncio.get_running_loop().create_task(self._hotplug())

    def stop(self) -> None:
        if self.task:
            self.task.cancel()
            self.task = None
        for path in list(self.fds):
            self._close(path)


# ---------------------------------------------------------------- logind


def parse_prepare_for_sleep(line: bytes | str) -> bool | None:
    """True/False from a `busctl monitor --json=short` PrepareForSleep line, else None."""
    try:
        message = json.loads(line)
    except ValueError:
        return None
    if not isinstance(message, dict) or message.get("member") != "PrepareForSleep":
        return None
    data = (message.get("payload") or {}).get("data")
    if isinstance(data, list) and data and isinstance(data[0], bool):
        return data[0]
    return None


INHIBIT_WHO = "CEC Assist"
LEGACY_INHIBIT_WHO = "CEC Wake Guard"


class SleepHook:
    """A logind delay lock, so the plugin gets to act before the machine sleeps.

    The lock is held by systemd-inhibit for as long as its command runs. The
    command is ``tail --pid=<this process>``, so the lock goes away with the
    plugin even if it's killed without unloading (as can happen when Decky
    replaces it). Otherwise every later sleep would wait for logind's timeout.
    """

    def __init__(self, runner=run):
        self.process: asyncio.subprocess.Process | None = None
        self.run = runner
        self.cleaned = False

    @property
    def held(self) -> bool:
        return self.process is not None and self.process.returncode is None

    def remove_stale(self) -> int:
        """Ends locks left behind by earlier runs of the plugin. Returns how many."""
        mine = self.process.pid if self.process else None
        result = self.run(["pgrep", "-f", f"^systemd-inhibit .*--who=({INHIBIT_WHO}|{LEGACY_INHIBIT_WHO}) "])
        ended = 0
        for word in result.stdout.split():
            try:
                pid = int(word)
            except ValueError:
                continue
            if pid in (mine, os.getpid()):
                continue
            try:
                os.kill(pid, signal.SIGTERM)
                ended += 1
            except OSError:
                pass
        return ended

    async def hold(self) -> bool:
        if self.held:
            return True
        if not self.cleaned:
            self.cleaned = True
            self.remove_stale()
        try:
            self.process = await spawn(
                [
                    "systemd-inhibit",
                    "--what=sleep",
                    "--mode=delay",
                    f"--who={INHIBIT_WHO}",
                    "--why=Block the TV wake if a network wakes the machine",
                    "tail",
                    f"--pid={os.getpid()}",
                    "-f",
                    "/dev/null",
                ]
            )
        except (OSError, PermissionError):
            self.process = None
            return False
        await asyncio.sleep(0.2)
        return self.held

    async def release(self) -> None:
        process, self.process = self.process, None
        if process and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 2)
            except asyncio.TimeoutError:
                process.kill()


async def watch_sleep(on_change, on_error=lambda message: None) -> None:
    """Calls `on_change(True)` before sleep and `on_change(False)` after waking."""
    while True:
        process = None
        try:
            process = await spawn(
                ["busctl", "--system", "monitor", "--json=short", f"--match={LOGIND_MATCH}"],
                stdout=asyncio.subprocess.PIPE,
            )
            async for line in process.stdout:
                going = parse_prepare_for_sleep(line)
                if going is not None:
                    await on_change(going)
        except asyncio.CancelledError:
            if process and process.returncode is None:
                process.terminate()
            raise
        except Exception as exc:  # noqa: BLE001 - keep watching whatever happens
            on_error(f"Sleep watcher error: {exc!r}")
        await asyncio.sleep(5)

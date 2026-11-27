"""The machine-facing parts, against a pretend /sys, /dev/input and D-Bus."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cecassist import system

# ---- a pretend /sys ----------------------------------------------------------

PCI = "devices/pci0000:00"
NIC = f"{PCI}/0000:00:02.1/0000:02:00.0"  # network card behind a PCIe port
XHCI = f"{PCI}/0000:00:08.1/0000:05:00.3"  # USB controller


def _write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


WIFI = f"{PCI}/0000:00:02.2/0000:06:00.0"  # Wi-Fi card without WoWLAN


def make_sys(root, sources):
    """sources: list of (name, device path relative to root or "", wakeup, events)."""
    os.makedirs(os.path.join(root, NIC, "net", "enp2s0"))
    os.makedirs(os.path.join(root, "class", "net"))
    _write(os.path.join(root, NIC, "power", "wakeup"), "enabled\n")
    os.symlink(os.path.join(root, NIC), os.path.join(root, NIC, "net", "enp2s0", "device"))
    os.symlink(os.path.join(root, NIC, "net", "enp2s0"), os.path.join(root, "class", "net", "enp2s0"))
    os.makedirs(os.path.join(root, WIFI, "net", "wlan0"))
    _write(os.path.join(root, WIFI, "power", "wakeup"), "disabled\n")
    os.symlink(os.path.join(root, WIFI), os.path.join(root, WIFI, "net", "wlan0", "device"))
    os.symlink(os.path.join(root, WIFI, "net", "wlan0"), os.path.join(root, "class", "net", "wlan0"))
    os.makedirs(os.path.join(root, "devices", "virtual", "net", "lo"))
    os.symlink(os.path.join(root, "devices", "virtual", "net", "lo"), os.path.join(root, "class", "net", "lo"))
    os.makedirs(os.path.join(root, XHCI, "usb1"))
    os.makedirs(os.path.join(root, "bus", "usb", "devices"))
    os.symlink(os.path.join(root, XHCI, "usb1"), os.path.join(root, "bus", "usb", "devices", "usb1"))
    for i, (name, device, wakeups, events) in enumerate(sources):
        d = os.path.join(root, "class", "wakeup", f"wakeup{i}")
        _write(f"{d}/name", name + "\n")
        _write(f"{d}/wakeup_count", f"{wakeups}\n")
        _write(f"{d}/event_count", f"{events}\n")
        if device:
            os.makedirs(os.path.join(root, device), exist_ok=True)
            os.symlink(os.path.join(root, device), f"{d}/device")


def test_categorize():
    root = "/sys"
    nets = [f"{root}/{NIC}"]
    usbs = [f"{root}/{XHCI}/usb1"]
    assert system.categorize(f"{root}/{NIC}", nets, usbs) == "network"
    assert system.categorize(f"{root}/{PCI}/0000:00:02.1", nets, usbs) == "network"  # the port above it
    assert system.categorize(f"{root}/{XHCI}", nets, usbs) == "input"
    assert system.categorize(f"{root}/{XHCI}/usb1/1-3", nets, usbs) == "input"  # a USB device
    assert system.categorize(f"{root}/devices/platform/PNP0C0C:00", nets, usbs) == "input"  # power button
    cec = f"{root}/{PCI}/0000:00:14.3/PNP0C09:00/GOOG0004:00/cros-ec-dev.1.auto/cros-ec-cec.2.auto"
    assert system.categorize(cec, nets, usbs) == "input"
    assert system.categorize(f"{root}/devices/platform/i8042/serio0", nets, usbs) == "other"
    assert system.categorize(f"{root}/{PCI}/0000:00:02.2", nets, usbs) == "other"  # Wi-Fi port, no WoL
    assert system.categorize(f"{root}/{PCI}", nets, usbs) == "other"  # contains everything
    assert system.categorize(f"{root}/devices/LNXSYSTM:00", nets, usbs) == "other"
    assert system.categorize("", nets, usbs) == "other"
    # A bridge with both a network card and USB under it can't be told apart.
    mixed = f"{root}/devices/platform"
    assert system.categorize(mixed, [f"{mixed}/a"], [f"{mixed}/b"]) == "other"


def test_read_wakeup_sources(tmp_path):
    root = str(tmp_path)
    make_sys(
        root,
        [
            ("0000:02:00.0", NIC, 1, 3),
            ("0000:00:02.1", f"{PCI}/0000:00:02.1", 0, 0),
            ("0000:05:00.3", XHCI, 4, 9),
            ("PNP0C0C:00", "devices/LNXSYSTM:00/LNXPWRBN:00", 2, 2),
            ("alarmtimer", "", 0, 0),
            ("0000:00:02.2", f"{PCI}/0000:00:02.2", 0, 16),
            ("serio0", "devices/platform/i8042/serio0", 0, 10),
        ],
    )
    assert system.wake_enabled_net_devices(root) == [os.path.join(root, NIC)]
    s = system.read_wakeup_sources(root)
    assert s["0000:00:02.2"]["category"] == "other"  # Wi-Fi can't wake it
    assert s["serio0"]["category"] == "other"
    assert s["0000:02:00.0"] == {"wakeupCount": 1, "eventCount": 3, "category": "network", "device": NIC}
    assert s["0000:00:02.1"]["category"] == "network"
    assert s["0000:05:00.3"]["category"] == "input"
    assert s["PNP0C0C:00"]["category"] == "input"
    assert s["alarmtimer"] == {"wakeupCount": 0, "eventCount": 0, "category": "other", "device": ""}


def test_read_wakeup_sources_follows_acpi_nodes_and_skips_junk(tmp_path):
    root = str(tmp_path)
    acpi = "devices/LNXSYSTM:00/LNXSYBUS:00/PNP0A08:00/device:05"
    make_sys(root, [("GPP2", acpi, 1, 1), ("broken", "", 0, 0)])
    os.symlink(os.path.join(root, PCI, "0000:00:02.1"), os.path.join(root, acpi, "physical_node"))
    _write(os.path.join(root, "class", "wakeup", "wakeup1", "wakeup_count"), "lots\n")
    s = system.read_wakeup_sources(root)
    assert s["GPP2"]["category"] == "network"
    assert "broken" not in s


def test_suspend_gap_and_boot_id(tmp_path):
    assert isinstance(system.suspend_gap(), float)
    _write(str(tmp_path / "proc/sys/kernel/random/boot_id"), "abc-123\n")
    assert system.boot_id(str(tmp_path)) == "abc-123"
    assert system.boot_id(str(tmp_path / "nowhere")) == "unknown"


# ---- running programs ---------------------------------------------------------


def test_only_allowed_programs_run():
    for argv in (["sh", "-c", "true"], ["rm", "-rf", "/"], [], ["/usr/bin/busctl"]):
        with pytest.raises(PermissionError):
            system.run(argv)
        with pytest.raises(PermissionError):
            asyncio.run(system.spawn(argv))


def test_run_reports_missing_programs(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    result = system.run(["pgrep", "-x", "cecd"])
    assert result.returncode == 255 and result.stdout == ""


def test_clean_env_restores_the_system_library_path(monkeypatch):
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEI123")
    monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    assert "LD_LIBRARY_PATH" not in system.clean_env()
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/usr/lib")
    assert system.clean_env()["LD_LIBRARY_PATH"] == "/usr/lib"


def test_clean_env_for_a_user(monkeypatch):
    import pwd

    me = pwd.getpwuid(os.getuid())
    fake = pwd.struct_passwd(("deck", "x", 1000, 1000, "", "/home/deck", "/bin/bash"))
    monkeypatch.setattr(system.pwd, "getpwuid", lambda uid: fake if uid == 1000 else me)
    env = system.clean_env(1000)
    assert env["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"
    assert env["XDG_RUNTIME_DIR"] == "/run/user/1000" and env["HOME"] == "/home/deck"


# ---- cecd ----------------------------------------------------------------------


class FakeRunner:
    """Records commands and answers them like busctl and pgrep would."""

    def __init__(self, cecd_bus="system", pid="4321"):
        self.calls = []
        self.cecd_bus = cecd_bus
        self.pid = pid
        self.wake_reply = (0, "", "")
        self.reload_ok = True

    def __call__(self, argv, uid=None, timeout=6.0):
        self.calls.append((argv, uid))
        if argv[0] == "pgrep":
            return subprocess.CompletedProcess(argv, 0 if self.pid else 1, self.pid + "\n" if self.pid else "", "")
        bus = "user" if "--user" in argv else "system"
        if "status" in argv:
            return subprocess.CompletedProcess(argv, 0 if bus == self.cecd_bus else 1, "", "")
        if "ReloadConfig" in argv:
            return subprocess.CompletedProcess(argv, 0 if self.reload_ok else 1, "", "")
        if system.CEC_CONFIG_IFACE in argv and "Reload" in argv:
            return subprocess.CompletedProcess(argv, 0 if bus == self.cecd_bus else 1, "", "")
        if "Wake" in argv:
            code, out, err = self.wake_reply
            return subprocess.CompletedProcess(argv, code, out, err)
        return subprocess.CompletedProcess(argv, 1, "", "unexpected")


@pytest.fixture
def policy_dirs(tmp_path, monkeypatch):
    dirs = {"system": str(tmp_path / "system.d"), "user": str(tmp_path / "session.d")}
    monkeypatch.setattr(system, "POLICY_DIRS", dirs)
    return dirs


def test_finds_cecd_on_the_system_bus():
    runner = FakeRunner()
    cecd = system.Cecd("deck", runner)
    assert cecd.find() == {"bus": "system", "pid": 4321}
    assert runner.calls[0] == (["busctl", "--system", "--no-pager", "status", system.CEC_DEST], None)


def test_finds_cecd_on_the_user_bus(monkeypatch):
    runner = FakeRunner(cecd_bus="user")
    cecd = system.Cecd("deck", runner)
    monkeypatch.setattr(system.pwd, "getpwnam", lambda name: type("P", (), {"pw_uid": 1000})())
    monkeypatch.setattr(system.glob, "glob", lambda pattern: ["/run/user/1000", "/run/user/0", "/run/user/x"])
    monkeypatch.setattr(system.os.path, "exists", lambda p: p == "/run/user/1000/bus")
    assert cecd.find() == {"bus": "user", "pid": 4321}
    assert (["busctl", "--user", "--no-pager", "status", system.CEC_DEST], 1000) in runner.calls


def test_cecd_not_running(monkeypatch):
    runner = FakeRunner(cecd_bus=None, pid="")
    monkeypatch.setattr(system.pwd, "getpwnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    monkeypatch.setattr(system.glob, "glob", lambda pattern: [])
    cecd = system.Cecd("deck", runner)
    assert cecd.find() is None
    assert cecd.pid() is None
    assert cecd.wake() == (False, "cecd isn't running")


def test_install_and_remove_the_block(policy_dirs):
    runner = FakeRunner()
    cecd = system.Cecd("deck", runner)
    assert not cecd.guard_installed()
    assert cecd.install_guard()
    path = os.path.join(policy_dirs["system"], system.POLICY_FILENAME)
    assert open(path).read() == system.POLICY_XML
    assert cecd.guard_installed()
    assert cecd.remove_guard()
    assert not os.path.exists(path) and not cecd.guard_installed()
    reloads = [argv for argv, _ in runner.calls if "ReloadConfig" in argv]
    assert len(reloads) == 2
    assert cecd.remove_guard()  # nothing to remove is fine


def test_block_reports_a_failed_reload(policy_dirs):
    runner = FakeRunner()
    runner.reload_ok = False
    cecd = system.Cecd("deck", runner)
    assert not cecd.install_guard()
    assert not cecd.remove_guard()


def test_block_cant_be_written(policy_dirs, monkeypatch):
    cecd = system.Cecd("deck", FakeRunner())
    monkeypatch.setattr(system, "POLICY_DIRS", {"system": "/proc/no-such-place", "user": "/proc/nope"})
    assert not cecd.install_guard()


def test_block_cant_be_removed(policy_dirs, monkeypatch):
    cecd = system.Cecd("deck", FakeRunner())
    assert cecd.install_guard()
    monkeypatch.setattr(system.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError(p)))
    assert not cecd.remove_guard()


def test_install_without_cecd(policy_dirs, monkeypatch):
    monkeypatch.setattr(system.glob, "glob", lambda pattern: [])
    monkeypatch.setattr(system.pwd, "getpwnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    assert not system.Cecd("deck", FakeRunner(cecd_bus=None)).install_guard()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A pretend user (uid/gid of whoever runs the tests) with a home folder."""
    home = tmp_path / "home" / "deck"
    (home / ".config" / "cecd" / "config.d").mkdir(parents=True)
    (home / ".config/cecd/config.d/00-steamos-manager.toml").write_text('osd_name = "Steam Machine"\n')
    (home / ".config/cecd/config.d/99-steamos-manager.toml").write_text(
        "wake_tv = true\nsuspend_tv = true\nuinput = true\nallow_standby = true\n"
    )
    import pwd

    user = pwd.struct_passwd(("deck", "x", os.getuid(), os.getgid(), "", str(home), "/bin/bash"))
    monkeypatch.setattr(system.pwd, "getpwnam", lambda name: user)
    monkeypatch.setattr(system.pwd, "getpwuid", lambda uid: user)
    return home


def test_user_bus_block_also_overrides_cecds_config(policy_dirs, home, monkeypatch):
    runner = FakeRunner(cecd_bus="user")
    cecd = system.Cecd("deck", runner)
    cecd.bus, cecd.uid = "user", os.getuid()
    assert cecd.install_guard()
    assert os.path.exists(os.path.join(policy_dirs["user"], system.POLICY_FILENAME))
    override = home / ".config/cecd/config.d" / system.CECD_OVERRIDE_NAME
    assert override.read_text() == system.CECD_OVERRIDE
    assert "wake_tv = false" in system.CECD_OVERRIDE and "allow_standby = false" in system.CECD_OVERRIDE
    assert sorted(os.listdir(override.parent))[-1] == system.CECD_OVERRIDE_NAME  # read last
    assert oct(override.stat().st_mode & 0o777) == "0o644"
    assert cecd.guard_installed() and cecd.override_installed()
    assert any(system.CEC_CONFIG_IFACE in argv and "Reload" in argv for argv, _ in runner.calls)

    cecd2 = system.Cecd("deck", runner)  # a fresh start finds it again before reloading

    def find():
        cecd2.bus, cecd2.uid = "user", os.getuid()
        return {"bus": "user", "pid": 1}

    monkeypatch.setattr(cecd2, "find", find)
    assert cecd2.remove_guard()
    assert not override.exists() and not cecd2.guard_installed()
    assert any("--user" in argv for argv, uid in runner.calls if "ReloadConfig" in argv)


def test_override_alone_counts_as_a_block_and_is_removed(policy_dirs, home):
    cecd = system.Cecd("deck", FakeRunner(cecd_bus="user"))
    cecd.bus = "user"
    (home / ".config/cecd/config.d" / system.CECD_OVERRIDE_NAME).write_text(system.CECD_OVERRIDE)
    assert cecd.guard_installed()
    assert cecd.remove_guard()
    assert not cecd.guard_installed()


def test_override_creates_missing_folders(policy_dirs, home):
    import shutil as sh

    sh.rmtree(home / ".config")
    cecd = system.Cecd("deck", FakeRunner(cecd_bus="user"))
    cecd.bus = "user"
    assert cecd.install_override()
    assert (home / ".config/cecd/config.d" / system.CECD_OVERRIDE_NAME).exists()


def test_override_refuses_symlinks(policy_dirs, home, tmp_path):
    target = tmp_path / "victim"
    target.write_text("precious")
    config_d = home / ".config/cecd/config.d"
    cecd = system.Cecd("deck", FakeRunner(cecd_bus="user"))
    cecd.bus = "user"
    # The file itself is a symlink: it's replaced, never written through.
    (config_d / system.CECD_OVERRIDE_NAME).symlink_to(target)
    assert cecd.install_override()
    assert target.read_text() == "precious"
    assert not (config_d / system.CECD_OVERRIDE_NAME).is_symlink()
    # A folder on the way is a symlink: refused.
    sh_target = tmp_path / "elsewhere"
    sh_target.mkdir()
    for f in config_d.iterdir():
        f.unlink()
    config_d.rmdir()
    config_d.symlink_to(sh_target)
    assert not cecd.install_override()
    assert list(sh_target.iterdir()) == []
    assert cecd.remove_override()  # nothing it can see to remove


def test_override_without_a_user(policy_dirs, monkeypatch):
    monkeypatch.setattr(system.pwd, "getpwnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    cecd = system.Cecd("deck", FakeRunner(cecd_bus="user"))
    assert not cecd.install_override()
    assert cecd.remove_override()
    assert not cecd.override_installed()
    assert cecd.wakes_tv()


def test_override_before_cecd_starts_needs_no_reload(policy_dirs, home, monkeypatch):
    # At boot cecd may not be running yet; it reads the drop-in when it starts.
    monkeypatch.setattr(system.glob, "glob", lambda pattern: [])
    cecd = system.Cecd("deck", FakeRunner(cecd_bus=None))
    assert cecd.install_override() and cecd.override_installed()
    assert cecd.remove_override() and not cecd.override_installed()


def test_override_that_cant_be_removed(policy_dirs, home, monkeypatch):
    cecd = system.Cecd("deck", FakeRunner(cecd_bus="user"))
    cecd.bus = "user"
    assert cecd.install_override()
    real_unlink = os.unlink

    def deny(path, *a, **kw):
        if path == system.CECD_OVERRIDE_NAME:
            raise PermissionError(path)
        return real_unlink(path, *a, **kw)

    monkeypatch.setattr(system.os, "unlink", deny)
    assert not cecd.remove_override()


def test_address_override(policy_dirs, home):
    runner = FakeRunner(cecd_bus="user")
    cecd = system.Cecd("deck", runner)
    cecd.bus = "user"
    path = home / ".config/cecd/config.d" / system.CECD_ADDRESS_NAME
    assert cecd.set_address_override(True)
    assert path.read_text() == system.CECD_ADDRESS
    assert 'logical_address = "record"' in system.CECD_ADDRESS
    assert cecd.address_override_installed()
    reloads = sum(1 for argv, _ in runner.calls if "Reload" in argv)
    assert cecd.set_address_override(True)  # already there: cecd isn't reloaded again
    assert sum(1 for argv, _ in runner.calls if "Reload" in argv) == reloads
    # Not part of the wake block: removing the block leaves it alone.
    assert not cecd.guard_installed()
    assert cecd.remove_guard() and path.exists()
    assert cecd.set_address_override(False)
    assert not path.exists()
    assert cecd.set_address_override(False)


def test_address_override_failures(policy_dirs, home, monkeypatch):
    cecd = system.Cecd("deck", FakeRunner(cecd_bus="user"))
    cecd.bus = "user"
    monkeypatch.setattr(system, "_write_user_file", lambda *a: (_ for _ in ()).throw(PermissionError("no")))
    assert not cecd.set_address_override(True)
    monkeypatch.setattr(system.pwd, "getpwnam", lambda name: (_ for _ in ()).throw(KeyError(name)))
    monkeypatch.setattr(system.pwd, "getpwuid", lambda uid: (_ for _ in ()).throw(KeyError(uid)))
    assert not system.Cecd("deck", FakeRunner()).set_address_override(True)
    assert system.Cecd("deck", FakeRunner()).set_address_override(False)
    assert not system.Cecd("deck", FakeRunner()).address_override_installed()


def test_removes_cec_wake_guard_leftovers(policy_dirs, home):
    runner = FakeRunner(cecd_bus="user")
    cecd = system.Cecd("deck", runner)
    cecd.bus, cecd.uid = "user", os.getuid()
    os.makedirs(policy_dirs["user"])
    (Path(policy_dirs["user"]) / system.LEGACY_POLICY_FILENAME).write_text("old")
    config_d = home / ".config/cecd/config.d"
    for name in system.LEGACY_CECD_NAMES:
        (config_d / name).write_text("old")
    (config_d / system.CECD_ADDRESS_NAME).write_text(system.CECD_ADDRESS)  # ours, kept
    assert cecd.remove_legacy()
    assert not (Path(policy_dirs["user"]) / system.LEGACY_POLICY_FILENAME).exists()
    assert all(not (config_d / n).exists() for n in system.LEGACY_CECD_NAMES)
    assert (config_d / system.CECD_ADDRESS_NAME).exists()
    assert any("ReloadConfig" in argv for argv, _ in runner.calls)
    assert any(system.CEC_CONFIG_IFACE in argv and "Reload" in argv for argv, _ in runner.calls)
    # Nothing left: nothing reloaded.
    runner.calls.clear()
    assert cecd.remove_legacy()
    assert not any("Reload" in a or "ReloadConfig" in a for argv, _ in runner.calls for a in argv)


def test_legacy_cleanup_failures(policy_dirs, home, monkeypatch):
    runner = FakeRunner(cecd_bus="user")
    cecd = system.Cecd("deck", runner)
    os.makedirs(policy_dirs["system"])
    (Path(policy_dirs["system"]) / system.LEGACY_POLICY_FILENAME).write_text("old")
    (home / ".config/cecd/config.d" / system.LEGACY_CECD_NAMES[0]).write_text("old")
    monkeypatch.setattr(system.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError(p)))
    monkeypatch.setattr(system, "_remove_user_file", lambda *a: (_ for _ in ()).throw(PermissionError("no")))
    assert not cecd.remove_legacy()


def test_legacy_cleanup_finds_cecd_for_the_user_bus(policy_dirs, home, monkeypatch):
    runner = FakeRunner(cecd_bus="user")
    cecd = system.Cecd("deck", runner)
    os.makedirs(policy_dirs["user"])
    (Path(policy_dirs["user"]) / system.LEGACY_POLICY_FILENAME).write_text("old")
    monkeypatch.setattr(system.glob, "glob", lambda pattern: [])
    monkeypatch.setattr(
        system.os.path, "exists", lambda p: p.endswith(system.LEGACY_POLICY_FILENAME) and "session" in p
    )
    found = []
    monkeypatch.setattr(cecd, "find", lambda: found.append(1))
    cecd.remove_legacy()
    assert found


def test_reads_steams_wake_tv_setting(home):
    cecd = system.Cecd("deck", FakeRunner(cecd_bus="user"))
    assert cecd.wakes_tv()
    config_d = home / ".config/cecd/config.d"
    (config_d / "99-steamos-manager.toml").write_text("wake_tv = false\nallow_standby = true\n")
    assert not cecd.wakes_tv()
    # Our own override never counts as the user's setting.
    (config_d / system.CECD_OVERRIDE_NAME).write_text(system.CECD_OVERRIDE)
    (config_d / "99-steamos-manager.toml").write_text("wake_tv = true\n")
    assert cecd.wakes_tv()
    (config_d / "99-steamos-manager.toml").write_text("wake_tv = maybe\n")
    assert cecd.wakes_tv()  # unreadable values keep the default


def test_reads_wake_tv_without_a_config_folder(tmp_path, monkeypatch):
    import pwd

    user = pwd.struct_passwd(("deck", "x", 1000, 1000, "", str(tmp_path / "nohome"), "/bin/bash"))
    monkeypatch.setattr(system.pwd, "getpwnam", lambda name: user)
    assert system.Cecd("deck", FakeRunner()).wakes_tv()


def test_wake():
    runner = FakeRunner()
    cecd = system.Cecd("deck", runner)
    cecd.find()
    assert cecd.wake() == (True, "")
    runner.wake_reply = (1, "", "Call failed: Access denied\n")
    assert cecd.wake() == (False, "Call failed: Access denied")
    assert cecd.bus is None  # looked up again next time


def test_pause_and_resume(monkeypatch):
    sent = []
    monkeypatch.setattr(system.os, "kill", lambda pid, sig: sent.append((pid, sig)))
    cecd = system.Cecd("deck", FakeRunner(pid="77"))
    assert cecd.pause()
    cecd.resume()
    assert sent == [(77, system.signal.SIGSTOP), (77, system.signal.SIGCONT)]
    assert cecd.paused_pid is None


def test_pause_without_cecd_or_permission(monkeypatch):
    assert not system.Cecd("deck", FakeRunner(pid="")).pause()

    def denied(pid, sig):
        raise PermissionError

    monkeypatch.setattr(system.os, "kill", denied)
    cecd = system.Cecd("deck", FakeRunner(pid="77"))
    assert not cecd.pause()
    cecd.resume()  # failures ignored


def test_policy_text():
    assert 'context="mandatory"' in system.POLICY_XML
    assert system.POLICY_XML.count('send_member="Wake"') == 2
    assert f'send_interface="{system.CEC_IFACE}"' in system.POLICY_XML
    assert f'send_path="{system.CEC_PATH}"' in system.POLICY_XML


# ---- the block against a real D-Bus daemon -----------------------------------


@pytest.mark.skipif(
    not shutil.which("dbus-daemon") or not shutil.which("busctl"), reason="needs dbus-daemon and busctl"
)
def test_policy_blocks_wake_on_a_real_bus(tmp_path):
    pytest.importorskip("dbus_next")
    policies = tmp_path / "policies"
    policies.mkdir()
    sock = tmp_path / "bus"
    conf = tmp_path / "bus.conf"
    conf.write_text(
        f"""<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><type>session</type><listen>unix:path={sock}</listen><auth>EXTERNAL</auth>
<policy context="default">
  <allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow own="*"/>
</policy>
<includedir>{policies}</includedir></busconfig>"""
    )
    daemon = subprocess.Popen(["dbus-daemon", "--config-file", str(conf), "--nofork", "--nopidfile"])
    env = dict(os.environ, DBUS_SESSION_BUS_ADDRESS=f"unix:path={sock}")
    service = None
    try:
        for _ in range(50):
            if sock.exists():
                break
            subprocess.run(["sleep", "0.05"])
        service = subprocess.Popen([sys.executable, "-c", FAKE_CECD], env=env, stdout=subprocess.PIPE, text=True)
        assert service.stdout.readline().strip() == "ready"

        def call(member):
            return subprocess.run(
                ["busctl", "--user", "--no-pager", "call", system.CEC_DEST, system.CEC_PATH, system.CEC_IFACE, member],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )

        def reload():
            r = subprocess.run(
                [
                    "busctl",
                    "--user",
                    "--no-pager",
                    "call",
                    "org.freedesktop.DBus",
                    "/org/freedesktop/DBus",
                    "org.freedesktop.DBus",
                    "ReloadConfig",
                ],
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )
            assert r.returncode == 0, r.stderr

        assert call("Wake").returncode == 0
        (policies / system.POLICY_FILENAME).write_text(system.POLICY_XML)
        reload()
        blocked = call("Wake")
        assert blocked.returncode != 0 and "denied" in blocked.stderr.lower()
        assert call("Other").returncode == 0  # only Wake is blocked
        (policies / system.POLICY_FILENAME).unlink()
        reload()
        assert call("Wake").returncode == 0
    finally:
        if service:
            service.kill()
        daemon.kill()


FAKE_CECD = f"""
import asyncio
from dbus_next.aio import MessageBus
from dbus_next.service import ServiceInterface, method

class Daemon(ServiceInterface):
    def __init__(self):
        super().__init__({system.CEC_IFACE!r})
    @method()
    def Wake(self):
        pass
    @method()
    def Other(self):
        pass

async def main():
    bus = await MessageBus().connect()
    bus.export({system.CEC_PATH!r}, Daemon())
    await bus.request_name({system.CEC_DEST!r})
    print("ready", flush=True)
    await asyncio.Future()

asyncio.run(main())
"""


# ---- input -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "virtual", "has_input", "expected"),
    [
        ("Xbox Wireless Controller", False, True, True),
        ("AT Translated Set 2 keyboard", False, True, True),
        ("Power Button", False, True, False),
        ("Video Bus", False, True, False),
        ("Steam Deck Motion Sensors", False, True, False),
        ("HD-Audio Generic Headphone", False, True, False),
        ("Microsoft X-Box 360 pad 0", True, True, False),  # Steam Input / Sunshine virtual pad
        ("Sunshine Keyboard passthrough", True, True, False),
        ("cecd remote", True, True, True),  # the TV remote
        ("Some Device", False, False, False),
    ],
)
def test_is_person_input(name, virtual, has_input, expected):
    assert system.is_person_input(name, virtual, has_input) is expected


def event(kind, code, value):
    return system.INPUT_EVENT.pack(0, 0, kind, code, value)


def test_person_pressed():
    syn = event(0, 0, 0)
    assert system.person_pressed(event(system.EV_KEY, 304, 1) + syn)  # BTN_SOUTH down
    assert not system.person_pressed(event(system.EV_KEY, 304, 0) + syn)  # key up
    assert not system.person_pressed(event(system.EV_KEY, 304, 2))  # auto-repeat
    assert not system.person_pressed(event(system.EV_KEY, 116, 1))  # power key
    assert system.person_pressed(event(system.EV_REL, 0, -3))  # mouse moved
    assert not system.person_pressed(event(3, 0, 1000))  # stick drift (EV_ABS)
    assert not system.person_pressed(b"\x00" * 5)  # partial event


def make_input(sys_root, dev_root, n, name, virtual=False, keys="ffff 0"):
    if virtual:
        real = os.path.join(sys_root, "devices", "virtual", "input", f"input{n}")
    else:
        real = os.path.join(sys_root, "devices", "pci0000:00", "usb1", f"input{n}")
    _write(os.path.join(real, "name"), name + "\n")
    _write(os.path.join(real, "capabilities", "key"), keys + "\n")
    _write(os.path.join(real, "capabilities", "rel"), "0\n")
    node = os.path.join(sys_root, "class", "input", f"event{n}")
    os.makedirs(node)
    os.symlink(real, os.path.join(node, "device"))
    path = os.path.join(dev_root, f"event{n}")
    os.mkfifo(path)
    return path


def test_describe_input(tmp_path):
    sys_root, dev_root = str(tmp_path / "sys"), str(tmp_path / "dev")
    os.makedirs(dev_root)
    pad = make_input(sys_root, dev_root, 0, "Xbox Wireless Controller")
    virt = make_input(sys_root, dev_root, 1, "Microsoft X-Box 360 pad", virtual=True, keys="0")
    assert system.describe_input(pad, sys_root) == ("Xbox Wireless Controller", False, True)
    assert system.describe_input(virt, sys_root) == ("Microsoft X-Box 360 pad", True, False)


def test_input_watcher_reports_presses_and_new_devices(tmp_path):
    sys_root, dev_root = str(tmp_path / "sys"), str(tmp_path / "dev")
    os.makedirs(dev_root)

    async def go():
        seen = []
        pad = make_input(sys_root, dev_root, 0, "Xbox Wireless Controller")
        virt = make_input(sys_root, dev_root, 1, "Microsoft X-Box 360 pad", virtual=True)
        watcher = system.InputWatcher(lambda kind, detail: seen.append((kind, detail)), dev_root, sys_root)
        watcher.start()
        assert set(watcher.fds) == {pad}  # the virtual pad isn't watched
        writer = os.open(pad, os.O_WRONLY | os.O_NONBLOCK)
        os.write(writer, event(system.EV_KEY, 304, 1))
        await asyncio.sleep(0.05)
        assert seen == [("button", "button on Xbox Wireless Controller")]
        # A controller connecting counts; a virtual one doesn't.
        make_input(sys_root, dev_root, 2, "Sunshine virtual pad", virtual=True)
        make_input(sys_root, dev_root, 3, "8BitDo Pro 2")
        await asyncio.sleep(1.2)
        assert ("device", "8BitDo Pro 2 connected") in seen
        assert not any("Sunshine" in d for _, d in seen)
        # A device going away is closed.
        os.close(writer)
        await asyncio.sleep(0.05)
        assert pad not in watcher.fds
        watcher.stop()
        assert watcher.fds == {} and watcher.task is None
        os.unlink(virt)

    asyncio.run(go())


def test_input_watcher_skips_devices_it_cant_open(tmp_path, monkeypatch):
    sys_root, dev_root = str(tmp_path / "sys"), str(tmp_path / "dev")
    os.makedirs(dev_root)

    async def go():
        make_input(sys_root, dev_root, 0, "Keyboard")
        monkeypatch.setattr(system.os, "open", lambda *a: (_ for _ in ()).throw(PermissionError("no")))
        watcher = system.InputWatcher(lambda *a: None, dev_root, sys_root)
        watcher.start()
        assert watcher.fds == {}
        watcher.stop()

    asyncio.run(go())


# ---- logind --------------------------------------------------------------------


def test_parse_prepare_for_sleep():
    def line(data, member="PrepareForSleep"):
        return json.dumps({"type": "signal", "member": member, "payload": {"type": "b", "data": data}})

    assert system.parse_prepare_for_sleep(line([True])) is True
    assert system.parse_prepare_for_sleep(line([False]).encode()) is False
    assert system.parse_prepare_for_sleep(line([True], member="PrepareForShutdown")) is None
    assert system.parse_prepare_for_sleep(line(["yes"])) is None
    assert system.parse_prepare_for_sleep(line([])) is None
    assert system.parse_prepare_for_sleep("Monitoring bus message stream.") is None
    assert system.parse_prepare_for_sleep("[1, 2]") is None


def fake_spawn(script):
    async def spawn(argv, stdout=None):
        system._check_program(argv)
        return await asyncio.create_subprocess_exec(
            sys.executable, "-c", script, stdout=stdout if stdout is not None else asyncio.subprocess.DEVNULL
        )

    return spawn


def test_sleep_hook_holds_and_releases(monkeypatch):
    seen = []

    async def spawn(argv, stdout=None):
        seen.append(argv)
        return await fake_spawn("import time; time.sleep(30)")(argv, stdout)

    monkeypatch.setattr(system, "spawn", spawn)

    async def go():
        hook = system.SleepHook(runner=lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", ""))
        assert await hook.hold()
        assert await hook.hold()  # already held
        process = hook.process
        await hook.release()
        assert not hook.held and process.returncode is not None
        await hook.release()  # nothing to release
        # The lock's command ends when the plugin's process does.
        assert seen[0][-4:] == ["tail", f"--pid={os.getpid()}", "-f", "/dev/null"]
        assert "--mode=delay" in seen[0] and f"--who={system.INHIBIT_WHO}" in seen[0]

    asyncio.run(go())


def test_sleep_hook_ends_locks_left_by_earlier_runs(monkeypatch):
    killed = []
    monkeypatch.setattr(system.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    calls = []

    def runner(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, f"83049\nnot-a-pid\n{os.getpid()}\n", "")

    hook = system.SleepHook(runner=runner)
    assert hook.remove_stale() == 1
    assert killed == [(83049, system.signal.SIGTERM)]
    assert calls[0][:2] == ["pgrep", "-f"] and system.INHIBIT_WHO in calls[0][2]
    import re as _re

    pattern = _re.compile(calls[0][2])
    who = "systemd-inhibit --what=sleep --mode=delay --who={} --why=x tail"
    assert pattern.search(who.format("CEC Assist"))
    assert pattern.search(who.format("CEC Wake Guard"))  # the earlier name's lock too
    assert not pattern.search(who.format("Steam"))

    def denied(pid, sig):
        raise PermissionError

    monkeypatch.setattr(system.os, "kill", denied)
    assert hook.remove_stale() == 0


def test_sleep_hook_cleans_up_once_before_its_first_lock(monkeypatch):
    monkeypatch.setattr(system, "spawn", fake_spawn("import time; time.sleep(30)"))
    cleanups = []

    async def go():
        hook = system.SleepHook()
        monkeypatch.setattr(hook, "remove_stale", lambda: cleanups.append(1) or 0)
        assert await hook.hold()
        await hook.release()
        assert await hook.hold()
        await hook.release()
        assert cleanups == [1]

    asyncio.run(go())


def test_sleep_hook_that_exits_or_cant_start(monkeypatch):
    async def go():
        monkeypatch.setattr(system, "spawn", fake_spawn("pass"))
        no_stale = lambda argv, **kw: subprocess.CompletedProcess(argv, 1, "", "")  # noqa: E731
        assert not await system.SleepHook(runner=no_stale).hold()

        async def missing(argv, stdout=None):
            raise FileNotFoundError("systemd-inhibit")

        monkeypatch.setattr(system, "spawn", missing)
        assert not await system.SleepHook(runner=no_stale).hold()

    asyncio.run(go())


def test_watch_sleep_reports_both_signals(monkeypatch):
    lines = [
        "Monitoring bus message stream.",
        json.dumps({"member": "PrepareForSleep", "payload": {"type": "b", "data": [True]}}),
        json.dumps({"member": "PrepareForSleep", "payload": {"type": "b", "data": [False]}}),
    ]
    script = "import time\n" + "".join(f"print({line!r}, flush=True)\n" for line in lines) + "time.sleep(30)\n"
    monkeypatch.setattr(system, "spawn", fake_spawn(script))

    async def go():
        seen = []

        async def on_change(going):
            seen.append(going)

        task = asyncio.get_running_loop().create_task(system.watch_sleep(on_change))
        for _ in range(100):
            if len(seen) == 2:
                break
            await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert seen == [True, False]

    asyncio.run(go())


def test_watch_sleep_keeps_going_after_errors(monkeypatch):
    calls = []

    async def broken(argv, stdout=None):
        calls.append(argv)
        raise OSError("busctl crashed")

    monkeypatch.setattr(system, "spawn", broken)
    real_sleep = asyncio.sleep

    async def quick(seconds):
        await real_sleep(0)

    monkeypatch.setattr(system.asyncio, "sleep", quick)

    async def go():
        errors = []
        task = asyncio.get_running_loop().create_task(system.watch_sleep(lambda g: None, errors.append))
        for _ in range(20):
            await real_sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(calls) > 1 and "busctl crashed" in errors[0]

    asyncio.run(go())

# Testing

CEC Wake Guard is checked in two ways: automated tests that run on GitHub for every change, and a checklist run by hand on real hardware before each release.

## Automated tests

| Suite                          | What it covers                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| ------------------------------ | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tests/backend/test_engine.py` | Every situation the engine handles: network, person and unknown wakes; arming before sleep; each kind of input ending the block, and its grace period; sleeping again while blocking; every setting and source override; the panel's buttons; the block failing to install or come off; the sleep lock failing; save failures; unexpected errors; and restarts on the same boot and after a reboot. Played against `FakeHost`, which includes a pretend `steamos-manager` calling `Wake()` after each resume.                                                                                                                                                                                                                                                        |
| `tests/backend/test_stress.py` | **Randomized stress tests** (Hypothesis). Thousands of random sequences of events, including sleeps ending in every kind of wake, input, setting changes, the panel's buttons, restarts, crashes, reboots, `cecd` disappearing, disk errors, and the block failing to install or come off. After every step they check CEC Wake Guard's promises: a network wake leaves the TV alone; every other wake turns it on; the block is in place whenever it says it's blocking, and gone (with `cecd` running) whenever it says it's idle; input is only watched while blocking; it never blocks when turned off; unloading leaves nothing behind; the saved settings are always valid. When a sequence breaks a promise, it's shrunk to the shortest one that still does. |
| `tests/backend/test_system.py` | The machine-facing parts, against a pretend `/sys` and `/dev/input`: classifying wakeup sources from the device tree (network card, the PCIe port above it, USB, ACPI nodes, the PCI root); finding `cecd` on either bus; writing and removing the policy; failed reloads and writes; pausing `cecd`; which input devices count (virtual pads don't, the TV remote does); reading real button presses from FIFOs; logind's signal; the sleep lock; and only allowed programs running. **Includes a test against a real `dbus-daemon`:** with the policy loaded, `Wake` is refused and other calls still work; without it, `Wake` works again.                                                                                                                        |
| `tests/backend/test_config.py` | Settings validation, and loading missing, corrupt or truncated files; saves that fail halfway.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `tests/backend/test_main.py`   | The wiring: Decky's lifecycle, the panel's methods, logind and the clock loop both noticing a wake (and handling it once), errors in the loops, and uninstalling.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| `tests/frontend/`              | The Steam controller-input hook against a pretend Steam client, including missing APIs and odd data; and the panel's text.                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                           |

There are minimum coverage levels, and the build fails if coverage drops below them (backend currently 98%, with the engine and settings at 100%).

To check the tests really catch problems, we deliberately introduced eight bugs, and the tests caught every one:

- a network wake beating a person;
- a person wake not lifting the block;
- the block being installed before it's saved;
- no grace period after waking;
- unloading leaving the block in place;
- `cecd` being left paused;
- the sleep lock never being released;
- virtual devices counting as a person.

The stress tests also found three real bugs while the plugin was being written, each now covered by a normal test:

- **Test the block** could leave its temporary block in place if removing it failed;
- if re-installing the block failed while an earlier block was still in place, the panel showed idle while still blocking;
- the same case when `cecd` had stopped.

Run everything locally with `pnpm check` and `pytest tests/backend` (see the [README](../README.md#development)).

## Hardware checklist

Run on a Steam Machine with Decky Loader and HDMI-CEC on (Steam → Settings → Display), connected to a TV with at least one other input in use (another console or streaming box). You also need a way to wake it over the network: a magic packet from a phone app, Steam Link, Moonlight, or another Steam device's Remote Play.

Before starting, check that Wake-on-LAN works at all: sleep the machine, send a magic packet, and confirm it wakes.

| #   | Test                              | Steps                                                                                                | Expected                                                                                                                           |
| --- | --------------------------------- | ---------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| 1   | Block test                        | Press **Test the block**                                                                             | "Block works"; the TV doesn't change; **cecd** line shows a bus and PID                                                            |
| 2   | Network wake, TV on another input | TV on another input; sleep the machine; wake it with a magic packet                                  | TV stays on the other input; panel: "Leaving the TV alone", **Last wake** "Network wake" listing the network card or its PCIe port |
| 3   | Network wake, TV off              | TV off; sleep; wake with a magic packet                                                              | TV stays off                                                                                                                       |
| 4   | Streaming after a network wake    | Wake by starting Steam Link / Moonlight / Remote Play from another device; play for a few minutes    | TV untouched throughout; streamed input doesn't end the block                                                                      |
| 5   | Controller ends the block         | After test 2 or 4, press a button on a controller (try a Steam controller and a non-Steam pad)       | TV turns on and switches to the Steam Machine; panel shows "HDMI-CEC restored"                                                     |
| 6   | Controller wake                   | Sleep; wake with a controller                                                                        | TV turns on and switches input as usual; **Last wake** "Woken by a person or device"                                               |
| 7   | Power button wake                 | Sleep; wake with the power button                                                                    | TV turns on and switches input as usual                                                                                            |
| 8   | TV remote / CEC wake              | Sleep; wake by switching the TV to the Steam Machine's input (or with the TV remote, if your TV can) | Machine wakes and shows on the TV; not blocked                                                                                     |
| 9   | TV remote while blocking          | After test 2, switch the TV to the Steam Machine and use the TV remote's arrows                      | The remote controls Steam; the block ends                                                                                          |
| 10  | Sleep again while blocking        | After test 2, sleep the machine and wake it with a controller                                        | TV turns on as usual                                                                                                               |
| 11  | Two network wakes in a row        | After test 2, sleep and wake with a magic packet again                                               | TV still untouched                                                                                                                 |
| 12  | Turned off                        | Turn **Enabled** off; repeat test 2                                                                  | TV turns on (as without the plugin)                                                                                                |
| 13  | Restore button                    | After test 2, press **Restore HDMI-CEC and wake the TV**                                             | TV turns on and switches input                                                                                                     |
| 14  | Update while blocking             | After test 2, install a newer build                                                                  | TV stays untouched; panel still shows "Leaving the TV alone"                                                                       |
| 15  | Steam restart while blocking      | After test 2, restart Steam                                                                          | TV stays untouched; still blocking                                                                                                 |
| 16  | Reboot                            | After test 2, reboot                                                                                 | No `/etc/dbus-1/*/zz-cec-wake-guard.conf` left behind; panel idle; TV wakes as usual on the next controller wake                   |
| 17  | Uninstall while blocking          | After test 2, uninstall the plugin                                                                   | Policy file gone; next wake turns the TV on                                                                                        |
| 18  | Without the sleep hook            | Turn **Block before sleeping** off; repeat tests 2 and 6                                             | Same results                                                                                                                       |
| 19  | Pause cecd                        | Turn **Also pause cecd** on; repeat tests 2 and 5                                                    | Same results; while blocking, the TV remote doesn't control Steam                                                                  |
| 20  | Source override                   | Set the network source to **Person** in **Last wake**; repeat test 2                                 | TV turns on; set it back to **Automatic** afterwards                                                                               |
| 21  | Apple TV remote switches          | With an Apple TV on another input, Steam Machine showing: press the Apple TV remote                  | TV switches to the Apple TV                                                                                                        |
| 22  | Steam button switches back        | Then press the Steam button on the controller                                                        | TV switches back to the Steam Machine; the TV remote still controls Steam                                                          |
| 23  | Address 4 stays free              | Turn the TV off and on a few times with the Apple TV asleep, then repeat 21                          | Still switches; `cec-ctl --show-topology` shows the Steam Machine as Recording Device 1                                            |

## Results

### 0.1.0 (in progress)

**Setup:** Steam Machine, SteamOS 3.10.0 **Preview** (build 20261113.101), Decky Loader on Python 3.14, wired Ethernet (Wake-on-LAN on), Wi-Fi off.

**Before installing (2026-11-25):** two recorded sleep/wake cycles, replayed through the plugin's own code with `scripts/replay_wakes.py`:

| Wake                      | Counters that moved                                                                                           | Result                                      |
| ------------------------- | ------------------------------------------------------------------------------------------------------------- | ------------------------------------------- |
| Magic packet              | Ethernet port `0000:00:02.1` and card `0000:05:00.0`; Wi-Fi port `0000:00:02.2`; keyboard controller `serio0` | ✅ remote (Wi-Fi port and `serio0` ignored) |
| Controller (Steam button) | USB controller `0000:07:00.3` and the controller's dongle `1-3`; Wi-Fi port; `serio0`                         | ✅ person                                   |

Findings that changed the code:

- **cecd runs on the session bus** (`cecd.service`, user 1000), so the block goes in `/etc/dbus-1/session.d`, which the session bus reads. `/etc/dbus-1/` doesn't exist until the plugin creates it.
- **`wakeup_count` never moves** (0 after 12 sleeps), so `event_count` is what's compared.
- **The Wi-Fi port and `serio0` move on every wake.** The first version counted `serio0` as a person, which would have woken the TV after the magic packet. Now only Wake-on-LAN-enabled network cards count as network, and only USB, the power button and CEC count as a person; everything else is ignored.
- `steamos-manager`'s Wake reaches cecd about 2.5 to 4 s after waking (logged by cecd as "TV did not respond to wake immediately" when the TV is off).

**With the plugin installed (2026-11-25):**

| #      | Result      | Notes                                                                                                                                                                                                                                                                                                                                                                         |
| ------ | ----------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1      | ✅ Pass     | "Access denied" on the session bus; both block files removed afterwards                                                                                                                                                                                                                                                                                                       |
| 3      | ✅ Pass     | Magic packet, TV off: TV stayed off, machine stayed awake. Before the `cecd` drop-in was added, this **failed**: `cecd` woke the TV by itself, then put the machine back to sleep when the TV didn't answer                                                                                                                                                                   |
| 5      | ✅ Pass     | Twice. After test 3, a Steam controller button press: "HDMI-CEC restored: Steam: controller input", TV turned on; `wake_tv`/`allow_standby` back to `true`                                                                                                                                                                                                                    |
| 6      | ✅ Pass     | Everyday path: TV turned off with its remote, SteamOS put the machine to sleep, controller woke it: classified as person, plugin woke the TV, machine stayed on. Sleep started 0.13 s after it was requested (the plugin's lock doesn't hold it up). Two earlier tries went back to sleep because of the test harness's own `systemctl suspend` running late, not the plugin  |
| 21, 22 | ✅ Pass     | LG OLED65C5 + Apple TV (HDMI 1) + Arc Ultra. Before the fix the Apple TV's remote did nothing: the Steam Machine held address 4 and the Apple TV was missing from the bus. Restarting the Apple TV brought it back at 8; with `logical_address = "record"` the Steam Machine moved to address 1. Apple TV remote, Steam button, TV remote and the LG's input name all checked |
| Others | Not yet run |                                                                                                                                                                                                                                                                                                                                                                               |

Also found: a reinstall left the first build's sleep lock running (an orphaned `systemd-inhibit`), which held up every later sleep until logind's 5 s timeout. Fixed: the lock now ends with the plugin's process, and leftover locks are ended at start-up.

**Still needed before 0.1.0 is released:** at least tests 1, 2, 4, 5, 6 and 16, on the Steam Machine with SteamOS Preview and Stable.

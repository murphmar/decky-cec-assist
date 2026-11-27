# How CEC Assist works

This is a guide to the code: what each part does, how they fit together, and why it's built this way. It's written to be read top to bottom, by someone who has never seen the code.

## The idea in one paragraph

CEC Assist does two separate things. **Keep other players' remotes working** adds a one-line `cecd` drop-in so the Steam Machine registers on HDMI-CEC as a recording device (address 1) and can't take an Apple TV's address (see […another player shares the TV](#another-player-shares-the-tv)). The **wake guard**, which most of the code is about, works like this. After every wake, SteamOS turns the TV on in two ways: Valve's CEC service, `cecd`, wakes it by itself when it becomes active again (its `wake_tv` setting), and `steamos-manager` calls `cecd`'s `Wake()` over D-Bus. If the TV doesn't answer, `cecd` also puts the machine back to sleep (its `allow_standby` setting). CEC Assist works out what woke the machine from the kernel's wakeup counters. If it was the network, it blocks both: a D-Bus policy refuses that one `Wake()` call, and a drop-in config file turns off `cecd`'s own `wake_tv` and `allow_standby`, so the TV is left alone and the machine stays awake. Then it watches for someone using the machine. When that happens, it removes both and calls `Wake()` itself. Everything else in the code exists to make those steps reliable.

## The parts

```mermaid
flowchart LR
  subgraph Machine["The machine"]
    SYS["/sys/class/wakeup<br/>wakeup counters"]
    LOGIND["logind<br/>PrepareForSleep"]
    INPUT["/dev/input<br/>controllers, keyboards, TV remote"]
    BUS["D-Bus"]
    CECD["cecd"]
    SOM["steamos-manager"]
    POLICY["/etc/dbus-1/…/zz-cec-assist.conf"]
    DROPIN["~/.config/cecd/config.d/zz-cec-assist.toml"]
  end

  subgraph Backend["Backend (Python, root)"]
    SYSTEM["system.py<br/>talks to the machine"]
    ENGINE["engine.py<br/>all decisions"]
    MAIN["main.py<br/>wiring + loops"]
    CONFIG["config.py<br/>settings file"]
  end

  subgraph Frontend["Frontend (runs inside Steam)"]
    PANEL["index.tsx<br/>Quick Access panel"]
    STEAM["steam.ts<br/>controller input"]
  end

  SOM -- "Wake()" --> BUS --> CECD
  POLICY -. "denies Wake()" .-> BUS
  SYS --> SYSTEM
  LOGIND --> SYSTEM
  INPUT --> SYSTEM
  SYSTEM <--> MAIN <--> ENGINE
  SYSTEM -- "writes / removes" --> POLICY
  SYSTEM -- "writes / removes" --> DROPIN
  DROPIN -. "wake_tv, allow_standby off" .-> CECD
  ENGINE <--> CONFIG
  MAIN -- "state" --> PANEL
  PANEL -- "your choices" --> MAIN
  STEAM -- "controller input" --> MAIN
```

| File                             | What it does                                                                                                                                                                                                                                                                                                                                                   |
| -------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `py_modules/cecassist/engine.py` | **Makes every decision.** It receives events ("about to sleep", "woke up with these counters", "a button was pressed", "the user turned this off") and decides what to do. It never touches the machine directly. Everything it needs it asks for through a small interface called `Host`. That's what makes it testable: the tests give it a pretend machine. |
| `py_modules/cecassist/system.py` | **Talks to the machine:** reads and classifies wakeup sources, finds `cecd` on D-Bus, writes and removes the policy file, pauses `cecd`, watches input devices, and listens to logind. Programs only run through `run`/`spawn`, which refuse anything but `busctl`, `systemd-inhibit` and `pgrep`.                                                             |
| `py_modules/cecassist/config.py` | **The settings file:** validates everything loaded or saved, and writes it in a way that can't leave it half-written.                                                                                                                                                                                                                                          |
| `main.py`                        | **Connects things.** It gives the engine the real machine (`SystemHost`), runs the two loops that notice sleep and wake, and exposes the methods the panel calls.                                                                                                                                                                                              |
| `src/index.tsx`                  | **The panel** in the Quick Access Menu: status, the last wake, the settings and the test buttons.                                                                                                                                                                                                                                                              |
| `src/view.ts`                    | The panel's text, kept separate so it can be tested.                                                                                                                                                                                                                                                                                                           |
| `src/steam.ts`                   | Small wrappers around the Steam APIs that report controller input.                                                                                                                                                                                                                                                                                             |
| `src/host.ts`                    | Connects the panel to the backend's methods and events.                                                                                                                                                                                                                                                                                                        |
| `scripts/check_safety.py`        | Fails the build if CEC Assist ever gains abilities it shouldn't have. See [SECURITY.md](SECURITY.md).                                                                                                                                                                                                                                                          |

Unlike Gaugeshift, the decisions live in the **backend**. The block has to be in place within about three seconds of waking, before `steamos-manager` acts, and it has to work even if Steam's own UI is slow to come back or the panel is never opened.

## What happens when…

### …the machine goes to sleep

1. The plugin holds a logind _delay lock_, so logind waits for it before sleeping. logind sends `PrepareForSleep(true)`. The lock is held by `systemd-inhibit … tail --pid=<plugin>`, so it ends with the plugin's process even if Decky kills it without unloading. On start, the plugin also ends any lock an earlier run left behind: a stray lock would hold up every sleep until logind's timeout (5 s).
2. The engine takes a snapshot of every wakeup counter.
3. It **arms**: it installs the block (the D-Bus policy and the `cecd` drop-in, see below), then releases the delay lock so the sleep goes ahead.

Arming before sleep means the block is already in place when the machine wakes, so nothing depends on how fast the plugin wakes up. If arming isn't possible (the setting is off, or the lock couldn't be taken), the same decision is made just after waking instead. That still comes well before `steamos-manager`'s call about three seconds later.

### …the network wakes it

1. The machine wakes. logind sends `PrepareForSleep(false)`. As a backup, a loop checks four times a second whether the machine has slept, by comparing two clocks: `CLOCK_BOOTTIME` counts time asleep and `CLOCK_MONOTONIC` doesn't. Whichever notices first handles the wake. The other sees it's already handled.
2. The engine compares the counters with its snapshot. Each source that moved is classified from the device tree in `/sys`:
   - **network:** a network card with Wake-on-LAN enabled (`power/wakeup` is `enabled`), or a bridge (such as the PCIe port above it) whose devices include one and no USB controller;
   - **input:** a USB controller or device (controllers, their dongles, Bluetooth), the power button, or HDMI-CEC;
   - **other:** everything else. These are **ignored**: on a Steam Machine, the Wi-Fi port and the i8042 keyboard controller (`serio0`) tick on every wake, whatever caused it.

   `wakeup_count` would be the right counter, since it only moves for events that woke the machine, but on a Steam Machine it stays at 0. So `event_count` is used, which also moves while awake. That's why the snapshot is refreshed every second until the machine sleeps.

3. If only network sources moved, it's a **network wake**. The engine **saves a block record** first (since when, which boot, why), then makes sure the block is in place and starts watching for input.
4. `cecd` becomes active about half a second after waking. With `wake_tv = false` it doesn't wake the TV, and with `allow_standby = false` it doesn't put the machine back to sleep when the TV stays off. When `steamos-manager` calls `Wake()`, D-Bus refuses it with _Access denied_. The TV isn't touched.

#### The block, in two parts

- **D-Bus policy** `/etc/dbus-1/session.d/zz-cec-assist.conf` (or `system.d` if `cecd` is on the system bus): a mandatory `deny` for `Wake` on `cecd`. The bus is told to reload.
- **`cecd` drop-in** `~/.config/cecd/config.d/zz-cec-assist.toml` (only when `cecd` runs as a user service, as on SteamOS 3.10): `wake_tv = false` and `allow_standby = false`. It sorts after `steamos-manager`'s `99-steamos-manager.toml`, where Steam's own settings go, so it wins. `cecd` is told to reload its config. The plugin runs as root, so it writes the file through directory descriptors opened with `O_NOFOLLOW` (a symlink can't redirect it), as the user's file, atomically.

Both were found by testing on a Steam Machine: with only the D-Bus policy, `cecd` still woke the TV by itself, then put the machine back to sleep because the TV didn't answer.

### …a person wakes it

If any input source moved, someone woke it. The engine removes the block straight away. Because `cecd` skipped its own wake while the block was in place, the engine then calls `Wake()` itself, if Steam's own **wake the TV** setting (read from `99-steamos-manager.toml`) is on. `steamos-manager`'s call goes through as well; a second wake is harmless. If both a network card and a person-type source moved, the person wins, so you're never left without a TV.

If no network or input counter moved, the wake is **unknown**. It's treated as a person unless **Leave the TV alone if unsure** is on. The user can override what any source means from the panel.

### …someone sits down after a network wake

While blocking, the backend watches every **physical** input device: controllers, keyboards, mice, and `cecd`'s TV-remote device. Virtual devices, such as Remote Play or Sunshine's virtual controllers, are skipped, so streamed input can't end the block. The first of these ends it:

- a button press or mouse movement (after a 1.5 s grace period, so key-ups from the wake don't count);
- a new physical input device appearing (after 8 s, so devices that reappear after waking don't count);
- Steam reporting controller input. Steam controllers are read by Steam over hidraw, so evdev doesn't see them. The panel's Steam hook reports them instead.

The engine then removes the block, deletes the block record, waits 300 ms and calls `Wake()`: the TV turns on and switches input, just as if the machine had been woken normally.

### …a Steam stream starts

Pressing the Guide button on a phone running Steam Link, while streaming from the Steam Machine, arrives as Steam controller input. Before stream awareness this ended a network-wake block and woke the TV, switching it away from whatever was on (seen on the hardware: `HDMI-CEC restored: Steam: controller input`, then `Wake TV: ok`). Even without a block, Steam itself can ask for the TV when the Guide button is pressed.

The panel listens to `SteamClient.RemotePlay.RegisterForSettingsChanges` and sends the streaming client's name (`strStreamingClientName`, empty when no stream) to `set_streaming`. The engine treats a block as having one or more **causes**, `network` and `stream`:

- A stream starting, with **Don't switch the TV while streaming** on, adds the `stream` cause and installs the block if it isn't there already. If a network wake is already blocking, the cause joins it and the block keeps its start time.
- While streaming, Steam controller input is ignored (logged once per stream). Physical evdev input and the TV remote still end the block as before.
- The stream ending removes its cause. If no cause is left, the block comes off **without** waking the TV: whoever is watching the TV keeps what they were watching. If a network wake is still a cause, the block stays until someone sits down.
- Turning the stream guard or the wake guard off drops only its own cause.

The causes are saved in the block record, so a restart on the same boot restores only the causes whose setting is still on.

### …it sleeps again while blocking

The policy stays in place through the sleep, and the next wake decides again: another network wake keeps blocking, a person wake lifts it.

### …Decky, the plugin or the machine restarts

- **The plugin is updated or turned off in Decky:** it removes the policy and resumes `cecd` before unloading, but keeps the block record.
- **It starts again on the same boot** (the record's boot ID matches): it carries on blocking, so an update mid-stream doesn't suddenly wake the TV.
- **It starts after a reboot,** or the record can't be used: it drops the record, and removes any policy or paused `cecd` left behind by a crash.
- **Uninstalled:** the policy is removed and `cecd` resumed.

### …something goes wrong

| Problem                        | What the engine does                                                                                             |
| ------------------------------ | ---------------------------------------------------------------------------------------------------------------- |
| `cecd` isn't on D-Bus          | Warns. There's nothing to block.                                                                                 |
| The policy can't be installed  | Clears the record, stays idle, warns. The TV may wake, as it would without the plugin.                           |
| The policy can't be removed    | Keeps the record and stays blocking, warns, and retries on the next wake, the next start, or **Turn the TV on**. |
| **Run self-test** gets through | Warns that SteamOS may have changed.                                                                             |
| The delay lock can't be taken  | Warns, and makes the decision just after waking instead.                                                         |
| Anything unexpected            | Logs it and carries on with the next event; one error can't stop it.                                             |

### …another player shares the TV

On HDMI-CEC every device has a logical address. Playback devices (the Steam Machine, an Apple TV, …) can use 4, 8 or 11, and take the first one nobody answers on. The Steam Machine registers again every time the TV turns off or on. If an Apple TV holding address 4 is asleep and doesn't answer at that moment, the Steam Machine takes 4. When the Apple TV wakes it still thinks 4 is its own, so it effectively drops off HDMI-CEC, and its remote can no longer switch the TV. This was seen on a Steam Machine with an LG TV and an Apple TV, after a day of sleep/wake testing with the TV off. Restarting the Apple TV fixed it until the next time.

**Keep other players' remotes working** (on by default, separate from the wake guard) adds a second `cecd` drop-in, `~/.config/cecd/config.d/zz-cec-assist-address.toml`, with `logical_address = "record"`. `cecd` then registers as a recording device, which uses address 1, so it never competes with players. Libraries such as libCEC (Kodi) default to the same type for the same reason. Tested with the LG and Apple TV: each remote switches the TV, the Steam button switches it back, and the TV remote still controls Steam.

The file is added when the plugin starts and the setting is on, and removed only when the setting is turned off or the plugin is uninstalled. Removing it reloads `cecd`, which makes the Steam Machine register again, the very moment it could take address 4, so it's not removed on every unload or update.

## Design decisions

- **Block the TV wake, not CEC.** The policy refuses only `Wake` on `cecd`'s interface or object, and the drop-in only turns off `wake_tv` and `allow_standby`, and only while the block is in place. `cecd` keeps running, so the TV remote and everything else still work. **Pause HDMI-CEC while leaving the TV alone** is an opt-in fallback.
- **When unsure, wake the TV.** A wrongly woken TV is the behaviour you'd have without the plugin. A TV that won't wake when you sit down is worse. So an input source beats the network, unknown wakes count as a person by default, and any failure falls back to the TV waking.
- **One event at a time.** The engine handles events strictly in order, behind a lock, so a quick sleep, wake and button press can never interleave.
- **Save before change.** The block record is saved before the policy is installed, so a crash at any point leaves enough on disk to finish or undo it.
- **All decisions in one place.** `engine.py` contains every rule about _what_ should happen, and nothing about _how_ to touch the machine. That's what lets about 60 scenario tests and thousands of randomized sequences check the decisions without a Steam Machine.
- **Stable frontend methods.** The backend methods the panel calls (`get_state`, `set_setting`, …) must keep their names across versions, because during an update the old frontend may still call the new backend.

## The parts of SteamOS CEC Assist relies on

None of these are officially documented by Valve, so a SteamOS update could change them. Each is used in one place, so a fix would be small:

| What                                                                                                                       | Where                                      | If it changes…                                                                                  |
| -------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------ | ----------------------------------------------------------------------------------------------- |
| `steamos-manager` calling `com.steampowered.CecDaemon1.Daemon1.Wake` on `/com/steampowered/CecDaemon1/Daemon` after resume | `system.py` (`CEC_*`, `POLICY_XML`)        | **Run self-test** warns; the TV wakes after network wakes, as without the plugin                |
| `cecd` reading `~/.config/cecd/config.d/*.toml` in name order (`wake_tv`, `allow_standby`), and `Config1.Reload`           | `system.py` (`CECD_*`, `install_override`) | `cecd` wakes the TV by itself after network wakes                                               |
| `cecd`'s `logical_address = "record"` setting                                                                              | `system.py` (`CECD_ADDRESS`)               | The setting's warning shows; the Steam Machine keeps taking address 4                           |
| `cecd` owning `com.steampowered.CecDaemon1` on the system or session bus                                                   | `system.py` (`Cecd.find`)                  | Warns that `cecd` isn't running                                                                 |
| The D-Bus daemon honouring `context="mandatory"` policies in `/etc/dbus-1/{system,session}.d`                              | `system.py` (`POLICY_DIRS`)                | **Run self-test** warns                                                                         |
| `/sys/class/wakeup/*/{name,wakeup_count,event_count,device}`                                                               | `system.py` (`read_wakeup_sources`)        | Wakes show as unknown; the user can set sources by hand                                         |
| logind's `PrepareForSleep` signal and delay locks                                                                          | `system.py` (`SleepHook`, `watch_sleep`)   | The clock check still catches wakes; the block is added just after waking                       |
| `SteamClient.Input.RegisterForControllerStateChanges` / `RegisterForControllerInputMessages`                               | `src/steam.ts`                             | Steam controllers don't end the block; buttons on other devices and **Turn the TV on** still do |
| `SteamClient.RemotePlay.RegisterForSettingsChanges` (`strStreamingClientName`)                                             | `src/steam.ts` (`onStreamChanged`)         | Streams aren't noticed; the Guide button while streaming can switch the TV again                |

## Working on the code

See **Development** in the [README](README.md#development) for the commands. A good order to read the code:

1. Start with `py_modules/cecassist/engine.py` from `_resume` downwards: that's the heart of it.
2. Read `tests/backend/test_engine.py` next to it. Each test is a short story of one situation, played against `FakeHost` in `tests/backend/conftest.py`, which includes a pretend `steamos-manager` that calls `Wake()` after each resume.
3. Then `system.py`, `main.py`, and the frontend in `src/`.

When changing behavior, add or change a test in `tests/backend/test_engine.py` first, and run the checks. If the stress tests in `tests/backend/test_stress.py` fail, Hypothesis prints the shortest sequence of events that breaks one of CEC Assist's promises. Replay it as a normal test to fix it.

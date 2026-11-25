# CEC Wake Guard

**Leave the TV alone when the network wakes your Steam Machine.**

CEC Wake Guard is a [Decky Loader](https://decky.xyz) plugin for the Steam Machine. When the machine is woken over the network (Wake-on-LAN), for example to stream a game to your phone or another room, it stops HDMI-CEC from turning the TV on and switching it to the Steam Machine's input. Wakes from a controller, the power button or the TV remote work exactly as before.

## Why

SteamOS turns the TV on after **every** wake. About three seconds after the machine wakes, `steamos-manager` asks Valve's CEC service (`cecd`) to wake the TV, which turns it on and switches its input. It does this even if "wake TV" is turned off ([ValveSoftware/SteamOS#2951](https://github.com/ValveSoftware/SteamOS/issues/2951)).

That's what you want when you pick up a controller. It isn't what you want when a phone or a Steam Deck in another room wakes the machine to stream: the TV in the living room comes on and takes over whatever someone was watching.

Turning HDMI-CEC off fixes that, but then the TV never wakes, and the TV remote no longer controls Steam. CEC Wake Guard blocks only that one wake request, and only after a network wake.

## Features

- **Tells network wakes from everything else.** It reads the kernel's wakeup counters to see which device woke the machine. A network card with Wake-on-LAN on means a network wake; a controller, USB device, power button or the TV remote means a person. Devices that tick on every wake are ignored.
- **Blocks only the TV wake.** HDMI-CEC keeps working: the TV remote still controls Steam. While blocking, the machine also stays awake when the TV is off, so a stream isn't cut short.
- **Wakes the TV when someone sits down.** After a network wake, the first button press, a controller connecting, or Steam seeing controller input restores HDMI-CEC and turns the TV on. Remote Play and Moonlight input doesn't count.
- **Nothing to set up.** It works out which devices are network cards from the device tree. If your machine reports wakes differently, you can tell it what a source means in the panel.
- **Keeps other players working.** SteamOS registers the Steam Machine on HDMI-CEC as a playback device, so it can take address 4 while an Apple TV (or another player) is asleep. That player then drops off HDMI-CEC and its remote stops switching the TV. **Keep address 4 free** (on by default) registers the Steam Machine as a recording device instead, as Kodi does, so they never collide.
- **Safe across restarts.** If Decky or the plugin restarts while blocking, it carries on. After a reboot, or when it's turned off, updated or uninstalled, HDMI-CEC is back to normal.

## Install

CEC Wake Guard isn't in the Decky Plugin Store. Install it from a URL:

1. In Decky's settings (Quick Access Menu → Decky tab → gear icon), turn on **Developer mode**.
2. In the **Developer** section, choose **Install Plugin from URL** and enter:
   ```
   https://github.com/murphmar/decky-cec-wake-guard/releases/latest/download/cec-wake-guard.zip
   ```
3. Confirm the install prompt. CEC Wake Guard asks for root access (see [Safety](#safety)).

## Use

There's nothing to do: wake the machine over the network as usual, and the TV stays as it was.

Open **CEC Wake Guard** in the Quick Access Menu to see:

- **Status:** whether it's currently leaving the TV alone, and since when. **Restore HDMI-CEC and wake the TV** ends that straight away.
- **Last wake:** what woke the machine last time and what each wakeup source counted as. If it got it wrong, pick what that source means: **Network**, **Person** or **Ignore**.
- **Wake the TV again when…:** which kinds of input end the block, and whether to turn the TV on then.

### First time

1. Press **Test the block** (under **Advanced**). It should say _Block works_. If it doesn't, please [open an issue](https://github.com/murphmar/decky-cec-wake-guard/issues/new/choose).
2. Put the machine to sleep, switch the TV to another input, and wake the machine over the network.
3. The TV should stay as it was. Open the panel: **Last wake** should say _Network wake_ and list your network card, or the PCIe port it sits behind.

If it says _Couldn't tell what woke it_, or shows a source it counted as a person, set that source to **Network** and try again.

### Other HDMI devices

**Keep address 4 free** is separate from the wake guard and on by default. If an Apple TV's (or other player's) remote stopped switching the TV to it before you installed the plugin, restart that player once: it then takes its address back.

### Good to know

- **Steam controllers** are read by Steam itself, so the plugin learns about them from Steam (**Steam sees controller input**). If input streamed from another device ever ends the block, turn that off. Then press a button on the controller after turning it on, or use **Restore** in the panel.
- **When unsure, it wakes the TV.** If both a network card and a controller (or other input) moved, or neither did, it treats the wake as a person's. You can change the second case with **Leave the TV alone if unsure**.
- **Also pause cecd** is a fallback for TVs that still switch input after a network wake. It pauses `cecd` while blocking, so the TV remote won't control Steam until the block ends.

### Warnings

| Warning                           | What it means                                                                                             |
| --------------------------------- | --------------------------------------------------------------------------------------------------------- |
| cecd isn't running                | HDMI-CEC is off in Steam's settings, or SteamOS changed. There's nothing to block.                        |
| Couldn't block the TV wake        | The D-Bus block couldn't be added. The TV may turn on after network wakes.                                |
| The block didn't stop a test wake | **Test the block** got through. A SteamOS update may have changed how CEC works.                          |
| Couldn't restore the TV wake      | The block couldn't be removed. Press **Restore**; it's also retried on the next wake and the next start.  |
| Couldn't hook into sleep          | The block is added just after waking instead of before sleeping. It still works, with less timing margin. |

## How it works

When the machine wakes, CEC Wake Guard compares the kernel's wakeup counters with how they were before it slept. If a network device woke it, it blocks the TV wake in both places SteamOS does it: a D-Bus policy refuses `steamos-manager`'s `Wake` request to `cecd`, and a small drop-in config turns off `cecd`'s own wake-the-TV and sleep-when-the-TV-is-off settings. Nothing else about HDMI-CEC changes, and your Steam settings stay as they are. When someone uses the machine, it removes both and wakes the TV itself.

[ARCHITECTURE.md](ARCHITECTURE.md) describes the code in detail. The SteamOS parts it relies on aren't officially documented, so an update could break something. If that happens, it shows a warning, and the worst case is the TV waking as it did before.

## Safety

CEC Wake Guard needs root, because blocking a D-Bus call means adding a policy file under `/etc/dbus-1`. It runs no programs except `busctl`, `systemd-inhibit` and `pgrep`, never uses a shell, writes only its settings file, that policy file and two `cecd` drop-ins in your home folder, and doesn't use the network. An automated check enforces all of this on every build. See [SECURITY.md](SECURITY.md).

## How this was made

CEC Wake Guard was built by Mark with an AI coding assistant (Claude, by Anthropic), which wrote most of the code under Mark's direction and review, following the same approach as [Gaugeshift](https://github.com/murphmar/decky-gaugeshift). For that reason it isn't eligible for the Decky Plugin Store, which doesn't accept AI-written code.

To make it trustworthy anyway:

- **About 160 automated tests** run on every change, including randomized stress tests and a test against a real D-Bus daemon. The tests were also run against deliberately broken versions of the code to confirm they catch real bugs. See [docs/TESTING.md](docs/TESTING.md).
- **Each release is tested on real hardware** against a written checklist, with the results published.
- **Its permissions are limited** and checked automatically. See [Safety](#safety).
- **The code is documented** for review and maintenance. See [ARCHITECTURE.md](ARCHITECTURE.md).

## Support

- **Last tested on:** not yet tested on hardware. See the [test results](docs/TESTING.md#results).
- **Problems:** use the [bug report form](https://github.com/murphmar/decky-cec-wake-guard/issues/new/choose), and attach the plugin's log and what the **Last wake** section showed.
- **Security issues:** see [SECURITY.md](SECURITY.md#reporting-a-security-problem).

## Development

Requirements: Node.js 22, Python 3.11+, `zip`, and (for the real-bus test) `dbus-daemon` and `busctl`. Run `corepack enable` once so `pnpm` matches the version pinned in `package.json`.

```sh
pnpm install
pnpm check            # types, formatting, tests with coverage, build, safety check, audit
pip install pytest pytest-cov pytest-timeout ruff hypothesis dbus-next
ruff check . && pytest tests/backend --cov=main --cov=wakeguard
./package.sh          # writes out/cec-wake-guard.zip
```

- `py_modules/wakeguard/engine.py` makes all the decisions and doesn't touch the machine. It's tested in `tests/backend` against a simulated machine.
- `py_modules/wakeguard/system.py` talks to sysfs, D-Bus, input devices and logind. `main.py` connects it to the engine and to Decky.
- `src/` is the Quick Access panel, and the Steam hook for controller input.
- `scripts/replay_wakes.py` shows how a machine's wakes are classified, from recorded wakeup counters. `scripts/cef_eval.py` runs one expression in Steam's UI through the local debugger port; during development it's used to ask Decky to install a build (`DeckyBackend.call('utilities/install_plugin', 'file:///…/cec-wake-guard.zip', …)`), which shows Decky's normal install prompt.

Every push and pull request runs all checks. To release, add the version to `CHANGELOG.md`, update `version` in `package.json`, and push a matching tag such as `v0.1.0`.

## License

BSD 3-Clause. See [LICENSE](LICENSE). Based on the [Decky plugin template](https://github.com/SteamDeckHomebrew/decky-plugin-template).

Not affiliated with or endorsed by Valve. Steam, Steam Machine and SteamOS are trademarks of Valve Corporation.

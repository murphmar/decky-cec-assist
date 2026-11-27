# Security and safety

CEC Assist changes how the Steam Machine registers on HDMI-CEC (as a recording device, so it can't take another player's address), and after a network wake it blocks SteamOS from waking the TV. Unlike Gaugeshift, it needs **root** for the second part. This page lists everything it touches, what it can't do, and how you can check both for yourself.

## Why it needs root

The TV wake is a D-Bus call from `steamos-manager` (which runs as root) to `cecd`. The only way to refuse that call without replacing system components is a D-Bus policy file in `/etc/dbus-1/`, which only root can write. Reading input devices in `/dev/input`, pausing `cecd` (an option that's off by default) and holding a logind sleep lock also need it.

## What CEC Assist touches

| What                                                                                        | How                                                                                                                                                                                               | Why                                                                                                                        |
| ------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| `/etc/dbus-1/system.d/zz-cec-assist.conf` (or `session.d`, if `cecd` is on the session bus) | Writes it while blocking, deletes it afterwards; asks D-Bus to reload (`ReloadConfig`)                                                                                                            | The block itself: denies `Wake` on `cecd`, and nothing else                                                                |
| `~/.config/cecd/config.d/zz-cec-assist.toml`                                                | Writes it while blocking (as your user's file, never following symlinks), deletes it afterwards; asks `cecd` to reload                                                                            | Turns off `cecd`'s own TV wake (`wake_tv`) and sleep-when-the-TV-is-off (`allow_standby`) while blocking, and nothing else |
| `~/.config/cecd/config.d/zz-cec-assist-address.toml`                                        | Writes it while **Don't interfere with other players** is on (as your user's file, never following symlinks); deletes it when the setting is turned off or the plugin is uninstalled              | Makes `cecd` register as a recording device (CEC address 1), so it can't take another player's address, and nothing else   |
| `cecd` on D-Bus (`com.steampowered.CecDaemon1`)                                             | Checks it's there; calls `Wake` to turn the TV on when someone sits down, or from the panel                                                                                                       | To find it and to wake the TV                                                                                              |
| The `cecd` process                                                                          | Finds its PID; pauses and resumes it **only** if **Pause HDMI-CEC while leaving the TV alone** is on                                                                                              | A fallback for TVs that still switch input                                                                                 |
| `/sys/class/wakeup`, `/sys/class/net`, `/sys/bus/usb`, `/sys/class/input`, boot ID          | **Reads** only                                                                                                                                                                                    | To tell what woke the machine, and which input devices are physical                                                        |
| `/dev/input/event*`                                                                         | **Reads** only, while blocking                                                                                                                                                                    | To notice someone pressing a button                                                                                        |
| logind                                                                                      | Holds a sleep _delay_ lock (`systemd-inhibit --mode=delay … tail --pid=<plugin>`, so the lock ends with the plugin); listens for `PrepareForSleep`; ends its own leftover locks from earlier runs | To add the block before sleeping. It never prevents or delays sleep beyond logind's limit                                  |
| Steam's controller input (`SteamClient.Input`)                                              | Listens, while blocking                                                                                                                                                                           | Steam controllers aren't visible to the backend                                                                            |
| Steam's Remote Play status (`SteamClient.RemotePlay`)                                       | Listens                                                                                                                                                                                           | To know when a Steam stream is running, so the TV is left alone during it                                                  |
| `~/homebrew/settings/cec-assist/config.json`                                                | Reads and writes                                                                                                                                                                                  | Your settings, and the record of an active block                                                                           |
| `~/homebrew/logs/cec-assist/`                                                               | Writes (through Decky)                                                                                                                                                                            | Its own log, for troubleshooting                                                                                           |

On upgrade it also deletes the files CEC Wake Guard (this plugin's earlier name) wrote, `zz-cec-wake-guard.conf` and `zz-cec-wake-guard*.toml`, and ends CEC Wake Guard's leftover sleep lock. Those file names are pinned by the safety check.

That's the complete list.

## What CEC Assist can't do

- **Only three programs.** It can run `busctl`, `systemd-inhibit` and `pgrep`, and nothing else. They're run directly, never through a shell, and a runtime check refuses anything else.
- **Writes only four files:** its settings file, the policy file and the two `cecd` drop-ins above. The policy file contains only `deny` rules, and only for `cecd`'s `Wake`. The wake drop-in only ever sets `wake_tv = false` and `allow_standby = false`; the address drop-in only ever sets `logical_address = "record"`.
- **No network access.** No code sends or receives anything over the network, and it contains no URLs apart from standard XML identifiers.
- **No downloaded or generated code.** Everything that runs is in the release zip.
- **No binaries.** The plugin is plain JavaScript and Python that you can read.

`scripts/check_safety.py` checks all of these in the source code and in the built bundle, and fails the build on GitHub if any of them stops being true. For example, it fails if:

- `plugin.json` asks for anything but root;
- a backend file imports a module that isn't on its list;
- a program is run anywhere except the two allow-listed functions, or the list of programs grows, or `shell=` appears;
- a file is created, written, replaced, deleted or given an owner anywhere except the writers for those three files;
- a drop-in ever sets anything else, or moves out of `~/.config/cecd/config.d`;
- the policy file ever contains an `allow` rule, or a rule for anything but `cecd`'s `Wake`;
- a network call or URL appears;
- the frontend calls a backend method that isn't on the approved list.

## Why it can't break your system

- **The worst case is the old behaviour.** If anything goes wrong, the TV wakes on every wake, exactly as SteamOS does without the plugin. Every failure path is designed to end there.
- **It only blocks the TV wake.** `cecd` keeps running, so HDMI-CEC still works: the TV remote, and waking the TV from the panel. Your Steam settings aren't changed: the drop-in sits beside them and is removed when the block ends.
- **Every block is undone:**
  - When someone uses the machine, on any wake a person caused, when you turn it off, and when it's disabled, updated or uninstalled.
  - After a reboot, a block left behind by a crash is removed at start-up.
  - If removing it ever fails, the panel says so and it's retried.
- **It's safe to remove by hand.** Deleting `/etc/dbus-1/session.d/zz-cec-assist.conf` and `~/.config/cecd/config.d/zz-cec-assist*.toml`, then rebooting, restores everything.

## How it's checked

On every change, GitHub runs:

- **Type checking, formatting and linting** for the TypeScript and Python code.
- **About 140 backend tests**, on Python 3.11 and 3.14, with minimum coverage enforced:
  - Every scenario we know of: network and person wakes, input, restarts, reboots, and the block failing to install or come off.
  - **Randomized stress tests** (Hypothesis): 10,000 random sequences of events, checking after every step that a network wake leaves the TV alone, every other wake turns it on, and nothing is left blocked or paused.
  - **A real D-Bus test:** the policy file is loaded into a real `dbus-daemon`, and `Wake` must be refused while every other call still works.
  - To make sure the tests work, we deliberately broke the code in eight ways. The tests caught every one.
- **About 20 frontend tests.**
- **The safety check** described above.
- **A dependency audit** for known vulnerabilities, plus GitHub's **CodeQL** code scanning every week and on every change.

Dependabot keeps dependencies up to date. All GitHub Actions used by the build are pinned to exact commits.

[docs/TESTING.md](docs/TESTING.md) has the hardware test checklist and its results for each release.

## Verifying a download

Every release is built by GitHub Actions from the tagged source code, never on someone's own computer. GitHub signs a record of how each zip was built. To check that a download matches the source code of its release:

```sh
gh attestation verify cec-assist.zip --repo murphmar/decky-cec-assist
sha256sum -c SHA256SUMS   # with SHA256SUMS from the same release
```

## Reporting a security problem

Please don't open a public issue for a security problem. Use GitHub's **private vulnerability reporting** instead: open the repository's **Security** tab and choose **Report a vulnerability**.

```text
____ ___ ____    _  _ ____ ____    ___  ____ _ _  _ ____ ____    ____ ___ ____ ___ _ ____ _  _
|___  |  |    __ |\/| |__| |    __ |  \ |__/ | |  | |___ |__/ __ [__   |  |__|  |  | |  | |\ |
|     |  |___    |  | |  | |___    |__/ |  \ |  \/  |___ |  \    ___]  |  |  |  |  | |__| | \|
```

# ftc-mac-driver-station

![platform: macOS](https://img.shields.io/badge/platform-macOS-lightgrey?logo=apple)
![python: 3.12](https://img.shields.io/badge/python-3.12-blue?logo=python&logoColor=white)
![FTC SDK: 11.1 | 12.0](https://img.shields.io/badge/FTC%20SDK-11.1%20%7C%2012.0-orange)
[![license: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A Mac app that speaks the FTC Driver Station protocol, so you can drive your robot during practice
with any game controller, with no Driver Station phone or Driver Hub. The robot sees a normal
Driver Station: `gamepad1` and `gamepad2`, INIT / START / STOP, telemetry and `gamepad.rumble()`
all work, and you don't change any robot code.

> [!IMPORTANT]
> **For practice only.** Competitions require the official Driver Station app on a legal
> device. Don't bring this to a match.

> [!NOTE]
> Unofficial and community-made. Not affiliated with, endorsed by or sponsored by *FIRST*®.
> *FIRST*® Tech Challenge is a trademark of *FIRST*.

| Part | What you get | How |
| --- | --- | --- |
| Gamepads | `gamepad1` and `gamepad2` from almost any controller | SDL's controller database, sent to the robot every 40 ms |
| OpModes | OpMode list, INIT, START, STOP | Driver Station commands, resent until the robot acknowledges them |
| Telemetry | Telemetry lines, battery voltage, errors and warnings | Read from the robot's telemetry packets |
| Rumble | `gamepad.rumble()` on your real controller | The robot's rumble commands, played through SDL |
| Practice timer | A 2:00 countdown with beeps and rumble cues | Runs on the Mac only, never touches the robot |
| Safety | Neutral input when the app stalls or a controller drops | See [Safety](#safety) |

Tested against: FTC SDK 11.1 and 12.0 (Driver Station protocol v124)\
Platform: macOS only, for now\
App code: `macds/`\
Tests: `tests/`

## Install

You need Python 3. It's tested with 3.12: `brew install python@3.12` if you don't have it.
Clone or download this repository, then from its folder:

```bash
./run.sh
```

The first run creates `.venv` and installs [pygame-ce](https://pyga.me), the only dependency.
After that it starts straight away. Pick the command for your Robot Controller:

| Robot Controller | Command | Robot address |
| --- | --- | --- |
| REV Control Hub | `./run.sh` | `192.168.43.1` |
| Android phone (Wi-Fi Direct) | `./run.sh --robot 192.168.49.1` | `192.168.49.1` |

Every Control Hub uses the same address on its own Wi-Fi network, and so does every phone Robot
Controller, so these work for any team.

To start it from any folder by typing `macds`, add an alias with the real path to the folder:

```bash
echo 'alias macds="$HOME/path/to/ftc-mac-driver-station/run.sh"' >> ~/.zshrc && source ~/.zshrc
```

## Quick start

1. **Turn off the official Driver Station.** Close the DS app, or switch off the Driver Hub. The
   robot accepts only one Driver Station at a time.
2. **Join the robot's Wi-Fi** on your Mac, for example `1234-RC`.
3. **Start the app.** When the header turns green and says "Connected", the robot can see you.
   If macOS asks whether "Python" may accept incoming network connections, click **Allow**.
4. **Assign your controller.** Hold **START + A** for `gamepad1`, or **START + B** for
   `gamepad2`, as on the real Driver Station.
5. **Pick an OpMode**, press **INIT**, then **START**.

## Controls

Click the buttons in the window, or use the keyboard:

| Key | Action |
| --- | --- |
| Enter | INIT, or START if the OpMode is initialized |
| Space / Esc | STOP |
| Up / Down | Move the OpMode selection |
| Tab | Switch between the TeleOp and Autonomous lists |
| R | Ask the robot for its OpMode list again |
| T | Practice timer: start / pause / resume |
| Delete | Practice timer: reset |
| Cmd+Q | Quit. This stops the running OpMode first. |

## Practice timer

A countdown under the INIT/START button that works like a phone timer. Use the **Start**,
**Pause**/**Resume** and **Reset** buttons, or press **T** and **Delete**.

| When | Cue |
| --- | --- |
| Start | A beep |
| 30 s left | A double beep, a short controller rumble, and the clock turns yellow |
| 10 s left | The clock turns red |
| 0:00 | A long tone, a longer rumble, and "Time's up" |
| After time's up | Start runs it again from the beginning |

**The timer never touches the robot.** It doesn't start or stop OpModes, and starting or stopping
an OpMode doesn't affect it. At 0:00 the robot keeps running.

## Options

| Option | Default | Purpose |
| --- | --- | --- |
| `--robot IP` | `192.168.43.1` | Robot Controller address |
| `--deadzone N` | `0.08` | Joystick deadzone, from 0 to 1 |
| `--auto-assign` | off | Make the first controller `gamepad1` without START + A |
| `--timer-seconds N` | `120` | Practice timer length |

For example: `./run.sh --robot 192.168.49.1 --timer-seconds 150`

## Safety

| Event | What happens |
| --- | --- |
| The app freezes or crashes | The robot stops the OpMode after 2 s without packets. This is the FTC SDK's own timeout, so it doesn't depend on the app. |
| The window stalls for over 250 ms | The robot gets neutral gamepads, not the last stick position. macOS can stall the window while you drag it. |
| A controller disconnects | The robot gets neutral input for 1 s, then nothing |
| You quit the app | It stops the running OpMode first |
| The Mac sleeps or you close the lid | The robot loses the connection and stops the OpMode after 2 s |

Keep a hand near the controller, and keep the robot on blocks the first time you try it.

**What this app can't do.** It isn't legal at competitions. It also has no autonomous 30 s timer,
gamepad LED effects, hardware configuration, Program & Manage or firmware updates. Use the
official Driver Station for those.

## Troubleshooting

| The app shows | Cause | Fix |
| --- | --- | --- |
| "Searching for robot at …" | The Mac isn't on the robot's Wi-Fi, the robot is off, the address is wrong, a VPN is on, or the firewall blocked Python | Join the robot's Wi-Fi, check the address, turn off the VPN, or allow Python in **System Settings → Network → Firewall → Options** |
| "Another Driver Station is connected" | The official Driver Station is still connected | Close the DS app or turn off the Driver Hub, then wait a few seconds |
| "Can't open UDP port 20884" | Another copy of the app is running | Quit it |
| "Robot SDK not supported" | The robot uses a different protocol version | See [Compatibility](#compatibility) |
| No controller | It isn't connected, or isn't assigned yet | Check **System Settings → Bluetooth** or use a USB cable, then hold **START + A** |
| Empty OpMode list | The list hasn't arrived yet | Press **R** |

## Why not the FTC Dashboard gamepad?

- **It drops out in the background.** Dashboard reads the controller only while its browser tab
  is drawing. If the tab is hidden or in the background, the robot zeroes the gamepad after
  500 ms. This app keeps reading the controller when its window isn't focused.
- **It supports fewer controllers.** Dashboard ignores controllers the browser doesn't map as
  "standard". This app maps most controllers to one layout.
- **It can't drive alongside a Driver Station.** This app *is* the Driver Station, so you can
  still use Dashboard for config and graphs at the same time.

## How it works

The official Driver Station and the robot talk over UDP port 20884 using a protocol the SDK calls
Robocol. This app sends and reads the same packets:

| Packet | Direction | When | Carries |
| --- | --- | --- | --- |
| Peer discovery | Mac → robot | Every 1 s | Protocol and SDK version. The robot's reply accepts or refuses the Mac. |
| Heartbeat | Mac → robot, echoed back | Every 100 ms | Timestamps for the ping time, and the robot's state |
| Gamepad | Mac → robot | Every 40 ms | Sticks, triggers, buttons and touchpad for each assigned gamepad |
| Command | Both ways | When needed, resent every 200 ms until acknowledged | INIT, START, STOP, the OpMode list, robot state, rumble |
| Telemetry | Robot → Mac | When the robot sends it | Telemetry lines, battery voltage, errors and warnings |

| File | Contents |
| --- | --- |
| `macds/robocol.py` | Packet formats |
| `macds/client.py` | Network threads: discovery, heartbeats, gamepads, command acks, robot state |
| `macds/controllers.py` | Reading controllers, START + A/B assignment, deadzone, rumble |
| `macds/app.py` | Window and main loop |
| `macds/timer.py` | Practice timer and its beeps |
| `macds/macos.py` | Stops App Nap from slowing the app down in the background |

## Compatibility

Checked byte-for-byte against FTC SDK 11.1 and 12.0. Both use Driver Station protocol version
124. Other SDK versions that use protocol version 124 should also work. If the robot reports a
different version, the app shows "Robot SDK not supported" instead of sending anything.

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

| Test | Checks | Needs |
| --- | --- | --- |
| `test_client.py` | The whole client against a fake robot on localhost | Nothing extra |
| `test_timer.py` | The practice timer, and that it never sends anything to the robot | Nothing extra |
| `test_wire.py` | Every packet byte-for-byte against the real FTC SDK, both directions | Java (Android Studio's is found automatically), `RobotCore` in your Gradle cache, and the Android SDK's `android.jar`. Skipped if any is missing. |

`RobotCore` is in your Gradle cache if you've built an FTC robot project on this Mac. To check a
different SDK version, set `FTC_SDK_VERSION`, for example `FTC_SDK_VERSION=11.1.0`. Rerun
`test_wire.py` whenever FIRST releases a new SDK: if it fails, the protocol changed.

## License

[MIT](LICENSE). You can use, copy, change and share this code, including in your own projects,
as long as you keep the copyright notice. It comes with no warranty.

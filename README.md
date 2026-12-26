# Steam Deck Controller

Use your Steam Deck as a controller, over a USB cable or Bluetooth:

- as a **Steam Controller (2026)**, an **Xbox** controller or a **DualSense** for your PC
- as a **Switch Pro Controller** for your Nintendo Switch

The PC or the console sees the real controller: nothing has to be installed there.
Xbox and PlayStation consoles are not supported, see [Limits](#limits).

![The app: choose a controller at the top and how to connect it at the bottom](docs/start.png)

- Sticks, buttons, triggers and rumble with every controller, gyro with all but the Xbox one
- As a DualSense, the Deck's trackpads are its touchpad
- As a Steam Controller also the trackpads with their haptics, analog triggers, L4/L5/R4/R5, the controller's
  own tunes, and audio streams for the haptic motors, played as notes
- Steam can find it: *Ping* in Steam's controller settings makes the Deck ring and light up
- Shows on the Deck which controls are in use, and how long its battery will last
- Dark screen and automatic turning off to save the battery
- Mouse and keyboard emulation while Steam is not running on the PC
- Works in desktop mode and game mode, with artwork for your Steam library
- In your system's language: English, Deutsch, Español, Français, 日本語, Polski, Português,
  Русский, Українська, 中文

## Install

On the Deck, switch to desktop mode (STEAM → Power → Switch to Desktop), then either:

- **With the mouse:** download
  [install-steam-deck-controller.desktop](https://github.com/anomalisfree/SteamDeckController/releases/latest/download/install-steam-deck-controller.desktop),
  open it and choose to continue or execute; or
- **In Konsole:**

  ```bash
  curl -fsSL https://github.com/anomalisfree/SteamDeckController/releases/latest/download/get.sh | bash
  ```

The installer asks for your Deck password. If you never set one, it helps you to choose it.
Afterwards the app is in the application menu and in your Steam library. Run the same installer
again to update.

## Connect

Choose the controller at the top of the app. While it is connected, the Deck's controls belong to
the PC or the console. The touchscreen still works on the Deck. **To take the controls back, hold
STEAM + ••• for three seconds** or tap *Turn off*.

Headphones and other Bluetooth devices of the Deck are disconnected while Bluetooth is on in the
app; turning it off, or a restart, brings them back.

### PC, over Bluetooth

1. Tap **Bluetooth** in the app. The first time, pairing opens for three minutes; later,
   *Pair a new PC* opens it again.
2. On the PC, add the Bluetooth device **Steam Controller**, **Xbox Wireless Controller** or
   **DualSense Wireless Controller**.

Each controller is a separate device for the PC: pair each one once, then switch between them in
the app. The PC reconnects by itself. If it no longer connects, or connects without any input,
remove that controller from the PC's Bluetooth devices and pair again.

### Nintendo Switch, over Bluetooth

![As a Switch Pro Controller](docs/switch.png)

1. On the Switch, open **Controllers → Change Grip/Order**.
2. Tap **Bluetooth** in the app. The first time, pairing opens for three minutes; later,
   *Pair a new Switch* opens it again.

From then on, wake the Switch and tap **Bluetooth** to connect.

STEAM is HOME, ••• is the capture button, and the View and Menu buttons are − and +. A, B, X and Y
follow their labels, or their places on a Switch controller: choose it in the app.

### USB cable

The Deck's USB-C port has to be allowed to act as a device, once:

1. Turn the Deck off, hold **Volume Up** and press the power button.
2. Setup Utility → Advanced → USB Configuration → **USB Dual Role Device: DRD**.
3. Save and start the Deck, connect it to the PC or the Switch dock with a USB data cable, and tap
   **USB cable**.
4. For the Switch, turn on *Pro Controller Wired Communication* in its System Settings →
   Controllers and Sensors. Otherwise it uses the cable only for charging and pairing.

## In the app

![Connected: the controls in use light up](docs/connected.png)

Tap a setting to change it:

- **A, B, X, Y buttons** (Switch): as printed on the Deck, or as placed on a Switch controller.
- **Holding the grips** (Steam Controller): what the PC is told about the grip sensors, which the Deck does not have.
  *When touched*: a finger on a stick or trackpad counts as holding that side.
- **When the app opens:** wait, or connect the way you did last time.
- **Turn off if unused:** gives the controls back after a time without input, so the Deck can sleep.
- **Brightness** of the Deck's screen.
- **Screen off if untouched**, or right now. The controls keep working; a touch wakes the screen.

## Performance

Measured as a Steam Controller on a Steam Deck LCD with SteamOS 3.9 and a Windows 11 PC. No reports were lost.

| | Reports | How often the PC receives data |
|---|---|---|
| USB | 250 per second | every 4 ms, as fast as the Deck's controls are read |
| Bluetooth | 250 per second | every 7.5 ms, the shortest interval of ordinary Bluetooth LE |

Sending 250 reports per second over Bluetooth instead of 125 leaves the PC with a newer state in
each interval: it was 5.6 ms old on average instead of 8 to 10 ms, not counting the constant part
of the delay, which this measurement cannot see.

The app's own window hardly matters: it uses under 1 % of one processor core while nothing moves.
The Deck draws about 6 W from its battery at full brightness and 4.5 W with the screen off.

## Settings and command line

More settings, with explanations, are in `/etc/steamdeck-controller.conf`. For example,
`autostart = bluetooth` turns Bluetooth on when the Deck starts.

```
~/.local/bin/sdcontroller usb | bluetooth | pair | off | status
~/.local/bin/sdcontroller controller steam | xbox | dualsense | switch
journalctl -u steamdeck-controller -f
```

Remove the app with `sudo /opt/steamdeck-controller/uninstall.sh`.

## Limits

Xbox and PlayStation consoles:

- The Xbox and DualSense controllers are for PCs only. These consoles ask a controller to prove
  that it is licensed, which takes a chip that the Deck does not have. Xbox consoles also have no
  Bluetooth.

Nintendo Switch:

- Tested with the first Switch, over Bluetooth and USB. The Switch 2 is not tested yet.
- No amiibo: the Deck cannot read them.
- The trackpads and L4/L5/R4/R5 do nothing, as the Pro Controller does not have them.

Xbox controller and DualSense, on a PC:

- Tested with Windows 11, over USB and Bluetooth.
- Over USB the Xbox controller is a wired Xbox 360 one, which games know just as well.
- No adaptive triggers, speaker or microphone of the DualSense: the Deck has nothing like them.

Steam Controller:

- The Deck has no grip sensors. A finger on a stick or trackpad counts as holding the grips.
- The Deck's motors cannot play samples. An audio stream for them becomes one note per side every
  40 ms, so effects can be felt but music is hardly recognisable. Notes below 110 Hz, which the
  motors hardly play, are raised by one or two octaves.
- Of the settings Steam stores in a controller, only those for haptics and the trackpads' own
  click reach the Deck's hardware.
- The recorded scream of a falling controller is only imitated.
- Firmware updates and calibration are never passed on to the Deck's hardware.
- The wireless Puck is not emulated.

## How it works

A small root service takes the Deck's built-in controller from the kernel while a PC is attached.
It presents a USB HID gadget through FunctionFS (raw gadget as an Xbox controller), or Bluetooth HID through BlueZ (over GATT as a
Steam or Xbox controller, classic as a DualSense or Switch Pro Controller), with the reports of the real controller. The app talks to it over a local socket that only you can use.
Everything is plain Python from the standard library, plus GTK 4 for the window; SteamOS already
has both, so nothing is added to the system image.

Run the tests with `python3 -m unittest`. `tools/build_release.sh` builds the files of a release.

## Credits

The protocol was worked out from public sources: [SDL](https://github.com/libsdl-org/SDL),
the Linux `hid-steam` driver, [BlueZ](https://www.bluez.org),
[sc2-research](https://github.com/CouchTurtle/sc2-research),
[steam-controller-stuff](https://github.com/iczero/steam-controller-stuff), HIDMaestro,
Windecks and [sc26re](https://github.com/mwdmwd/sc26re); for the Switch
[Nintendo_Switch_Reverse_Engineering](https://github.com/dekuNukem/Nintendo_Switch_Reverse_Engineering),
[NXBT](https://github.com/Brikwerk/nxbt) and
[MissionControl](https://github.com/ndeadly/MissionControl).

This is an unofficial project, not affiliated with or endorsed by Valve, Nintendo,
Microsoft or Sony. Steam, Steam Deck
and Steam Controller are trademarks of Valve Corporation, Nintendo Switch is a trademark of
Nintendo, Xbox of Microsoft, DualSense and PlayStation of Sony. The controllers' USB identifiers are used only for compatibility. [MIT license](LICENSE).

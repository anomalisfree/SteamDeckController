# Steam Deck Controller

Use your Steam Deck as a **Steam Controller (2026)** for your PC, over a USB cable or Bluetooth.
Steam on the PC sees a real Steam Controller: nothing has to be installed there.

![The app: the left trackpad turns on USB, the right one Bluetooth](docs/start.png)

- Both sticks and trackpads, all buttons including L4/L5/R4/R5, analog triggers, gyro
- Rumble, trackpad haptics and the controller's own tunes, battery level
- Plays audio streams for the haptic motors, as notes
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

While a PC is connected, the Deck's controls belong to the PC. The touchscreen still works on
the Deck. **To take the controls back, hold STEAM + ••• for three seconds** or tap *Turn off*.

### Bluetooth

1. If the Deck is already paired with this PC, remove it there first.
2. Tap **Bluetooth** in the app. The first time, pairing opens for three minutes; later,
   *Pair a new PC* opens it again.
3. On the PC, add the Bluetooth device **Steam Controller**.

From then on the PC reconnects by itself. Headphones and other Bluetooth devices of the Deck are
disconnected while this mode is on; turning it off, or a restart, brings them back.

If the PC no longer connects, or connects without any input, remove *Steam Controller* from the
PC's Bluetooth devices and pair again.

### USB

The Deck's USB-C port has to be allowed to act as a device, once:

1. Turn the Deck off, hold **Volume Up** and press the power button.
2. Setup Utility → Advanced → USB Configuration → **USB Dual Role Device: DRD**.
3. Save and start the Deck, connect it to the PC with a USB-C data cable, and tap **USB cable**.

## In the app

![Connected: the controls in use light up](docs/connected.png)

Tap a setting to change it:

- **Holding the grips:** what the PC is told about the grip sensors, which the Deck does not have.
  *When touched*: a finger on a stick or trackpad counts as holding that side.
- **When the app opens:** wait, or connect the way you did last time.
- **Turn off if unused:** gives the controls back after a time without input, so the Deck can sleep.
- **Brightness** of the Deck's screen.
- **Screen off if untouched**, or right now. The controls keep working; a touch wakes the screen.

## Performance

Measured on a Steam Deck LCD with SteamOS 3.9 and a Windows 11 PC. No reports were lost.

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
journalctl -u steamdeck-controller -f
```

Remove the app with `sudo /opt/steamdeck-controller/uninstall.sh`.

## Limits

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
It presents a USB HID gadget through FunctionFS, or HID over GATT through BlueZ, with the reports
of the real controller. The app talks to it over a local socket that only you can use.
Everything is plain Python from the standard library, plus GTK 4 for the window; SteamOS already
has both, so nothing is added to the system image.

Run the tests with `python3 -m unittest`. `tools/build_release.sh` builds the files of a release.

## Credits

The protocol was worked out from public sources: [SDL](https://github.com/libsdl-org/SDL),
the Linux `hid-steam` driver, [BlueZ](https://www.bluez.org),
[sc2-research](https://github.com/CouchTurtle/sc2-research),
[steam-controller-stuff](https://github.com/iczero/steam-controller-stuff), HIDMaestro,
Windecks and [sc26re](https://github.com/mwdmwd/sc26re).
See also [Deck Pad](https://github.com/schiffy-gaming/deckpad), which has the same goal.

This is an unofficial project, not affiliated with or endorsed by Valve. Steam, Steam Deck and
Steam Controller are trademarks of Valve Corporation. The controller's USB identifiers are used
only for compatibility. [MIT license](LICENSE).

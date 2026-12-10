# AirViewer

Spectrum analyzer for **Ubiquiti airMAX M** devices (airOS 5.x / 6.x) – a replacement for
Ubiquiti's original Java **airView** client. A single `AirViewer.exe` for Windows, no Java
required: enter the IP address and credentials and the charts start running.

The user interface is in **English** by default and can be switched to **Czech** (*Language* in
the login dialog, or *View → Language*). The protocol notes may be useful on their own.

![AirViewer – Waterfall, Waveform and Real-time View](docs/screenshot.png)

## Features

- **Waterfall View** – power over time (newest at the top).
- **Waveform View** – histogram: how often each signal level appeared at a given frequency.
- **Real-time View** – current value, average and maximum.
- **Channel strip** under the Real-time View – numbered channels (2.4 GHz: 1–13 and 14 at
  2484 MHz; 5 GHz: 20 MHz channels 36–64, 100–144, 149–177; other bands such as 900 MHz, 3 GHz
  or 4.9 GHz: the device's own channel list), coloured by how busy each channel
  is (teal = quiet, yellow → red = busy, grey = not enough data). *Busy* is the share of time
  the level within ±10 MHz of the channel centre is more than 10 dB above the noise floor.
- **Quietest channel** – shown in the top bar and framed in white in the channel strip; hovering
  over a channel shows its busy share, average and maximum. Preferred are channels inside the
  licence-free bands (see below) whose whole ±10 MHz window lies in the scanned range – a channel at
  the edge of the range is suggested only when there is no such channel.
- **Best frequency finder** (*Best frequency…* button, Ctrl+B) – for a 5, 10, 20 or 40 MHz link it
  evaluates every centre frequency in 5 MHz steps (2.4 GHz: on the 2412 + 5k grid) and ranks them by
  the level that interference plus noise in the channel stays below 90 % of the time. The chart shows
  that level across the band next to the median and the noise floor; the strip under it and the list
  below it show the best non-overlapping channels, coloured by how far they rise above the noise
  (details of the selected channel are next to the list).
  Enter the signal of your link and it estimates the SINR and 802.11n data rate (1×1 or 2×2),
  typically and in the worst 10 % of the time. Pick a channel in the list or click it in the chart;
  it is highlighted on all charts of the main window too. Only channels that lie entirely inside
  the licence-free bands (2400–2483.5, 5150–5350 and 5470–5875 MHz) are listed and recommended –
  the spectrum outside them is quiet because nobody may transmit there; the chart still shows the
  whole scanned range. If the scanned range has no such channel (e.g. 4.9 GHz, 900 MHz, 3 GHz),
  all channels are listed. DFS is flagged for 5250–5350 and 5470–5725 MHz.
- **Frequency range from – to**, both when connecting and while running; band presets are
  provided by the device itself.
- Channel map – hovering shows frequency, channel and values.
- Automatic reconnection, and if the device has meanwhile fallen back to AP mode, airView is
  started again.
- Recording and playback (format compatible with
  [py-ubnt-airviewer](https://github.com/AnyWi/py-ubnt-airviewer)), demo mode without a device.
  Recording can be started and stopped at any time (*● Record* button or `F9`, a red *REC* marker
  shows the recording time and, when there is room, the frame count – when it is shortened, the
  full text is in its tooltip; while the connection is up it keeps running across a reconnect with
  `F5` – a connection that ends with an error stops it), and the data
  already collected can be saved as a recording afterwards (*File → Save collected data as
  recording…*). Only the last 3000 frames are kept in memory and saved this way – about 50 minutes
  of a full 5 GHz sweep, only a few minutes with a narrow range; use *● Record* (`F9`) for longer
  sessions. A recording that received no frame at all (e.g. a connection that failed) is not kept.
- Debug log of all communication with the device (password excluded).
- English and Czech user interface, switchable at any time.

## Supported devices

airMAX **M** with airOS 5.x / 6.x and the airView feature: Rocket M, NanoStation M,
PowerBeam M, Bullet M, NanoBridge M and others. Tested on **Rocket M5, firmware XM.v6.3.11**.

airMAX **AC** devices (airOS 8) have the analyzer built into the web interface and do not
use this protocol.

## Getting started

1. Download `AirViewer.exe` from the [Releases](../../releases) page, or
   [build it yourself](#building-from-source). Windows 10/11, 64-bit.
   The EXE is not signed, so Windows SmartScreen may block it on first launch
   (*More info → Run anyway*).
2. Enter the device IP address, user name and password and click **Connect**.
3. The app logs in to the device web interface, starts airView and begins drawing.

> **Warning:** while scanning, the device **interrupts all wireless traffic** (just like the
> original airView). Connect via cable or from the LAN side, not over the radio you are scanning.
> Once the client disconnects, the device returns to its original mode on its own.

*Remember password* stores the password **unencrypted** in the Windows registry
(`HKCU\Software\AirViewer`).

### Controls

| Action | |
|---|---|
| Mouse wheel | frequency zoom (all charts at once) |
| Drag | pan |
| Double-click, `Ctrl+0` | full range |
| Click a legend item | hide / show the trace |
| `Ctrl+N` / `F5` / `Ctrl+D` | connect / reconnect / disconnect |
| `Ctrl+R` | clear collected data |
| `Ctrl+S` | save image (PNG) |
| `Ctrl+O` | play back a recording |
| `F9` | start / stop recording |
| `Ctrl+Shift+S` | save collected data as a recording |
| `Ctrl+B` | best frequency finder |
| `Ctrl+L` | communication log |

Individual charts can be hidden in the *View* menu.

### Language

English is the default. Switch to Czech (or back) with the *Language* box in the top right corner
of the login dialog, or with *View → Language* in the main window. The window is rebuilt in the
new language right away; the connection, collected data, zoom and a running recording simply carry
on. The choice is
stored in the registry; `--lang en|cs` on the command line overrides it for one run.

### Frequency range

- In the login dialog: *Full device range*, a preset, or a custom **From / To** in MHz.
- While running, in the top bar: **Range from … to …** → *Apply*, or press Enter. The
  **Presets** button offers the bands sent by the device (U-NII-1/2/2e/3, 100 MHz segments…).
- The device sweeps the full band (on a Rocket M5: 4920–6100 MHz, 3776 points at 312.5 kHz)
  in roughly 1 s; the first frame after starting may take longer. A narrower range means
  faster updates.

### Advanced settings

- **Web interface** – HTTPS/HTTP and port (can also be entered directly in the address, e.g.
  `https://10.0.0.1:8443`). Works with the legacy TLS used by airOS 5/6.
- **airView port** – default 18888.
- **Wait for airView to start** – default 90 s (the device is often unreachable for a while
  after airView is switched on).
- **airView is already running on the device – don't log in via web** – only connects to an
  already running airView server.
- **Record data to folder** – starts recording as soon as you connect (the same as pressing
  *● Record*); the folder is also used for recordings started later. Play them back via
  *File → Play recording*.
- **Save debug log** – see below (enabled by default).

### Command line

```text
AirViewer.exe [--host IP] [--user ubnt] [--password PASSWORD] [--range 5150-5875]
              [--scheme auto|https|http] [--web-port N] [--airview-port 18888]
              [--record FOLDER] [--no-debug-log] [--lang en|cs]
AirViewer.exe --demo
AirViewer.exe --replay recording.dat [--speed 10]
AirViewer.exe recording.dat
```

A `.dat` file dropped onto `AirViewer.exe` (or opened with it via *Open with*) is played back at
10× speed. `--help` and mistakes in the parameters are shown in a message window.

Without parameters, the login dialog opens. A password given on the command line is visible
in the process list – prefer entering it in the dialog.

### Debug log

Each connection is logged to `Documents\AirViewer\logs\airviewer-<IP>-<date>.log`
(*File → Open debug log folder*). With
millisecond timestamps it contains the HTTP steps (password excluded), TCP connections and every
command and device response, including full frames. A repeated identical frame is logged in
abbreviated form; above 200 MB only summaries are written. `PACE` and `STAT` lines show the
polling interval and running statistics. Before sharing a log, keep in mind that it contains
the device's IP and MAC address.

## Troubleshooting

- **Stuck on "Waiting for the device to start airView…" after connecting** – after airView is switched on, the device reconfigures the radio and can be
  completely unreachable for tens of seconds. AirViewer waits up to 90 s and logs whether the
  device at least responds via the web interface.
- **"airView server … still not responding"** – if the device web interface
  shows *Wireless Mode: Spectrum Analyzer*, press `F5`; AirViewer connects directly without
  switching the radio again.
- **Occasional short dropout (~7 s), then data continues** – the Rocket M5 sometimes stops
  responding on the connection even though frames keep being produced. AirViewer opens a new
  connection after 6 s of silence.
- **The device returned to AP mode** – the airView server on the device exits when the client
  sends nothing for a longer time. In that case AirViewer starts it again (at most 3 times in a
  row without new data).
- **Proxy** – AirViewer always talks to the device directly; a proxy set in Windows or in the
  `HTTP_PROXY` / `HTTPS_PROXY` variables is not used (the device is on the local network and the
  airView port needs a direct connection anyway).
- **"An internal error occurred"** – a bug in AirViewer; the window keeps running. The details
  are in the communication log (*View → Communication log*) and, during a connection with *Save
  debug log* on, also in the debug log – please include them when reporting the problem.

## How it works

Communication happens in two steps, all of it in [`airviewer/protocol.py`](airviewer/protocol.py).

**1. Device web interface (HTTP/HTTPS)**

1. `GET /login.cgi` → session cookie, `POST /login.cgi` (`username`, `password`, `uri`).
2. `GET /status.cgi` → model, firmware, MAC (informational only).
3. `POST /airview.cgi` `start=1` → the device runs `/sbin/airview web_start` and switches the
   radio to spectrum analysis mode. If airView is already running (or currently shutting down),
   it does nothing.

**2. airView server (TCP 18888, text lines terminated by `\n`)**

| Client | Device |
|---|---|
| `CONNECT: ` | `CONFIGURATION: 2,<firmware>,<date>,…,<bands from\|to\|name~…>,<resolution Hz>,<channel\|Hz\|width~…>,,1,dbm,…,1,-150,<min MHz>,<max MHz>` |
| `REQUEST RANGE: <from Hz>,<to Hz>` | `SCAN RANGE: <from Hz>,<to Hz>` (possibly an adjusted range) |
| `START SCAN: ` / `STOP SCAN: ` | `RESULT: 0` |
| `GET FRAME: <number>` | `FRAME: <number>,<dBm>,<dBm>,…` or `FRAME: <number>,` (nothing new) |

Polling behavior adopted from the original `airview.jar` client (class
`com.ubnt.device.remote.tcp.TCPConnection_v2`):

- `GET FRAME` always carries a frame number: the first request uses `-9223372036854775808`
  (Java `Long.MIN_VALUE`), after the first response the frame number + 1, then the number of the
  last received frame.
- Requests are sent at a fixed rhythm with an adaptive interval: it starts at 100 ms; when more
  than one "nothing new" response comes per new frame, the interval is lengthened. It settles at
  roughly two requests per frame.
- A response is awaited for at most 2 s, then the next request is sent.
- Changing the range: `STOP SCAN` → `REQUEST RANGE` → `START SCAN`.
- Right after `START SCAN` the device returns frame 0 filled with `-150` (no data yet).

On the device, `spectralserver` runs in a loop of the `/sbin/airview` script. When it receives
no request for a longer time, it exits. The script then performs a soft restart and returns the
device to its original mode (AP / station).

Unlike the original, AirViewer also opens a new connection after 6 s without a response. If port
18888 already refuses connections while the web interface responds, it sends
`airview.cgi start=1` again.

Recording format (same as py-ubnt-airviewer): each line is `<unix time>\x01<protocol line>`.

## Building from source

Requires Python 3.12 (64-bit) for Windows.

```powershell
.\build.ps1
```

The script creates a `.venv` virtual environment, installs dependencies from
[`requirements.txt`](requirements.txt) (PySide6-Essentials, pyqtgraph, numpy, PyInstaller)
and packages `dist\AirViewer.exe`. If `AirViewer.exe` is currently running, use a different
name: `.\build.ps1 -Name AirViewer-test`.

Running from source:

```powershell
.venv\Scripts\python.exe run.py
```

### Testing without a device

[`tools/fake_device.py`](tools/fake_device.py) simulates the device's web interface and
airView server (login `ubnt` / `ubnt`):

```powershell
.venv\Scripts\python.exe tools\fake_device.py --http-port 28080 --airview-port 28888
```

In the app, enter the address `http://127.0.0.1:28080` and set the airView port to 28888 in the
advanced settings. The simulator can also mimic faults of the real device – `--idle-exit`,
`--teardown`, `--hang-prob`, `--hang-after`, `--lose-every`, `--stall` (details in `--help`).

### Project structure

```text
airviewer/protocol.py   device communication, data simulator, recording playback
airviewer/app.py        GUI (PySide6 + pyqtgraph)
airviewer/finder.py     best frequency finder (computation)
airviewer/i18n.py       translations (English → Czech)
run.py                  entry point
build.ps1               EXE build (PyInstaller)
tools/fake_device.py    device simulator for testing
tools/make_icon.py      generates the application icon
tools/collect_licenses.py  collects third-party licenses for the release
```

## Credits and disclaimer

- The protocol basics come from the
  [AnyWi/py-ubnt-airviewer](https://github.com/AnyWi/py-ubnt-airviewer) project (BSD).
- This project is not affiliated with or endorsed by Ubiquiti Inc. Ubiquiti, airMAX, airOS and
  airView are trademarks of Ubiquiti Inc.
- This repository contains no files from Ubiquiti firmware and not the original `airview.jar`.

## License

AirViewer is released under the [MIT License](LICENSE).

`AirViewer.exe` bundles Python, Qt for Python (PySide6, LGPL-3.0), pyqtgraph and NumPy under
their own licenses – see [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md). The full texts are
in `THIRD-PARTY-LICENSES.txt`, published together with each release.

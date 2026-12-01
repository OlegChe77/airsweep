<p align="center">
  <a href="https://github.com/OlegChe77/airsweep/releases/latest/download/airsweep.zip"><b>⬇ Download ZIP</b></a>
</p>

<p align="center">
  <a href="https://dalink.to/olegche"><b>❤ Support the project</b></a> ·
  <a href="https://t.me/PravDoruB"><b>✈ Contacts (Telegram)</b></a>
</p>

<p align="center">
  <a href="https://github.com/OlegChe77/airsweep/releases/latest"><img src="https://img.shields.io/github/v/release/OlegChe77/airsweep?label=version" alt="Version"></a>
  <a href="https://github.com/OlegChe77/airsweep/releases"><img src="https://img.shields.io/github/downloads/OlegChe77/airsweep/total?label=downloads" alt="Downloads"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/OlegChe77/airsweep?label=license" alt="MIT license"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0078D6?logo=windows&logoColor=white" alt="Windows 10/11">
  <img src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white" alt="Python 3.11">
  <a href="https://github.com/OlegChe77/airsweep/stargazers"><img src="https://img.shields.io/github/stars/OlegChe77/airsweep?style=flat&label=stars" alt="Stars"></a>
</p>

<p align="center"><b>English</b> · <a href="README.ru.md">Русский</a></p>

<p align="center"><img src="docs/logo.png" width="120" alt="Airsweep"></p>

# Airsweep

Check your Wi-Fi, internet and home network in one window. One button, **Check everything**, walks the whole chain (your computer → link → router → internet → DNS → websites), finds what is wrong and says what to do about it. Around it: speed tests with history, a device list, a Wi-Fi channel map, a trace of the route to the internet, an outage log, and quick repair tools.

A Windows program that runs in its own Edge window. Nothing to install: Python is bundled, there are no packages, and everything stays on your computer. English and Russian interface, dark and light theme, self-update.

![Overview](docs/en/home.png)

## Features

- **Check everything.** Computer → link → router → internet → DNS → sites, with a quality radar (line, speed, latency, loss, stability). Every finding comes with advice and, where possible, a **Fix** button. Security checks: DNS hijacking, a twin of your Wi-Fi network with other protection, router substitution (ARP), risky open ports on devices, UPnP port forwards, router admin page over plain http, the type of your address (public / CGNAT / double NAT).
- **Speed.** Download, upload and latency under load, a history, speed by time of day, and scheduled tests with a warning when the speed drops below your tariff.
- **Devices.** Who is on the network: names, makers, types, open ports. New devices are flagged. Background scans, presence history, *Keep Alive* (an alert when a chosen device disappears), Wake-on-LAN.
- **Wi-Fi nearby.** All networks your adapter hears, a channel chart, which channel is freer (2.4 GHz and 5 GHz, DFS marked), networks of one router grouped, and a log of what changed on the air.
- **Signal.** Live signal level and a **coverage map**: put points on your floor plan and see where Wi-Fi is weak.
- **My networks.** Saved Wi-Fi networks. A password is read only for the one network you click: show, copy or a QR code for a phone.
- **Trace.** An MTR-style route to the internet with per-hop statistics, route changes, and where the loss really starts. Alarms and a text report you can send to your provider.
- **Outages.** Continuous watching of the connection, an uptime calendar, notifications about drops and recovery, a trace snapshot at the moment of a drop, and a 30-day report for the provider.
- **Repair.** Flush DNS, renew the address, reset the adapter, change DNS (with the Windows administrator prompt where needed).
- **Self-update.** At start the program quietly compares its version with the latest release here; if there is a newer one, a bar appears: *Version X is available, update?* One click downloads the release, replaces the files (your data stays) and restarts.

| Speed | Devices |
|---|---|
| ![Speed](docs/en/speed.png) | ![Devices](docs/en/devices.png) |

| Wi-Fi nearby | Trace |
|---|---|
| ![Wi-Fi nearby](docs/en/air.png) | ![Trace](docs/en/trace.png) |

| Outages | Repair |
|---|---|
| ![Outages](docs/en/drops.png) | ![Repair](docs/en/fix.png) |

| Light theme | About |
|---|---|
| ![Light theme](docs/en/home-light.png) | ![About](docs/en/about.png) |

*The pictures show sample data: addresses, names, the Wi-Fi list around and part of the history are replaced.*

## Run

Windows 10/11 (64-bit) with Microsoft Edge (it is already there). No Python installation needed.

1. Download **[airsweep.zip](https://github.com/OlegChe77/airsweep/releases/latest/download/airsweep.zip)** from [Releases](../../releases/latest) and unpack it anywhere.
2. Double-click **`Airsweep.bat`**. A shortcut *Airsweep* appears on the desktop; use it from then on.
3. Close the window and the program exits.

The program serves a page at `127.0.0.1` only (not reachable from the network) and opens it in an Edge `--app` window with its own profile. From the console: `python\python.exe airsweep.py --no-window`, then open the address from `cache\ready.txt`.

Some actions need administrator rights (Windows asks): reading a saved Wi-Fi password, and the repair tools. Without them the program still checks everything else.

> Antivirus note: the program reads Wi-Fi profiles (one password at a time, on your click), scans your local network and asks Windows for elevation for repairs. Some strict antivirus heuristics dislike that combination. The source is all here: plain Python, no packages.

## How it works

- `airsweep.py`: local HTTP server and all `/api/*`, the window, the outage monitor, device scans, scheduled speed tests.
- `wlan.py`: Wi-Fi through the Windows WLAN API (signal in dBm, standard, width, protection, channels). `net.py`: adapters, ICMP ping, ARP, DNS tests, speed test, UPnP, device discovery. `mtr.py`: the route trace. `diagnose.py`: *Check everything* and its findings.
- `web/`: the interface (plain HTML, CSS and JavaScript, its own QR generator, no libraries).
- `i18n.py`, `web/i18n.js`, `lang/ru.json`: the two languages. The English text is the key; the Russian dictionary is `lang/ru.json`. `tools/i18n_check.py` shows what is not translated.
- `updater.py`: self-update (latest release on GitHub, ZIP checked by SHA-256, files replaced, rollback on failure, restart). The version is in the `VERSION` file; `data\`, `cache\` and `python\` are never touched.
- `tools/build_zip.ps1`: builds the release archives (`airsweep.zip` with Python, `airsweep-update.zip` without). `tools/shots.py`: the screenshots above, with personal data replaced.
- Only the Python standard library is used.

## Support the project

If the program helped, you can support the author here: **<https://dalink.to/olegche>**

## Contacts

The author's Telegram channel: **<https://t.me/PravDoruB>**

## License

MIT, see [LICENSE](LICENSE). © 2026 OlegChe77.

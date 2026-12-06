# mi-vacuum

A small desktop app (Windows and Linux) for the **Xiaomi Mi Robot Vacuum-Mop Essential / G1**
(model `mijia.vacuum.v2`, MJSTG1). It talks to the vacuum directly over your local network
(miIO protocol) and falls back to Xiaomi's cloud when needed.

> Unofficial hobby project. Not affiliated with or endorsed by Xiaomi.

## Features

- **Control:** status, battery, Start / Pause / Dock / Find, suction and water level,
  cleaning statistics, filter and brush wear with reset buttons.
- **Remote:** drive the vacuum with on-screen buttons or the arrow keys, with adjustable step pace.
- **Map:** the path of the latest clean (from Xiaomi's cloud history), rotatable,
  updates live while cleaning.
- **Schedules:** weekly cleaning times through Windows Task Scheduler, or your user crontab on Linux.
  They run even when the app is closed. A scheduled clean is skipped if the vacuum isn't
  docked/idle or the battery is below 30 %.
- **Local-only mode:** never contacts Xiaomi's cloud (the map is then unavailable).

## Platform support

| | Windows | Linux |
|---|---|---|
| Status | Developed and used daily | **Supported but not yet tested on real hardware.** Reports welcome |
| Schedules | Task Scheduler (`\RobotVacuum\` folder) | User crontab, lines tagged `# mi-vacuum:<id>` |
| Login session | `%LOCALAPPDATA%\mi-vacuum\session.json` | `~/.config/mi-vacuum/session.json` (mode 600) |

macOS should work the same way as Linux (cron, `open`), but is untested.

## Setup

Requires Python 3.10+ with Tkinter.

**Windows**

```powershell
pip install requests netifaces-plus click "construct>=2.10,<3" cryptography pycryptodome
pip install python-miio==0.5.12 --no-deps
```

(`python-miio` normally pulls in `netifaces`, which needs a C compiler on Windows;
`netifaces-plus` is a prebuilt drop-in, hence `--no-deps`.)

**Linux** (Debian/Ubuntu shown; use your distribution's equivalents)

```bash
sudo apt install python3-tk python3-venv cron      # Fedora/Arch: python3-tkinter / tk, cronie
python3 -m venv .venv && . .venv/bin/activate
pip install requests netifaces-plus click "construct>=2.10,<3" cryptography pycryptodome
pip install python-miio==0.5.12 --no-deps
```

Run the commands below with `python` from the virtual environment. Scheduled cleans use the same
interpreter automatically. If a firewall is active, allow UDP to and from the vacuum on port 54321.

1. **Pair the vacuum with the Xiaomi Home app** as usual.
   Tip: keep your phone on the **2.4 GHz** network while pairing. If the 2.4 and 5 GHz networks
   share a name, the app may list it as "5G" and refuse it.
2. **Log in to your Xiaomi account:** `python mi_login.py`
   (QR code — scan it with your phone's normal camera — or username/password).
   The session is saved outside the project folder (see the table above).
3. **Create the config:** `python mi_vacuum.py setup`
   writes `vacuum_config.json` with the vacuum's IP address, token and device id.
   The server region is set by `COUNTRY` in `mi_vacuum.py` (`de` = Europe).
4. **Start the app:** `pythonw vacuum_app.pyw` on Windows, `python vacuum_app.pyw` on Linux.

Optional Linux menu entry, saved as `~/.local/share/applications/mi-vacuum.desktop`
(adjust the paths):

```ini
[Desktop Entry]
Type=Application
Name=Robot Vacuum
Exec=/home/you/mi-vacuum/.venv/bin/python /home/you/mi-vacuum/vacuum_app.pyw
Path=/home/you/mi-vacuum
Terminal=false
```

`vacuum_config.json` contains your device token. **Keep it private** — it is excluded by `.gitignore`.
If the vacuum gets a new IP or token, the app picks it up from the cloud automatically.

## Files

| File | Purpose |
|---|---|
| `vacuum_app.pyw` | Tkinter desktop app |
| `vacuum_backend.py` | Local-first / cloud-fallback backend, property and action ids |
| `mi_cloud.py` | Xiaomi cloud login (QR / password) and signed API calls |
| `mi_login.py` | Interactive login |
| `mi_vacuum.py` | Command line: `setup`, `devices`, `status`, `start`, `stop`, `home`, `find` |
| `vacuum_cli.pyw` | Used by scheduled tasks (`scheduled-start`), logs to `vacuum.log` |
| `vacuum_schedule.py` | Creates / removes scheduled cleans (Task Scheduler or crontab) |
| `platform_util.py` | Small Windows / Linux / macOS differences (paths, fonts, opening files) |
| `remote_test.py` | Single-step test of the remote-control command |

## Notes on this model

- Cleaning area is reported in units of 0.01 m²; times are in minutes.
- Remote control (siid 8, piid 1): 0 left, 1 right, 2 forward, 3 back, 4 stop.
  Each command is one step (about 25 cm or 10°); the vacuum queues steps.
  "Back" only works on the dock (it backs out and turns around).
- The water level resets to Medium when a clean starts; change it after starting.
- Map points come from cloud events 7.1 as `x y type` triplets starting at (128, 128):
  1 = cleaned, 2 = edge / obstacle, 3 = route, 4 = bump. The vacuum has no lidar and navigates
  by wheel odometry and a gyroscope, so the map can drift after the robot gets stuck.

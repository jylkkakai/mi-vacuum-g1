"""Scheduled cleaning that runs even when the app is closed (the computer must be on).

Windows:      each schedule is a task in the Task Scheduler folder \\RobotVacuum\\.
Linux/macOS:  each schedule is one line in your user crontab, tagged "# mi-vacuum:<id>".
Both run `vacuum_cli.pyw scheduled-start` at the chosen days and time.
"""
import shlex
import subprocess
import uuid
from pathlib import Path

from platform_util import IS_WINDOWS, data_dir, gui_python
from vacuum_backend import load_config, save_config

DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
DAY_NAMES = {"MON": "Mon", "TUE": "Tue", "WED": "Wed", "THU": "Thu", "FRI": "Fri", "SAT": "Sat", "SUN": "Sun"}
HERE = Path(__file__).resolve().parent
CLI = HERE / "vacuum_cli.pyw"
SCHEDULER_NAME = "Windows Task Scheduler" if IS_WINDOWS else "cron"


# ---------------------------------------------------------------- Windows: Task Scheduler
TASK_FOLDER = "RobotVacuum"
_NO_WINDOW = 0x08000000


def _schtasks(*args):
    r = subprocess.run(["schtasks", *args], capture_output=True, text=True, creationflags=_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip())
    return r.stdout


def _task_name(sid):
    return f"\\{TASK_FOLDER}\\Clean-{sid}"


def _win_add(sid, days, time_hhmm):
    action = f'"{gui_python()}" "{CLI}" scheduled-start'
    _schtasks("/Create", "/TN", _task_name(sid), "/TR", action, "/SC", "WEEKLY", "/D", ",".join(days),
              "/ST", time_hhmm, "/F")


def _win_remove(sid):
    try:
        _schtasks("/Delete", "/TN", _task_name(sid), "/F")
    except RuntimeError as e:
        if "cannot find" not in str(e).lower() and "ei löydä" not in str(e).lower():
            raise


# ---------------------------------------------------------------- Linux / macOS: crontab
CRON_DOW = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}


def _cron_tag(sid):
    return f"# mi-vacuum:{sid}"


def _crontab_read():
    try:
        r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    except FileNotFoundError:
        raise RuntimeError("The 'crontab' command was not found. Install cron "
                           "(Debian/Ubuntu: cron, Fedora/Arch: cronie) and enable its service.")
    if r.returncode != 0:
        if "no crontab" in (r.stderr or "").lower():
            return []
        raise RuntimeError((r.stderr or r.stdout).strip() or "crontab -l failed")
    return r.stdout.splitlines()


def _crontab_write(lines):
    text = "\n".join(lines).rstrip("\n") + "\n"
    r = subprocess.run(["crontab", "-"], input=text, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "crontab update failed")


def _cron_line(sid, days, time_hhmm):
    h, m = (int(x) for x in time_hhmm.split(":"))
    dow = ",".join(str(CRON_DOW[d]) for d in days)
    # cron has a minimal environment: pass the session location explicitly and use absolute paths.
    cmd = (f"cd {shlex.quote(str(HERE))} && MI_VACUUM_DATA={shlex.quote(str(data_dir()))} "
           f"{shlex.quote(gui_python())} {shlex.quote(str(CLI))} scheduled-start >/dev/null 2>&1")
    return f"{m} {h} * * {dow} {cmd} {_cron_tag(sid)}"


def _cron_add(sid, days, time_hhmm):
    lines = _crontab_read()
    lines.append(_cron_line(sid, days, time_hhmm))
    _crontab_write(lines)


def _cron_remove(sid):
    lines = _crontab_read()
    kept = [l for l in lines if not l.rstrip().endswith(_cron_tag(sid))]
    if len(kept) != len(lines):
        _crontab_write(kept)


# ---------------------------------------------------------------- public API
def describe(s):
    days = ", ".join(DAY_NAMES[d] for d in DAYS if d in s["days"])
    if len(s["days"]) == 7:
        days = "Every day"
    elif s["days"] == DAYS[:5]:
        days = "Weekdays"
    elif s["days"] == DAYS[5:]:
        days = "Weekends"
    return f"{days} at {s['time']}"


def list_schedules():
    return load_config().get("schedules", [])


def add_schedule(days, time_hhmm):
    days = [d for d in DAYS if d in days]
    if not days:
        raise ValueError("Pick at least one day.")
    try:
        h, m = (int(x) for x in time_hhmm.strip().split(":"))
    except ValueError:
        raise ValueError("Time must be HH:MM (00:00–23:59).")
    if not (0 <= h <= 23 and 0 <= m <= 59):
        raise ValueError("Time must be HH:MM (00:00–23:59).")
    time_hhmm = f"{h:02d}:{m:02d}"
    sid = uuid.uuid4().hex[:8]
    (_win_add if IS_WINDOWS else _cron_add)(sid, days, time_hhmm)
    cfg = load_config()
    cfg.setdefault("schedules", []).append({"id": sid, "days": days, "time": time_hhmm})
    save_config(cfg)
    return sid


def remove_schedule(sid):
    (_win_remove if IS_WINDOWS else _cron_remove)(sid)
    cfg = load_config()
    cfg["schedules"] = [s for s in cfg.get("schedules", []) if s["id"] != sid]
    save_config(cfg)

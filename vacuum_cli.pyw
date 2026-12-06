"""Command-line entry point, also used by the scheduled tasks.

Usage: python vacuum_cli.pyw [status|start|stop|home|find|scheduled-start]
(On Windows, pythonw runs it without a console window.)
Every run is logged to vacuum.log next to this file.
"""
import sys
import time
from pathlib import Path

from vacuum_backend import STATE, Vacuum

LOG = Path(__file__).resolve().with_name("vacuum.log")
MIN_BATTERY = 30
READY_STATES = {1, 5}  # Idle, Charging


def log(msg):
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    if sys.stdout:
        print(line)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    v = Vacuum()
    try:
        if cmd == "status":
            s = v.status()
            log(f"status via {v.channel}: {STATE.get(s['state'], s['state'])}, battery {s['battery']}%")
        elif cmd == "scheduled-start":
            s = v.status()
            state, batt = s.get("state"), s.get("battery") or 0
            if state not in READY_STATES:
                log(f"scheduled clean SKIPPED: vacuum is {STATE.get(state, state)}")
            elif batt < MIN_BATTERY:
                log(f"scheduled clean SKIPPED: battery {batt}% < {MIN_BATTERY}%")
            else:
                v.action("start")
                log(f"scheduled clean STARTED via {v.channel} (battery {batt}%)")
        elif cmd in ("start", "stop", "home", "find"):
            v.action(cmd)
            log(f"{cmd} sent via {v.channel}")
        else:
            log(f"unknown command: {cmd}")
            sys.exit(2)
    except Exception as e:
        log(f"{cmd} FAILED: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()

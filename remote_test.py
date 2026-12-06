"""Careful one-off test of the remote-control property (siid 8, piid 1).

Usage: python remote_test.py <direction> [seconds]
direction: left|right|forward|back|stop. Sends the direction, waits, then always sends stop.
"""
import sys
import time

from vacuum_backend import STATE, Vacuum

DIRS = {"left": 0, "right": 1, "forward": 2, "back": 3, "stop": 4}

v = Vacuum()
d = sys.argv[1]
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 1.0
before = v.status()
print(f"before: {STATE.get(before['state'])}, battery {before['battery']}%")
try:
    t0 = time.time()
    res = v.local.dev.send("set_properties", [{"did": "rc", "siid": 8, "piid": 1, "value": DIRS[d]}], retry_count=1)
    print(f"sent {d}: {res}  ({(time.time() - t0) * 1000:.0f} ms)")
    if d != "stop":
        time.sleep(secs)
finally:
    res = v.local.dev.send("set_properties", [{"did": "rc", "siid": 8, "piid": 1, "value": 4}], retry_count=2)
    print(f"sent stop: {res}")
after = v.status()
print(f"after: {STATE.get(after['state'])}")

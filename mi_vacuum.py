"""Control a Mi Robot Vacuum-Mop Essential (mijia.vacuum.v2 / MJSTG1) through Xiaomi's cloud.

Usage: python mi_vacuum.py [setup|devices|status|start|stop|home|find]

setup  writes vacuum_config.json (IP, token, device id) for the desktop app from your Xiaomi account.
"""
import json
import sys
from pathlib import Path

from mi_cloud import MiCloud

MODEL = "mijia.vacuum.v2"
COUNTRY = "de"  # Finland uses Xiaomi's European server

PROPS = {
    "state": (2, 1), "error_code": (2, 2), "operating_mode": (2, 4), "water_level": (2, 5), "fan_speed": (2, 6),
    "battery": (3, 1), "charge_state": (3, 2),
    "clean_area": (9, 1), "clean_time": (9, 2),
    "total_clean_area": (9, 3), "total_clean_time": (9, 4), "total_clean_count": (9, 5),
    "filter_life_level": (11, 1), "main_brush_life_level": (14, 1), "side_brush_life_level": (15, 1),
    "mop_state": (16, 1),
}
ACTIONS = {"start": (2, 1), "stop": (2, 2), "home": (2, 3), "find": (6, 1)}

STATE = {1: "Idle", 2: "Sweeping", 3: "Paused", 4: "Error", 5: "Charging", 6: "Go charging"}
CHARGE = {0: "Not charging", 1: "Charging", 2: "Fully charged"}
FAN = {0: "Mute", 1: "Standard", 2: "Medium", 3: "High"}
MODE = {1: "Global clean", 2: "Spot clean", 3: "Wiping"}


def find_vacuum(cloud):
    for d in cloud.devices():
        if d.get("model") == MODEL:
            return d
    raise SystemExit(f"No {MODEL} found on the '{COUNTRY}' server for this account.")


def status(cloud, did):
    names = list(PROPS)
    res = cloud.get_props(did, [PROPS[n] for n in names])
    out = {}
    for n, r in zip(names, res):
        out[n] = r.get("value") if r.get("code", 0) == 0 else f"(code {r.get('code')})"
    return out


def setup(dev):
    """Create vacuum_config.json for the desktop app from the cloud's device record."""
    path = Path(__file__).with_name("vacuum_config.json")
    cfg = {"ip": dev.get("localip"), "token": dev.get("token"), "did": str(dev["did"]), "model": MODEL,
           "mac": dev.get("mac", ""), "country": COUNTRY, "local_only": False, "schedules": []}
    if not cfg["ip"] or not cfg["token"]:
        raise SystemExit("The cloud did not return an IP address and token for the vacuum; is it online?")
    if path.exists():
        print(f"{path.name} already exists; not overwriting it. Found: ip={cfg['ip']} did={cfg['did']} "
              f"token={cfg['token'][:4]}…  (delete the file and run setup again to replace it)")
        return
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    print(f"Wrote {path.name}: ip={cfg['ip']} did={cfg['did']}. Now start the app (vacuum_app.pyw).")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    cloud = MiCloud(COUNTRY)
    if cmd == "devices":
        for d in cloud.devices():
            print(f"{d.get('name')}: model={d.get('model')} did={d.get('did')} online={d.get('isOnline')} ip={d.get('localip')}")
        return
    dev = find_vacuum(cloud)
    did = dev["did"]
    if cmd == "setup":
        setup(dev)
        return
    print(f"{dev.get('name')} (did {did}) online={dev.get('isOnline')} ip={dev.get('localip')}")
    if cmd == "status":
        s = status(cloud, did)
        print(f"State:     {STATE.get(s['state'], s['state'])}   error code: {s['error_code']}")
        print(f"Battery:   {s['battery']}%  ({CHARGE.get(s['charge_state'], s['charge_state'])})")
        print(f"Mode:      {MODE.get(s['operating_mode'], s['operating_mode'])}   fan: {FAN.get(s['fan_speed'], s['fan_speed'])}"
              f"   water: {s['water_level']}   mop: {s['mop_state']}")
        print(f"Last clean: {s['clean_area'] / 100:.1f} m2, {s['clean_time']} min")  # area unit is 0.01 m2
        print(f"Totals:    {s['total_clean_count']} cleans, {s['total_clean_area'] / 100:.1f} m2, "
              f"{s['total_clean_time']} min")
        print(f"Wear:      filter {s['filter_life_level']}%  main brush {s['main_brush_life_level']}%"
              f"  side brush {s['side_brush_life_level']}%")
    elif cmd in ACTIONS:
        siid, aiid = ACTIONS[cmd]
        print(f"{cmd}:", cloud.action(did, siid, aiid))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()

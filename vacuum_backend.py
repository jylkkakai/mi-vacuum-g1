"""Backend for the Mi Robot Vacuum-Mop Essential (mijia.vacuum.v2).

Talks to the vacuum locally (miIO over UDP) and falls back to Xiaomi's cloud.
"""
import json
import random
import socket
import time
from datetime import timedelta
from pathlib import Path

from miio import Device
from miio.miioprotocol import MiIOProtocol
from miio.protocol import Message

from mi_cloud import SESSION_FILE, MiCloud

CONFIG_FILE = Path(__file__).with_name("vacuum_config.json")

# MIoT property / action ids for mijia.vacuum.v2 (from python-miio's g1vacuum mapping)
PROPS = {
    "state": (2, 1), "error_code": (2, 2), "operating_mode": (2, 4), "water_level": (2, 5), "fan_speed": (2, 6),
    "battery": (3, 1), "charge_state": (3, 2),
    "clean_area": (9, 1), "clean_time": (9, 2),
    "total_clean_area": (9, 3), "total_clean_time": (9, 4), "total_clean_count": (9, 5),
    "filter_life_level": (11, 1), "filter_time_left": (11, 2),
    "main_brush_life_level": (14, 1), "main_brush_time_left": (14, 2),
    "side_brush_life_level": (15, 1), "side_brush_time_left": (15, 2),
    "mop_state": (16, 1),
}
ACTIONS = {
    "start": (2, 1), "stop": (2, 2), "home": (2, 3), "find": (6, 1),
    "reset_filter": (11, 1), "reset_main_brush": (14, 1), "reset_side_brush": (15, 1),
}
WRITABLE = {"fan_speed": (2, 6), "water_level": (2, 5)}
# Remote control (siid 8, piid 1, write-only). Each command = one step: ~25 cm forward/back or ~10° turn.
DIRECTIONS = {"left": 0, "right": 1, "forward": 2, "back": 3, "stop": 4}

STATE = {1: "Idle", 2: "Cleaning", 3: "Paused", 4: "Error", 5: "Charging", 6: "Returning to dock"}
CHARGE = {0: "Not charging", 1: "Charging", 2: "Fully charged"}
MODE = {1: "Global clean", 2: "Spot clean", 3: "Edge clean"}
FAN = {0: "Mute", 1: "Standard", 2: "Medium", 3: "High"}
WATER = {1: "Low", 2: "Medium", 3: "High"}
MOP = {0: "Not attached", 1: "Attached"}


def load_config():
    return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))


def save_config(cfg):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def _check(res):
    """MIoT action / set results carry a code; non-zero means the vacuum refused."""
    items = res if isinstance(res, list) else [res]
    for r in items:
        if isinstance(r, dict) and r.get("code", 0) != 0:
            raise RuntimeError(f"Vacuum refused the command (code {r.get('code')})")
    return res


class LocalBackend:
    name = "Local"

    def __init__(self, ip, token):
        self.dev = Device(ip, token, timeout=3)

    def get(self):
        items = list(PROPS.items())
        out = {}
        for i in range(0, len(items), 8):
            chunk = items[i:i + 8]
            res = self.dev.send("get_properties",
                                [{"did": n, "siid": s, "piid": p} for n, (s, p) in chunk], retry_count=1)
            for r in res:
                out[r["did"]] = r.get("value") if r.get("code", 0) == 0 else None
        return out

    def action(self, siid, aiid):
        return _check(self.dev.send("action", {"did": f"call-{siid}-{aiid}", "siid": siid, "aiid": aiid, "in": []},
                                    retry_count=1))

    def set(self, siid, piid, value):
        return _check(self.dev.send("set_properties",
                                    [{"did": f"set-{siid}-{piid}", "siid": siid, "piid": piid, "value": value}],
                                    retry_count=1))


class FastRemote:
    """Fire-and-forget sender for remote-control steps.

    python-miio waits for every reply (0.2–0.9 s on this vacuum, 3 s+ on a lost packet), which makes
    held-key driving stutter. This builds the same encrypted miIO packets but never waits, so steps
    go out at an even pace. Replies are drained without blocking and only counted.
    """

    HANDSHAKE_EVERY = 60  # seconds

    def __init__(self, ip, token):
        self.ip = ip
        self.token = bytes.fromhex(token)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.msg_id = random.randint(10_000, 20_000)
        self.handshake_at = 0
        self.acks = 0

    def _handshake(self):
        m = MiIOProtocol.discover(self.ip, timeout=2)
        if m is None:
            raise RuntimeError(f"Vacuum at {self.ip} did not answer the handshake")
        self.device_id = m.header.value.device_id
        self.device_ts = m.header.value.ts
        self.handshake_at = time.monotonic()

    def send(self, value, repeat=1):
        if time.monotonic() - self.handshake_at > self.HANDSHAKE_EVERY:
            self._handshake()
        for _ in range(repeat):
            self.msg_id += 1
            elapsed = int(time.monotonic() - self.handshake_at)
            header = {"length": 0, "unknown": 0, "device_id": self.device_id,
                      "ts": self.device_ts + timedelta(seconds=elapsed + 1)}
            request = {"id": self.msg_id, "method": "set_properties",
                       "params": [{"did": "rc", "siid": 8, "piid": 1, "value": value}]}
            pkt = Message.build({"data": {"value": request}, "header": {"value": header}, "checksum": 0},
                                token=self.token)
            self.sock.sendto(pkt, (self.ip, 54321))
            if repeat > 1:
                time.sleep(0.05)
        self._drain()

    def _drain(self):
        try:
            while True:
                self.sock.recv(4096)
                self.acks += 1
        except (BlockingIOError, OSError):
            pass


class CloudBackend:
    name = "Cloud"

    def __init__(self, did, country):
        self.did = did
        self.cloud = MiCloud(country)

    def get(self):
        names = list(PROPS)
        res = self.cloud.get_props(self.did, [PROPS[n] for n in names])
        return {n: (r.get("value") if r.get("code", 0) == 0 else None) for n, r in zip(names, res)}

    def action(self, siid, aiid):
        return _check(self.cloud.action(self.did, siid, aiid))

    def set(self, siid, piid, value):
        return _check(self.cloud.set_prop(self.did, siid, piid, value))

    def lookup_ip(self):
        for d in self.cloud.devices():
            if str(d.get("did")) == str(self.did):
                return d.get("localip"), d.get("token")
        return None, None


class Vacuum:
    """Uses the local connection first and falls back to the cloud."""

    def __init__(self):
        self.cfg = load_config()
        self.local = LocalBackend(self.cfg["ip"], self.cfg["token"])
        self.channel = None
        self.set_local_only(self.cfg.get("local_only", False), save=False)

    def set_local_only(self, enabled, save=True):
        """Local-only mode: never contact Xiaomi's cloud, not even as a fallback."""
        self.local_only = bool(enabled)
        if self.local_only or not SESSION_FILE.exists():
            self.cloud = None
        else:
            self.cloud = CloudBackend(self.cfg["did"], self.cfg.get("country", "de"))
        if save:
            cfg = load_config()
            cfg["local_only"] = self.local_only
            save_config(cfg)
            self.cfg["local_only"] = self.local_only

    def _run(self, fn):
        try:
            result = fn(self.local)
            self.channel = self.local.name
            return result
        except Exception as local_err:
            if not self.cloud:
                self.channel = None
                why = "local-only mode is on" if self.local_only else "no cloud login saved"
                raise RuntimeError(f"Vacuum not reachable locally ({local_err}); cloud not used because {why}.")
            self._refresh_local_from_cloud()
            try:
                result = fn(self.cloud)
                self.channel = self.cloud.name
                return result
            except Exception as cloud_err:
                self.channel = None
                raise RuntimeError(f"Vacuum not reachable (local: {local_err}; cloud: {cloud_err})")

    def _refresh_local_from_cloud(self):
        """If the vacuum got a new IP or token, pick it up from the cloud for next time."""
        try:
            ip, token = self.cloud.lookup_ip()
        except Exception:
            return
        if ip and token and (ip != self.cfg["ip"] or token != self.cfg["token"]):
            self.cfg.update(ip=ip, token=token)
            save_config(self.cfg)
            self.local = LocalBackend(ip, token)

    def map_points(self, max_age_days=7):
        """Path points of the latest clean, from Xiaomi's cloud history.

        The vacuum pushes event 7.1 ("map-points": batches of "x y type" triplets) while cleaning and
        event 7.2 ("redraw-map") when a new map starts. Returns (start_time, [(x, y, type), ...]).
        Local-only mode cannot fetch the map: the points are only sent to the cloud.
        """
        if not self.cloud:
            raise RuntimeError("The map is only stored in Xiaomi's cloud; turn off local-only mode to see it.")
        cloud, did = self.cloud.cloud, self.cfg["did"]
        now = int(time.time())

        def fetch(key, start):
            out, end = [], now + 60
            while True:
                batch = cloud.call("/user/get_user_device_data", {"did": did, "key": key, "type": "event",
                                                                 "time_start": start, "time_end": end,
                                                                 "limit": 1000}) or []
                out += batch
                if len(batch) < 1000:
                    return out
                end = min(e["time"] for e in batch) - 1

        start = now - max_age_days * 86400
        redraws = fetch("7.2", start)
        if redraws:
            start = max(e["time"] for e in redraws)
        events = sorted(fetch("7.1", start), key=lambda e: e["time"])
        points = []
        for e in events:
            for item in json.loads(e["value"]):
                nums = [int(n) for n in str(item.get("value", "")).split()]
                points += [tuple(nums[i:i + 3]) for i in range(0, len(nums) - 2, 3)]
        self.channel = self.cloud.name
        return start, points

    def status(self):
        return self._run(lambda b: b.get())

    def action(self, name):
        siid, aiid = ACTIONS[name]
        return self._run(lambda b: b.action(siid, aiid))

    def set(self, name, value):
        siid, piid = WRITABLE[name]
        return self._run(lambda b: b.set(siid, piid, value))

    def remote(self, direction):
        value = DIRECTIONS[direction]
        return self._run(lambda b: b.set(8, 1, value))

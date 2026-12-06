"""Minimal Xiaomi cloud client: QR-code login, session storage and signed MIoT RPC calls."""
import base64
import hashlib
import hmac
import json
import os
import random
import string
import time
from pathlib import Path

import requests

from platform_util import IS_WINDOWS, data_dir

SESSION_FILE = data_dir() / "session.json"


def _save_session(session):
    """Store the login session; on Linux/macOS readable by the owner only (it grants account access)."""
    SESSION_FILE.parent.mkdir(parents=True, exist_ok=True)
    SESSION_FILE.write_text(json.dumps(session), encoding="utf-8")
    if not IS_WINDOWS:
        os.chmod(SESSION_FILE, 0o600)


def _rand(n, chars=string.ascii_letters + string.digits):
    return "".join(random.choice(chars) for _ in range(n))


def _user_agent(agent_id):
    return f"Android-7.1.1-1.0.0-ONEPLUS A3010-136-{agent_id} APP/xiaomi.smarthome APPV/62830"


def _strip(text):
    return json.loads(text.replace("&&&START&&&", ""))


# --------------------------------------------------------------------------- login

def qr_login(show_qr):
    """Log in by QR code. show_qr(image_bytes, login_url) must display the code to the user."""
    agent_id = _rand(13, "ABCDEF")
    s = requests.Session()
    s.headers["User-Agent"] = _user_agent(agent_id)
    s.cookies.set("sdkVersion", "accountsdk-18.8.15", domain="mi.com")
    s.cookies.set("deviceId", _rand(16), domain="mi.com")

    r = s.get("https://account.xiaomi.com/longPolling/loginUrl", params={
        "_qrsize": "480", "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue",
        "callback": "https://sts.api.io.mi.com/sts", "_hasLogo": "false",
        "sid": "xiaomiio", "serviceParam": "", "_locale": "en_GB",
        "_dc": str(int(time.time() * 1000)),
    }, timeout=15)
    data = _strip(r.text)
    if data.get("code") not in (0, None) or "lp" not in data:
        raise RuntimeError(f"Could not start QR login: {data}")
    show_qr(s.get(data["qr"], timeout=15).content, data["loginUrl"])

    deadline = time.time() + int(data.get("timeout", 300))
    login = None
    while time.time() < deadline:
        try:
            r = s.get(data["lp"], timeout=60)
        except requests.exceptions.Timeout:
            continue
        if r.status_code == 200 and "ssecurity" in r.text:
            login = _strip(r.text)
            break
        time.sleep(1)
    if not login:
        raise RuntimeError("QR code was not scanned in time.")

    r = s.get(login["location"], headers={"content-type": "application/x-www-form-urlencoded"}, timeout=15)
    service_token = s.cookies.get("serviceToken") or r.cookies.get("serviceToken")
    if not service_token:
        raise RuntimeError("Login succeeded but no serviceToken was returned.")

    session = {
        "userId": str(login["userId"]),
        "ssecurity": login["ssecurity"],
        "serviceToken": service_token,
        "agent_id": agent_id,
        "saved": int(time.time()),
    }
    _save_session(session)
    return session


def _finish_login(s, login, agent_id):
    r = s.get(login["location"], headers={"content-type": "application/x-www-form-urlencoded"}, timeout=15)
    service_token = s.cookies.get("serviceToken") or r.cookies.get("serviceToken")
    if not service_token:
        raise RuntimeError("Login succeeded but no serviceToken was returned.")
    session = {"userId": str(login["userId"]), "ssecurity": login["ssecurity"], "serviceToken": service_token,
               "agent_id": agent_id, "saved": int(time.time())}
    _save_session(session)
    return session


def password_login(username, password, ask_captcha, ask_2fa_done):
    """Username/password login.

    ask_captcha(image_bytes) -> str : show captcha image, return the text the user typed.
    ask_2fa_done(url) -> None       : tell the user to open url to verify, return when they are done.
    """
    agent_id = _rand(13, "ABCDEF")
    s = requests.Session()
    s.headers["User-Agent"] = _user_agent(agent_id)
    s.headers["Content-Type"] = "application/x-www-form-urlencoded"
    for k, v in {"sdkVersion": "accountsdk-18.8.15", "deviceId": _rand(16), "userId": username}.items():
        s.cookies.set(k, v, domain="xiaomi.com")
        s.cookies.set(k, v, domain="mi.com")
    pw_hash = hashlib.md5(password.encode()).hexdigest().upper()

    for attempt in range(6):
        r = s.get("https://account.xiaomi.com/pass/serviceLogin", params={"sid": "xiaomiio", "_json": "true"}, timeout=15)
        step1 = _strip(r.text)
        if "ssecurity" in step1 and step1.get("location"):
            return _finish_login(s, step1, agent_id)
        form = {"sid": "xiaomiio", "hash": pw_hash, "callback": "https://sts.api.io.mi.com/sts",
                "qs": "%3Fsid%3Dxiaomiio%26_json%3Dtrue", "user": username, "_sign": step1.get("_sign", ""),
                "_json": "true"}
        captcha_code = None
        while True:
            data = dict(form)
            if captcha_code:
                data["captCode"] = captcha_code
            r = s.post("https://account.xiaomi.com/pass/serviceLoginAuth2", data=data, timeout=15)
            res = _strip(r.text)
            if res.get("captchaUrl"):
                cu = res["captchaUrl"]
                img = s.get(cu if cu.startswith("http") else "https://account.xiaomi.com" + cu, timeout=15)
                captcha_code = ask_captcha(img.content)
                continue
            break
        if res.get("ssecurity") and res.get("location"):
            return _finish_login(s, res, agent_id)
        if res.get("notificationUrl"):
            ask_2fa_done(res["notificationUrl"])
            continue  # retry with the same device id after the user verified
        raise RuntimeError(f"Login failed (code {res.get('code')}): {res.get('desc') or res.get('description') or res}")
    raise RuntimeError("Login did not complete after verification.")


# --------------------------------------------------------------------------- signed API calls

def _nonce():
    return base64.b64encode(os.urandom(8) + int(time.time() / 60).to_bytes(4, "big")).decode()


def _signed_nonce(ssecurity, nonce):
    return base64.b64encode(hashlib.sha256(base64.b64decode(ssecurity) + base64.b64decode(nonce)).digest()).decode()


class _RC4:
    def __init__(self, key):
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) % 256
            s[i], s[j] = s[j], s[i]
        self.s, self.i, self.j = s, 0, 0
        self.crypt(bytes(1024))  # drop first 1024 bytes

    def crypt(self, data):
        out = bytearray()
        s = self.s
        for b in data:
            self.i = (self.i + 1) % 256
            self.j = (self.j + s[self.i]) % 256
            s[self.i], s[self.j] = s[self.j], s[self.i]
            out.append(b ^ s[(s[self.i] + s[self.j]) % 256])
        return bytes(out)


class MiCloud:
    def __init__(self, country="de", session=None):
        self.session = session or json.loads(SESSION_FILE.read_text(encoding="utf-8"))
        self.base = "https://api.io.mi.com/app" if country == "cn" else f"https://{country}.api.io.mi.com/app"

    def _cookies(self):
        st = self.session["serviceToken"]
        return {"userId": self.session["userId"], "serviceToken": st, "yetAnotherServiceToken": st,
                "locale": "en_GB", "timezone": "GMT+02:00", "is_daylight": "1", "dst_offset": "3600000",
                "channel": "MI_APP_STORE"}

    def _headers(self, extra=None):
        h = {"Accept-Encoding": "identity", "User-Agent": _user_agent(self.session.get("agent_id", "ABCDEF0123456")),
             "Content-Type": "application/x-www-form-urlencoded", "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2"}
        h.update(extra or {})
        return h

    def _call_rc4(self, path, payload):
        url = self.base + path
        nonce = _nonce()
        sn = _signed_nonce(self.session["ssecurity"], nonce)
        key = base64.b64decode(sn)
        sig_path = url.split("com")[1].replace("/app/", "/")

        def enc_sig(params):
            parts = ["POST", sig_path] + [f"{k}={v}" for k, v in params.items()] + [sn]
            return base64.b64encode(hashlib.sha1("&".join(parts).encode()).digest()).decode()

        params = {"data": json.dumps(payload)}
        params["rc4_hash__"] = enc_sig(params)
        rc4 = _RC4(key)
        params = {k: base64.b64encode(rc4.crypt(v.encode())).decode() for k, v in params.items()}
        params["signature"] = enc_sig(params)
        params["ssecurity"] = self.session["ssecurity"]
        params["_nonce"] = nonce
        r = requests.post(url, data=params, cookies=self._cookies(),
                          headers=self._headers({"MIOT-ENCRYPT-ALGORITHM": "ENCRYPT-RC4"}), timeout=15)
        r.raise_for_status()
        return json.loads(_RC4(key).crypt(base64.b64decode(r.text)).decode())

    def _call_hmac(self, path, payload):
        url = self.base + path
        nonce = _nonce()
        sn = _signed_nonce(self.session["ssecurity"], nonce)
        data = json.dumps(payload)
        msg = "&".join([url.split("com")[1].replace("/app/", "/"), sn, nonce, f"data={data}"])
        sig = base64.b64encode(hmac.new(base64.b64decode(sn), msg.encode(), hashlib.sha256).digest()).decode()
        r = requests.post(url, data={"signature": sig, "_nonce": nonce, "data": data},
                          cookies=self._cookies(), headers=self._headers(), timeout=15)
        r.raise_for_status()
        return r.json()

    def call(self, path, payload):
        try:
            res = self._call_rc4(path, payload)
        except Exception:
            res = self._call_hmac(path, payload)
        if res.get("code") not in (0, None):
            raise RuntimeError(f"Cloud error on {path}: {res}")
        return res.get("result")

    # convenience wrappers
    def devices(self):
        """All devices in all homes of the account (newer accounts only list devices per home)."""
        out = list((self.call("/home/device_list", {"getVirtualModel": False, "getHuamiDevices": 0}) or {}).get("list") or [])
        homes = (self.call("/v2/homeroom/gethome", {"fg": True, "fetch_share": True, "fetch_share_dev": True,
                                                    "limit": 300, "app_ver": 7}) or {}).get("homelist") or []
        seen = {d.get("did") for d in out}
        for h in homes:
            res = self.call("/v2/home/home_device_list", {"home_owner": int(h["uid"]), "home_id": int(h["id"]),
                                                          "limit": 200, "get_split_device": True, "support_card": True})
            for d in (res or {}).get("device_info") or []:
                if d.get("did") not in seen:
                    out.append(d)
                    seen.add(d.get("did"))
        return out

    def get_props(self, did, props):
        """props: list of (siid, piid)"""
        return self.call("/miotspec/prop/get", {"params": [{"did": did, "siid": s, "piid": p} for s, p in props]})

    def set_prop(self, did, siid, piid, value):
        return self.call("/miotspec/prop/set", {"params": [{"did": did, "siid": siid, "piid": piid, "value": value}]})

    def action(self, did, siid, aiid, args=None):
        return self.call("/miotspec/action", {"params": {"did": did, "siid": siid, "aiid": aiid, "in": args or []}})

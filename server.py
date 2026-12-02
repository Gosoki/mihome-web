"""mihome-web：网页版米家中控台。

设备列表、场景、读写属性都走米家云（mijiaAPI）；有 token 和内网 IP 的 Wi-Fi 设备优先在局域网里用 miio 直连，
失败再回落到云端。只监听内网，不做登录。
"""
import ipaddress
import json
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import requests
from mijiaAPI import mijiaAPI

import miio
import spec

HERE = Path(__file__).parent
CARD_READINGS = ("temperature", "relative-humidity", "occupancy-status")
# 只有这些服务里的「开关」才算设备的主开关（排除指示灯、闹钟之类）
POWER_SERVICES = {"light", "switch", "outlet", "fan", "air-purifier", "heater", "air-conditioner",
                  "humidifier", "dehumidifier", "camera-control", "television"}
LOCAL_BACKOFF = 600  # 本地直连失败后，这台设备多少秒内直接走云


def log(*a):
    print(time.strftime("%m-%d %H:%M:%S"), *a, flush=True)


def default_timeouts(seconds):
    """mijiaAPI 有的请求没设超时，碰上小米云不回应会一直卡住。"""
    orig = requests.Session.request

    def request(self, *a, **kw):
        if kw.get("timeout") is None:
            kw["timeout"] = seconds
        return orig(self, *a, **kw)

    requests.Session.request = request


def is_private(ip):
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


class Hub:
    def __init__(self, cfg):
        self.cfg = cfg
        self.api = mijiaAPI(str((HERE / cfg["auth"]).resolve()))
        self.cloud_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(8)
        self.home = None
        self.rooms = []
        self.devices = {}     # did → 设备信息（含 spec、card）
        self.scenes = []
        self.local = {}       # did → miio.Device
        self.local_bad = {}   # did → 失败时间
        self.legacy = set()   # 只认老 miio 指令的设备
        self.loaded_at = 0
        self.state_cache = (0, {})
        self.refresh()

    # ---------- 设备列表 ----------
    def cloud(self, fn, *a):
        with self.cloud_lock:
            return fn(*a)

    def refresh(self):
        homes = self.cloud(self.api.get_homes_list)
        want = self.cfg.get("home", "")
        home = next((h for h in homes if h["name"] == want), None) if want else (homes[0] if len(homes) == 1 else None)
        if not home:
            raise SystemExit(f"请在 config.toml 的 home 里写家庭名，可选：{[h['name'] for h in homes]}")
        room_of = {d: r["id"] for r in home.get("roomlist", []) for d in r.get("dids", [])}
        devs = self.cloud(self.api.get_devices_list, home["id"])
        devices = {}
        for d in devs:
            sp = spec.load(d.get("spec_type"), HERE / "spec-cache")
            dev = {
                "did": d["did"], "name": d.get("name", ""), "model": d.get("model", ""),
                "room": room_of.get(d["did"], ""), "online": bool(d.get("isOnline")),
                "spec": sp, "card": self.card_of(sp),
                "local": bool(d.get("pid") == 0 and d.get("token") and is_private(d.get("localip") or "")),
            }
            devices[d["did"]] = dev
            if dev["local"]:
                old = self.local.get(d["did"])
                if not old or old.ip != d["localip"]:
                    self.local[d["did"]] = miio.Device(d["localip"], d["token"], self.cfg.get("local_timeout", 1.0))
        self.home = home
        self.rooms = [{"id": r["id"], "name": r["name"]} for r in home.get("roomlist", [])]
        self.devices = devices
        try:
            self.scenes = [{"id": s["scene_id"], "name": s["name"]} for s in self.cloud(self.api.get_scenes_list, home["id"])]
        except Exception as e:  # 场景取不到不影响设备
            log("场景列表失败", e)
        self.loaded_at = time.time()
        log(f"设备 {len(devices)} 台（本地直连 {sum(d['local'] for d in devices.values())} 台），场景 {len(self.scenes)} 个")

    @staticmethod
    def card_of(sp):
        """卡片上要显示的属性：主开关 + 温湿度/有人。"""
        card = {"power": None, "readings": [], "onoff": None}
        if not sp:
            return card
        for s in sp["services"]:
            for p in s["props"]:
                if card["power"] is None and s["key"] in POWER_SERVICES and p["key"] == "on" and p["format"] == "bool" and p["w"]:
                    card["power"] = [s["siid"], p["piid"]]
                if p["key"] in CARD_READINGS and p["r"] and len(card["readings"]) < 2:
                    card["readings"].append([s["siid"], p["piid"]])
            if card["onoff"] is None:  # 红外设备只有「开」「关」动作
                acts = {a["key"]: a["aiid"] for a in s["actions"] if not a["in"]}
                if "turn-on" in acts and "turn-off" in acts:
                    card["onoff"] = [s["siid"], acts["turn-on"], acts["turn-off"]]
        if card["power"]:  # 插座、灯自带的芯片温度之类不往卡片上放
            card["readings"] = []
        return card

    def public_devices(self):
        return [{k: d[k] for k in ("did", "name", "model", "room", "online", "local", "card")} | {"has_spec": bool(d["spec"])}
                for d in self.devices.values()]

    # ---------- 读写 ----------
    def try_legacy(self, did):
        """老款 Yeelight 不认 MIoT 指令，只认 get_prop / set_power。认得就记下来。"""
        if not self.devices.get(did, {}).get("model", "").startswith("yeelink."):
            return False
        try:
            if self.local[did].send("get_prop", ["power"])[0] in ("on", "off"):
                self.legacy.add(did)
                log("老协议设备，主开关走本地 get_prop/set_power", self.devices[did]["name"])
                return True
        except (miio.MiioError, IndexError, TypeError):
            pass
        return False

    def local_ok(self, did):
        return did in self.local and time.time() - self.local_bad.get(did, 0) > LOCAL_BACKOFF

    def get_props(self, items):
        """items: [(did, siid, piid)] → {"did/siid/piid": value}"""
        out, by_dev = {}, {}
        for did, s, p in items:
            by_dev.setdefault(did, []).append((s, p))
        cloud_items = []

        def read_local(did, sp):
            """返回 (did, {(siid, piid): 值}, 没读到要交给云的 [(siid, piid)])"""
            dev = self.local[did]
            try:
                if did in self.legacy:  # 老协议只本地读主开关
                    pw = tuple(self.devices[did]["card"]["power"] or ())
                    got = {pw: dev.send("get_prop", ["power"])[0] == "on"} if pw in sp else {}
                    return did, got, [x for x in sp if x not in got]
                res = dev.get_properties(sp)
                return did, {(r["siid"], r["piid"]): r.get("value") for r in res if r.get("code", 0) == 0}, []
            except miio.MiioError as e:
                if did not in self.legacy and self.try_legacy(did):
                    return read_local(did, sp)
                self.local_bad[did] = time.time()
                log("本地读失败，改走云", self.devices.get(did, {}).get("name"), e)
                return did, {}, sp

        futs = [self.pool.submit(read_local, did, sp) for did, sp in by_dev.items() if self.local_ok(did)]
        done = set()
        for f in futs:
            did, got, rest = f.result()
            done.add(did)
            for (s_, p_), v in got.items():
                out[f"{did}/{s_}/{p_}"] = v
            cloud_items += [{"did": did, "siid": s_, "piid": p_} for s_, p_ in rest]
        for did, sp in by_dev.items():
            if did not in done:
                cloud_items += [{"did": did, "siid": s_, "piid": p_} for s_, p_ in sp]
        for i in range(0, len(cloud_items), 40):
            try:
                res = self.cloud(self.api.get_devices_prop, cloud_items[i:i + 40])
            except Exception as e:
                log("云端读失败", e)
                continue
            for r in res or []:
                if r.get("code", 0) == 0 and "value" in r:
                    out[f"{r['did']}/{r['siid']}/{r['piid']}"] = r["value"]
        return out

    def state(self):
        """所有设备卡片上的值，2 秒内重复请求直接用缓存。"""
        t, cached = self.state_cache
        if time.time() - t < 2:
            return cached
        if time.time() - self.loaded_at > self.cfg.get("refresh_min", 10) * 60:
            try:
                self.refresh()
            except Exception as e:
                log("刷新设备列表失败", e)
        items = []
        for d in self.devices.values():
            if not d["online"]:
                continue
            c = d["card"]
            for sp in ([c["power"]] if c["power"] else []) + c["readings"]:
                items.append((d["did"], *sp))
        vals = self.get_props(items)
        self.state_cache = (time.time(), vals)
        return vals

    def set_prop(self, did, siid, piid, value):
        t = time.time()
        legacy_power = did in self.legacy and [siid, piid] == self.devices[did]["card"]["power"]
        if self.local_ok(did) and (did not in self.legacy or legacy_power):
            try:
                if legacy_power:
                    if self.local[did].send("set_power", ["on" if value else "off", "smooth", 500]) != ["ok"]:
                        raise miio.MiioError("set_power 没回 ok")
                else:
                    self.local[did].set_property(siid, piid, value)
                self.state_cache = (0, {})
                return {"ok": True, "via": "本地", "ms": round((time.time() - t) * 1000)}
            except miio.MiioError as e:
                self.local_bad[did] = time.time()
                log("本地写失败，改走云", self.devices.get(did, {}).get("name"), e)
        r = self.cloud(self.api.set_devices_prop, {"did": did, "siid": siid, "piid": piid, "value": value})
        self.state_cache = (0, {})
        ok = isinstance(r, dict) and r.get("code", 0) in (0, 1)
        return {"ok": ok, "via": "云端", "ms": round((time.time() - t) * 1000), "detail": None if ok else r}

    def action(self, did, siid, aiid, ins):
        t = time.time()
        if self.local_ok(did) and did not in self.legacy:
            try:
                self.local[did].action(siid, aiid, ins)
                return {"ok": True, "via": "本地", "ms": round((time.time() - t) * 1000)}
            except miio.MiioError as e:
                self.local_bad[did] = time.time()
                log("本地动作失败，改走云", self.devices.get(did, {}).get("name"), e)
        r = self.cloud(self.api.run_action, {"did": did, "siid": siid, "aiid": aiid, "value": ins})
        ok = isinstance(r, dict) and r.get("code", 0) in (0, 1)
        return {"ok": ok, "via": "云端", "ms": round((time.time() - t) * 1000), "detail": None if ok else r}

    def run_scene(self, scene_id):
        t = time.time()
        ok = self.cloud(self.api.run_scene, scene_id, self.home["id"])
        return {"ok": bool(ok), "via": "云端", "ms": round((time.time() - t) * 1000)}


def make_handler(hub):
    static = HERE / "static"

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                return self._send(200, (static / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/home":
                return self._send(200, {"home": hub.home["name"], "rooms": hub.rooms,
                                        "devices": hub.public_devices(), "scenes": hub.scenes})
            if path == "/api/state":
                return self._send(200, hub.state())
            if path.startswith("/api/spec/"):
                d = hub.devices.get(path.rsplit("/", 1)[1])
                return self._send(200, d["spec"]) if d and d["spec"] else self._send(404, {"error": "无规格"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                path = self.path
                if path == "/api/get":
                    vals = hub.get_props([(i["did"], int(i["siid"]), int(i["piid"])) for i in body["items"]])
                    return self._send(200, vals)
                if path == "/api/set":
                    r = hub.set_prop(body["did"], int(body["siid"]), int(body["piid"]), body["value"])
                elif path == "/api/action":
                    r = hub.action(body["did"], int(body["siid"]), int(body["aiid"]), body.get("in", []))
                elif path == "/api/scene":
                    r = hub.run_scene(body["id"])
                else:
                    return self._send(404, {"error": "not found"})
                name = hub.devices.get(body.get("did"), {}).get("name", body.get("id"))
                log(path, name, {k: v for k, v in body.items() if k != "did"}, "→", r)
                self._send(200, r)
            except Exception as e:
                log("请求出错", self.path, repr(e))
                self._send(500, {"ok": False, "error": str(e)})

    return H


def main():
    with open(HERE / "config.toml", "rb") as f:
        cfg = tomllib.load(f)
    default_timeouts(cfg.get("cloud_timeout", 5))
    hub = Hub(cfg)
    srv = ThreadingHTTPServer((cfg.get("bind", "0.0.0.0"), cfg.get("port", 12347)), make_handler(hub))
    log(f"监听 {srv.server_address}")
    srv.serve_forever()


if __name__ == "__main__":
    main()

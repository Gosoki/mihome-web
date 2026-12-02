"""mihome-web：网页版米家中控台。

设备列表、场景、读写属性都走米家云（mijiaAPI）；有 token 和内网 IP 的 Wi-Fi 设备优先在局域网里用 miio 直连，
失败再回落到云端。只监听内网，不做登录。网页上的设置存在 data/settings.json。
"""
import ipaddress
import json
import threading
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import requests
from mijiaAPI import mijiaAPI

import miio
import spec

HERE = Path(__file__).parent
CARD_READINGS = ("temperature", "relative-humidity", "occupancy-status")
# 只有这些服务里的「开关」才算设备的主开关（排除指示灯、闹钟之类）。
# 摄像机的开关是休眠（停监控、停录像），不放卡片上一键关，要在详情里操作
POWER_SERVICES = {"light", "switch", "outlet", "fan", "air-purifier", "heater", "air-conditioner",
                  "humidifier", "dehumidifier", "television"}
LOCAL_BACKOFF = 120  # 本地直连（重试后仍）失败，这台设备多少秒内直接走云
STATE_TTL_LOCAL = 2   # 卡片状态缓存：本地读的设备
STATE_TTL_CLOUD = 30  # 走云的设备（蓝牙、红外等）：云上的值本来就是设备上报时才变，读勤了也不会更新，少打小米云
ICON_TYPES = {".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon"}  # data/ 里自定义图标的类型
DEFAULT_SETTINGS = {
    "home": "",                  # 空 = 用 config.toml 里的，再没有就用第一个家庭
    "hide_offline": False,
    "hide_useless": False,       # 隐藏既不能控制、也没有读数的设备（无线开关、打印机之类）
    "refresh_sec": 5,
    "default_tab": "all",
    "names": {},                 # did → 自定义名称（只存在这里，不改米家）
    "hidden": [],                # 隐藏的 did
    "pinned": [],                # 首页上的东西，按顺序："d:<did>" 设备、"s:<scene_id>" 场景
    "order": [],                 # 「全部」里拖出来的设备顺序（did），没排过的按默认规则排在后面
}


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
        auth = (HERE / cfg["auth"]).resolve()
        auth.parent.mkdir(parents=True, exist_ok=True)
        self.api = mijiaAPI(str(auth))
        self.settings_path = HERE / "data" / "settings.json"
        self.settings = dict(DEFAULT_SETTINGS)
        if self.settings_path.exists():
            self.settings |= json.loads(self.settings_path.read_text(encoding="utf-8"))
        self.homes = []
        self.error = ""
        self.login = {"state": "idle", "msg": ""}
        self.login_lock = threading.Lock()
        self.cloud_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(8)
        self.home = None
        self.rooms = []
        self.devices = {}     # did → 设备信息（含 spec、card）
        self.scenes = []
        self.local = {}       # did → miio.Device
        self.local_bad = {}   # did → 失败时间
        self.legacy = set()   # 只认老 miio 指令的设备
        self.miot_ok = set()  # 本地回过 MIoT 指令的设备，之后超时也不会被当成老设备
        self.loaded_at = 0
        self.state_cache = {}  # did → (读取时间, {"did/siid/piid": 值})
        self.try_refresh()

    # ---------- 设备列表 ----------
    def cloud(self, fn, *a):
        with self.cloud_lock:
            return fn(*a)

    def try_refresh(self):
        try:
            if not self.api.available:
                self.error = "需要登录米家账号"
                log(self.error)
                return False
            self.refresh()
            self.error = ""
            return True
        except Exception as e:
            self.error = f"加载设备失败：{e}"
            log(self.error)
            return False

    def refresh(self):
        homes = self.cloud(self.api.get_homes_list)
        self.homes = [h["name"] for h in homes]
        want = self.settings["home"] or self.cfg.get("home", "")
        home = next((h for h in homes if h["name"] == want), homes[0] if homes else None)
        if not home:
            raise RuntimeError("这个米家账号下没有家庭")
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
        card = {"power": None, "readings": [], "onoff": None, "occupancy": False}  # occupancy：人体传感器
        if not sp:
            return card
        for s in sp["services"]:
            for p in s["props"]:
                if card["power"] is None and s["key"] in POWER_SERVICES and p["key"] == "on" and p["format"] == "bool" and p["w"]:
                    card["power"] = [s["siid"], p["piid"]]
                if p["key"] in CARD_READINGS and p["r"] and len(card["readings"]) < 2:
                    card["readings"].append([s["siid"], p["piid"]])
                    card["occupancy"] |= p["key"] == "occupancy-status"
            if card["onoff"] is None:  # 红外设备只有「开」「关」动作
                acts = {a["key"]: a["aiid"] for a in s["actions"] if not a["in"]}
                if "turn-on" in acts and "turn-off" in acts:
                    card["onoff"] = [s["siid"], acts["turn-on"], acts["turn-off"]]
        if card["power"]:  # 插座、灯自带的芯片温度之类不往卡片上放
            card["readings"] = []
        return card

    def public_devices(self):
        names = self.settings["names"]
        out = []
        for d in self.devices.values():
            c, sp = d["card"], d["spec"] or {"services": []}
            usable = any(p["w"] for s in sp["services"] for p in s["props"]) or any(
                not a["in"] for s in sp["services"] for a in s["actions"])
            out.append({k: d[k] for k in ("did", "model", "room", "online", "local", "card")} | {
                "name": names.get(d["did"]) or d["name"], "cloud_name": d["name"],
                "has_spec": bool(d["spec"]), "useless": not (usable or c["readings"])})
        return out

    # ---------- 设置和登录 ----------
    def public_settings(self):
        return self.settings | {"homes": self.homes, "current_home": self.home["name"] if self.home else "",
                                "logged_in": self.home is not None or bool(self.api.available), "login": self.login}

    def update_settings(self, body):
        old_home = self.settings["home"]
        for k, v in body.items():
            if k in DEFAULT_SETTINGS and type(v) is type(DEFAULT_SETTINGS[k]):
                self.settings[k] = v
        self.settings["refresh_sec"] = min(max(self.settings["refresh_sec"], 2), 300)
        self.settings["names"] = {k: str(v)[:40] for k, v in self.settings["names"].items() if str(v).strip()}
        self.settings["pinned"] = list(dict.fromkeys(str(x) for x in self.settings["pinned"] if str(x)[:2] in ("d:", "s:")))
        self.settings["order"] = list(dict.fromkeys(str(x) for x in self.settings["order"]))
        self.settings_path.parent.mkdir(exist_ok=True)
        self.settings_path.write_text(json.dumps(self.settings, ensure_ascii=False, indent=1), encoding="utf-8")
        if self.settings["home"] != old_home:
            self.state_cache = {}
            self.try_refresh()
        return self.public_settings()

    def start_login(self):
        """网页扫码登录：返回二维码 SVG，后台线程等待扫码完成。"""
        import qrcode
        import qrcode.image.svg
        with self.login_lock:
            if self.login["state"] == "waiting":
                return self.login
            data = self.api._get_qr_login_data()
            if data.get("refreshed"):
                self.login = {"state": "ok", "msg": "登录仍然有效，已刷新"}
                self.try_refresh()
                return self.login
            svg = qrcode.make(data["loginUrl"], image_factory=qrcode.image.svg.SvgPathImage).to_string(encoding="unicode")
            self.login = {"state": "waiting", "msg": "请用米家 App 扫码，2 分钟内有效", "svg": svg}
            threading.Thread(target=self._finish_login, args=(data,), daemon=True).start()
            return self.login

    def _finish_login(self, data):
        try:
            self.api._complete_qr_login(data)
            self.api._available_cache_time = 0
            self.login = {"state": "ok", "msg": "登录成功"}
            log("米家扫码登录成功")
            self.try_refresh()
        except Exception as e:
            self.login = {"state": "error", "msg": f"登录失败：{e}"}
            log(self.login["msg"])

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

            def once():
                if did in self.legacy:  # 老协议只本地读主开关
                    pw = tuple(self.devices[did]["card"]["power"] or ())
                    got = {pw: dev.send("get_prop", ["power"])[0] == "on"} if pw in sp else {}
                    return did, got, [x for x in sp if x not in got]
                res = dev.get_properties(sp)
                self.miot_ok.add(did)
                return did, {(r["siid"], r["piid"]): r.get("value") for r in res if r.get("code", 0) == 0}, []

            try:
                try:
                    return once()
                except miio.MiioTimeout:  # Wi-Fi 上偶尔丢一个 UDP 包：读是幂等的，重试一次再说
                    return once()
            except miio.MiioError as e:
                # 连着两次没回才可能是不认 MIoT 的老设备；回过 MIoT 的就只是这会儿连不上
                if did not in self.legacy and did not in self.miot_ok and isinstance(e, miio.MiioTimeout)                         and self.try_legacy(did):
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

    def state(self, dids=None):
        """设备卡片上的值。dids 为空就是全部设备；只读页面当前显示的那些，挂屏只看首页时不用把整个家都拉一遍。
        按设备缓存（本地 2 秒、走云 30 秒），几个页面同时开着时共用。"""
        if self.home is None:
            return {}
        if time.time() - self.loaded_at > self.cfg.get("refresh_min", 30) * 60:
            try:
                self.refresh()
            except Exception as e:
                log("刷新设备列表失败", e)
        now, out, items, stale = time.time(), {}, [], []
        for did in (dids if dids is not None else list(self.devices)):
            d = self.devices.get(did)
            if not d or not d["online"]:
                continue
            t, vals, ttl = self.state_cache.get(did, (0, {}, 0))
            if now - t < ttl:
                out |= vals
                continue
            stale.append(did)
            c = d["card"]
            for sp in ([c["power"]] if c["power"] else []) + c["readings"]:
                items.append((did, *sp))
        vals = self.get_props(items) if items else {}
        for did in stale:
            mine = {k: v for k, v in vals.items() if k.startswith(did + "/")}
            ttl = STATE_TTL_LOCAL if self.local_ok(did) else STATE_TTL_CLOUD
            self.state_cache[did] = (now, mine, ttl)
            out |= mine
        return out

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
                self.state_cache.pop(did, None)
                return {"ok": True, "via": "本地", "ms": round((time.time() - t) * 1000)}
            except miio.MiioError as e:
                self.local_bad[did] = time.time()
                log("本地写失败，改走云", self.devices.get(did, {}).get("name"), e)
        r = self.cloud(self.api.set_devices_prop, {"did": did, "siid": siid, "piid": piid, "value": value})
        self.state_cache.pop(did, None)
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
            if path in ("/", "/index.html", "/home"):  # /home：挂屏用，只显示首页
                return self._send(200, (static / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path in ("/favicon.ico", "/favicon.svg"):  # /favicon.ico 也给，别的页面（比如 hiyori）按惯例来取
                # data/favicon.png|svg|ico（git 忽略）可换成本机自己的图标，没有就用仓库自带的 SVG
                for f in (HERE / "data" / n for n in ("favicon.png", "favicon.svg", "favicon.ico")):
                    if f.is_file():
                        return self._send(200, f.read_bytes(), ICON_TYPES[f.suffix])
                return self._send(200, (static / "favicon.svg").read_bytes(), "image/svg+xml")
            if path == "/api/home":
                if hub.home is None:
                    return self._send(200, {"ready": False, "error": hub.error})
                return self._send(200, {"ready": True, "home": hub.home["name"], "rooms": hub.rooms,
                                        "devices": hub.public_devices(), "scenes": hub.scenes})
            if path == "/api/settings":
                return self._send(200, hub.public_settings())
            if path == "/api/state":  # ?dids=a,b,c 只读这几台；不带就是全部
                q = parse_qs(urlsplit(self.path).query).get("dids")
                return self._send(200, hub.state(q[0].split(",") if q else None))
            if path.startswith("/api/spec/"):
                d = hub.devices.get(path.rsplit("/", 1)[1])
                return self._send(200, d["spec"]) if d and d["spec"] else self._send(404, {"error": "无规格"})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
                path = self.path
                if path == "/api/settings":
                    return self._send(200, hub.update_settings(body))
                if path == "/api/login":
                    return self._send(200, hub.start_login())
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

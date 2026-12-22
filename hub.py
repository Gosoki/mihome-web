"""中控台的核心：设备列表、每台设备的最新状态、后台轮询、控制、设置。

状态由后台线程去读，页面只看缓存、有变化再推送，所以慢的或失联的设备拖不住页面。
设备列表（含局域网直连要用的 token）存一份在 auth/ 里：断网、小米云挂了、登录过期时，照样能开出页面、控制本地设备。
"""
import ipaddress
import json
import queue
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import miio
import spec
from cloud import CloudError, write_private

# 只有这些服务里的「开关」才算设备的主开关（排除指示灯、闹钟之类）。
# 摄像机的开关是休眠（停监控、停录像），不放卡片上一键关，要在详情里操作
POWER_SERVICES = {"light", "switch", "outlet", "fan", "air-purifier", "heater", "air-conditioner",
                  "humidifier", "dehumidifier", "television"}
READINGS = ("temperature", "relative-humidity", "occupancy-status")
LIGHT_KEYS = {"brightness": "bright", "color-temperature": "ct", "color": "color"}
BATTERY_KEYS = ("battery-level", "ble-battery-level")
# 老款 Yeelight 不认 MIoT，只认这套旧指令：规格里的属性 → (读的名字, 读回来的转换, 写指令, 写的转换)
LEGACY = {
    "on": ("power", lambda v: v == "on", "set_power", lambda v: "on" if v else "off"),
    "brightness": ("bright", int, "set_bright", int),
    "color-temperature": ("ct", int, "set_ct_abx", int),
    "color": ("rgb", int, "set_rgb", int),
}
# 重复执行一次也没关系的动作：没收到回应时可以改走云端再来一次；其余的（切换、步进）不行，会执行两遍
REPEATABLE = {"turn-on", "turn-off", "play", "pause", "stop", "mute-on", "mute-off", "stop-alarm"}

LOCAL_BACKOFF = 60     # 本地连续没回应，这台设备多少秒内先走云
CLOUD_SEC = 30         # 走云的设备多久读一次：云上的值本来就是设备上报时才变，读勤了也没用
SAMPLE_SEC = 600       # 没人看页面时，多久记一次温湿度
BATTERY_SEC = 3600
PROTO_TTL = 86400      # 判定「不支持本地」之后多久再试一次
HOLD_LOCAL, HOLD_CLOUD = 1.5, 8  # 刚设过的值，多少秒内不让读回来的旧值盖掉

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
    sys.stdout.write(" ".join([time.strftime("%m-%d %H:%M:%S"), *map(str, a)]) + "\n")  # 一次写一整行，几个线程同时记也不会串行
    sys.stdout.flush()


def is_private(ip):
    try:
        return ipaddress.ip_address(ip).is_private
    except ValueError:
        return False


class BadRequest(Exception):
    """参数不对（页面或调用方的问题），给 400"""


def card_of(sp):
    """卡片上要显示、要读的属性：主开关、亮度色温、功率、温湿度 / 有人、电量。"""
    card = {"power": None, "readings": [], "onoff": None, "occupancy": False,
            "bright": None, "ct": None, "color": None, "watt": None, "battery": None}
    for s in (sp or {"services": []})["services"]:
        for p in s["props"]:
            at = [s["siid"], p["piid"]]
            if card["power"] is None and s["key"] in POWER_SERVICES and p["key"] == "on" and p["format"] == "bool" and p["w"]:
                card["power"] = at
            if s["key"] == "light" and p["key"] in LIGHT_KEYS and p["r"] and p["w"] and p["range"]:
                k = LIGHT_KEYS[p["key"]]
                card[k] = card[k] or at + p["range"][:2]
            if p["key"] == "electric-power" and p["unit"] == "watt" and p["r"]:
                card["watt"] = card["watt"] or at
            if p["key"] in BATTERY_KEYS and p["r"]:
                card["battery"] = card["battery"] or at
            if p["key"] in READINGS and p["r"] and len(card["readings"]) < 2:
                card["readings"].append(at)
                card["occupancy"] |= p["key"] == "occupancy-status"
        if card["onoff"] is None:  # 红外设备只有「开」「关」动作
            acts = {a["key"]: a["aiid"] for a in s["actions"] if not a["in"]}
            if "turn-on" in acts and "turn-off" in acts:
                card["onoff"] = [s["siid"], acts["turn-on"], acts["turn-off"]]
    if card["power"]:  # 插座、灯自带的芯片温度之类不往卡片上放
        card["readings"] = []
    return card


class Dev:
    """一台设备：米家给的信息 + 这边探出来的本地能力 + 最新状态。"""

    def __init__(self, raw, sp, room, cfg, old=None):
        self.raw = {k: raw.get(k) for k in ("did", "name", "model", "spec_type", "token", "localip", "pid", "isOnline")}
        self.did, self.name, self.model = raw["did"], raw.get("name") or "", raw.get("model") or ""
        self.room, self.spec, self.card = room, sp, card_of(sp)
        self.cloud_online = bool(raw.get("isOnline"))
        self.miio = None
        ip, token = raw.get("localip") or "", raw.get("token") or ""
        if raw.get("pid") == 0 and token and is_private(ip) and sp:
            if old and old.miio and (old.miio.ip, old.miio.token_hex) == (ip, token):
                self.miio = old.miio
            else:
                self.miio = miio.Device(ip, token, cfg.get("local_timeout", 1.0), cfg.get("miio_port", 54321))
        # 本地说哪种话："miot" / "legacy"（老款 Yeelight）/ "none"（在线但不支持本地）/ ""（还不知道）
        same = old and old.model == self.model
        self.proto = old.proto if same else (raw.get("proto") or "")
        self.proto_at = old.proto_at if same else (raw.get("proto_at") or 0)
        self.none_votes = 0
        c = self.card
        self.watch = [tuple(x[:2]) for x in (c["power"], c["bright"], c["ct"], c["color"], c["watt"], *c["readings"]) if x]  # 卡片要用到的属性
        self.tracked = {*self.watch, *([tuple(c["battery"])] if c["battery"] else [])}
        self.bad = old.bad if same else set()       # 会让设备回坏包的属性：固定走云
        self.local_ok_at = old.local_ok_at if old else 0
        self.local_bad_at = old.local_bad_at if old else 0
        self.vals = old.vals if same else {}        # (siid, piid) → [值, 上报或读到的时间]
        self.hold = old.hold if same else {}        # (siid, piid) → 在这之前不接受读回来的不同值
        self.due = self.rest_at = 0                 # 下次该读的时间（整台 / 本地读不了、要走云的那几个属性）
        self.busy = False                           # 正在读
        self.sent = None                            # 上次推送出去的内容

    def prop(self, siid, piid):
        return next((p for s in (self.spec or {"services": []})["services"] if s["siid"] == siid
                     for p in s["props"] if p["piid"] == piid), None)

    def legacy_key(self, siid, piid):
        """老协议能不能管这个属性（只管灯这个服务里的那几个）"""
        for s in self.spec["services"]:
            if s["siid"] == siid and s["key"] == "light":
                return next((p["key"] for p in s["props"] if p["piid"] == piid and p["key"] in LEGACY), None)
        return None

    @property
    def local_capable(self):
        return self.miio is not None and not (self.proto == "none" and time.time() - self.proto_at < PROTO_TTL)

    @property
    def local_ready(self):
        """现在就可以走本地"""
        return self.local_capable and time.time() - self.local_bad_at > LOCAL_BACKOFF

    @property
    def online(self):
        return self.cloud_online or self.local_ok_at > self.local_bad_at


    def public(self):
        return {"online": self.online, "local": bool(self.local_ready and self.proto in ("miot", "legacy")),
                "p": {f"{s}/{p}": v for (s, p), v in self.vals.items()}}


class Hub:
    def __init__(self, cfg, cloud, data_dir, auth_dir, cache_dir, history=None):
        self.cfg, self.cloud, self.history = cfg, cloud, history
        self.settings_path = data_dir / "settings.json"
        self.home_cache = auth_dir / "home-cache.json"
        self.spec_cache = cache_dir
        self.lock = threading.RLock()
        self.settings = self._load_settings()
        self.home, self.homes, self.rooms, self.devices, self.scenes = None, [], [], {}, []
        self.loaded_at = 0          # 上次成功从小米云拉设备列表的时间
        self.retry_at, self.retry_gap = 0, 0
        self.want_refresh = False   # 有理由提前刷新设备列表（有人打开页面、有设备突然不回应），最多 5 分钟一次
        self.cloud_state = {"kind": "ok", "msg": ""}   # ok / net / login / api
        self.net_fails = 0
        self.login = {"state": "idle", "msg": ""}
        self.login_lock = threading.Lock()
        self.refresh_lock = threading.Lock()
        self.clients = {}           # 队列 → 关心的 did 集合（None = 全部）
        self.cloud_busy = False
        self.sample_at = self.battery_at = 0
        self.local_pool = ThreadPoolExecutor(16, "local")
        self.cloud_pool = ThreadPoolExecutor(4, "cloud")
        self.wake = threading.Event()
        self._load_home_cache()

    def start(self):
        if not self.cloud.has_login:  # 没登录过就不会去拉设备列表，得在这里说清楚
            self._cloud_failed(CloudError("login", "还没有登录米家账号"))
        threading.Thread(target=self._loop, name="poll", daemon=True).start()

    # ---------- 设置 ----------
    def _load_settings(self):
        s = json.loads(json.dumps(DEFAULT_SETTINGS))
        try:
            got = json.loads(self.settings_path.read_text(encoding="utf-8"))
            s |= {k: v for k, v in got.items() if k in s and type(v) is type(s[k])}
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:  # 坏了也要能启动；原文件留着，别被下一次保存盖掉
            log("设置文件读不出来，先用默认设置", e)
            self.settings_path.replace(self.settings_path.with_suffix(".bad.json"))
        return s

    def public_settings(self):
        return self.settings | {"homes": self.homes, "current_home": self.home["name"] if self.home else "",
                                "logged_in": self.cloud.has_login, "login": self.login, "loaded_at": int(self.loaded_at)}

    def update_settings(self, body):
        with self.lock:
            s, old_home = dict(self.settings), self.settings["home"]
            for k, v in body.items():
                if k in DEFAULT_SETTINGS and type(v) is type(DEFAULT_SETTINGS[k]):
                    s[k] = v
            s["refresh_sec"] = min(max(s["refresh_sec"], 2), 300)
            s["names"] = {str(k): str(v).strip()[:40] for k, v in s["names"].items() if str(v).strip()}
            s["pinned"] = list(dict.fromkeys(str(x) for x in s["pinned"] if str(x)[:2] in ("d:", "s:")))
            s["order"] = list(dict.fromkeys(str(x) for x in s["order"]))
            s["hidden"] = list(dict.fromkeys(str(x) for x in s["hidden"]))
            write_private(self.settings_path, s)
            self.settings = s
        if s["home"] != old_home:
            self.refresh()
        self._push("settings", self.public_settings())
        return self.public_settings()

    # ---------- 设备列表 ----------
    def _load_home_cache(self):
        try:
            c = json.loads(self.home_cache.read_text(encoding="utf-8"))
            want = self.settings["home"] or self.cfg.get("home", "")
            if want and c["home"]["name"] != want:
                return
            self._apply(c["home"], c["devices"], c["scenes"], c["homes"])
            log(f"先用上次的设备列表：{len(self.devices)} 台")
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            log("设备列表缓存读不出来，忽略", repr(e))

    def _save_home_cache(self):
        with self.lock:
            devs = [d.raw | {"proto": d.proto, "proto_at": d.proto_at} for d in self.devices.values()]
            data = {"home": self.home, "homes": self.homes, "scenes": self.scenes, "devices": devs}
        write_private(self.home_cache, data)

    def _apply(self, home, raws, scenes, homes):
        # 新型号要上网取规格，并行取，一个慢的不拖累全部
        types = list(dict.fromkeys(r.get("spec_type") for r in raws))
        with ThreadPoolExecutor(6) as pool:
            specs = dict(zip(types, pool.map(lambda t: spec.load(t, self.spec_cache), types)))
        room_of = {str(d): str(r["id"]) for r in home.get("roomlist") or [] for d in r.get("dids") or []}
        with self.lock:
            old = self.devices
            self.devices = {r["did"]: Dev(r, specs.get(r.get("spec_type")), room_of.get(r["did"], ""), self.cfg, old.get(r["did"]))
                            for r in raws}
            self.home = {"id": home["id"], "name": home["name"],
                         "roomlist": [{"id": r["id"], "name": r["name"], "dids": r.get("dids") or []} for r in home.get("roomlist") or []]}
            self.rooms = [{"id": str(r["id"]), "name": r["name"]} for r in self.home["roomlist"]]
            self.scenes, self.homes = scenes, homes

    def refresh(self):
        """从小米云重新拉设备列表。成功返回 True；失败记下原因，按 30 秒～10 分钟退避重试。"""
        with self.refresh_lock:
            try:
                homes = self.cloud.homes()
                want = self.settings["home"] or self.cfg.get("home", "")
                home = next((h for h in homes if h["name"] == want), homes[0] if homes else None)
                if not home:
                    raise CloudError("api", "这个米家账号下没有家庭")
                raws = self.cloud.devices(home["id"])
                try:
                    scenes = [{"id": str(s["scene_id"]), "name": s["name"]} for s in self.cloud.scenes(home["id"])]
                except CloudError as e:  # 场景取不到不影响设备
                    log("场景列表失败", e)
                    scenes = self.scenes if self.home and self.home["id"] == home["id"] else []
                before = self._shape()
                self._apply(home, raws, scenes, [h["name"] for h in homes])
                self.loaded_at, self.retry_gap = time.time(), 0
                self._cloud_ok()
                self._save_home_cache()
                for d in list(self.devices.values()):  # 在线状态可能变了
                    self._push_dev(d)
                if self._shape() != before:
                    log(f"设备 {len(self.devices)} 台（有内网地址的 {sum(d.miio is not None for d in self.devices.values())} 台），场景 {len(scenes)} 个")
                    self._push("home", {})
                self.wake.set()
                return True
            except Exception as e:
                self.retry_gap = min(max(self.retry_gap * 2, 30), 600)
                self.retry_at = time.time() + self.retry_gap
                self._cloud_failed(e if isinstance(e, CloudError) else CloudError("api", f"加载设备失败：{e!r}"), sure=True)
                return False

    def _shape(self):
        """设备列表里页面会用到的部分，用来判断要不要让页面重新加载"""
        return json.dumps([self.home, self.homes, self.scenes, [[d.did, d.name, d.room, d.model, bool(d.spec)] for d in self.devices.values()]])

    def _cloud_failed(self, e, sure=False):
        self.net_fails += 1
        if e.kind == "net" and not sure and self.net_fails < 2:
            return log("小米云这次没回应", repr(e.__cause__))  # 单次超时常常是那台设备在睡眠（电池门铃），不代表断网
        st = {"kind": e.kind, "msg": str(e)}
        if st != self.cloud_state:
            log("小米云：", e, f"（{e.__cause__!r}）" if e.__cause__ else "")
            self.cloud_state = st
            self._push("cloud", st)

    def _cloud_ok(self):
        self.net_fails = 0
        if self.cloud_state["kind"] != "ok":
            log("小米云恢复正常")
            self.cloud_state = {"kind": "ok", "msg": ""}
            self._push("cloud", self.cloud_state)

    def public_home(self):
        if self.home is None:
            return {"ready": False, "error": self.cloud_state["msg"] or "正在加载设备…", "cloud": self.cloud_state}
        names, out = self.settings["names"], []
        with self.lock:
            for d in self.devices.values():
                svcs = (d.spec or {"services": []})["services"]
                usable = any(p["w"] and not p["raw"] for s in svcs for p in s["props"]) or any(not a["in"] for s in svcs for a in s["actions"])
                out.append({"did": d.did, "model": d.model, "room": d.room, "card": d.card,
                            "name": names.get(d.did) or d.name, "cloud_name": d.name, "has_spec": bool(d.spec),
                            "camera": any(s["key"] == "camera-control" for s in svcs),
                            "useless": not (usable or d.card["readings"])})
        return {"ready": True, "home": self.home["name"], "rooms": self.rooms, "scenes": self.scenes, "devices": out, "cloud": self.cloud_state}

    # ---------- 推送 ----------
    def subscribe(self, dids):
        q = queue.Queue(200)
        with self.lock:
            want = set(dids) if dids is not None else None
            # 全量要赶在登记之前放进去，不然可能盖掉刚推过来的新状态
            q.put(("state", {d.did: d.public() for d in self.devices.values() if want is None or d.did in want}))
            q.put(("cloud", self.cloud_state))
            self.clients[q] = want
            self.want_refresh = True
        self.wake.set()
        return q

    def unsubscribe(self, q):
        with self.lock:
            self.clients.pop(q, None)

    def _push(self, event, data, did=None):
        with self.lock:
            for q, dids in list(self.clients.items()):
                if did is None or dids is None or did in dids:
                    try:
                        q.put_nowait((event, data))
                    except queue.Full:  # 对方早就不收了
                        self.clients.pop(q, None)

    def _push_dev(self, d):
        with self.lock:
            pub = d.public()
            key = json.dumps(pub)
            if key != d.sent:
                d.sent = key
                self._push("state", {d.did: pub}, d.did)

    # ---------- 状态 ----------
    def _store(self, d, got, now, ts=None):
        """got: {(siid, piid): 值}。刚设过的属性，在保护时间内忽略读回来的旧值。"""
        with self.lock:
            for sp, v in got.items():
                if sp not in d.tracked:
                    continue
                if now < d.hold.get(sp, 0) and d.vals.get(sp, [None])[0] != v:
                    continue
                old = d.vals.get(sp)
                t = (ts or {}).get(sp) or (old[1] if old and old[0] == v else int(now))
                d.vals[sp] = [v, t]

    def _read_local(self, d, items):
        """→ (读到的, 要交给云的)。一台设备连不上时抛 MiioError。"""
        if d.proto == "legacy":
            keys = {sp: d.legacy_key(*sp) for sp in items}
            mine = [sp for sp in items if keys[sp]]
            res = d.miio.send("get_prop", [LEGACY[keys[sp]][0] for sp in mine]) if mine else []
            got = {}
            for sp, v in zip(mine, res):
                if v not in ("", None):
                    got[sp] = LEGACY[keys[sp]][1](v)
            return got, [sp for sp in items if not keys[sp]]
        ask = [sp for sp in items if sp not in d.bad]
        got, bad = d.miio.get_properties(ask) if ask else ({}, set())
        if bad:
            d.bad |= bad
            log("这些属性本地读会出错，以后走云", d.name, sorted(bad))
        if got:
            self._set_proto(d, "miot")
        return got, [sp for sp in items if sp not in got]

    def _set_proto(self, d, proto):
        if d.proto != proto:
            log({"miot": "支持本地直连", "legacy": "老协议设备，灯的开关、亮度、色温走本地旧指令",
                 "none": "在局域网里但不支持本地读写，改走云"}[proto], d.name)
            d.proto, d.proto_at = proto, time.time()
            self._save_home_cache()

    def _learn_proto(self, d):
        """MIoT 没回应：弄清楚是连不上，还是不认这套指令。认定过 miot 的设备只是这会儿连不上。"""
        if d.proto in ("miot", "legacy") or not d.miio.alive():
            return False
        if d.model.startswith("yeelink."):
            try:
                if d.miio.send("get_prop", ["power"])[0] in ("on", "off"):
                    self._set_proto(d, "legacy")
                    return True
            except (miio.MiioError, IndexError, TypeError):
                pass
        d.none_votes += 1
        if d.none_votes >= 2:  # 一次可能是碰巧丢包
            self._set_proto(d, "none")
        return False

    def read_local(self, d, items):
        """带协议识别和退避的本地读。→ (读到的, 剩下要走云的)"""
        try:
            try:
                got, rest = self._read_local(d, items)
            except miio.MiioTimeout:
                if not self._learn_proto(d):
                    raise
                got, rest = self._read_local(d, items)
            if got:
                d.local_ok_at = time.time()
            elif items:  # 要的属性本地一个都读不了，别在本地空转
                d.local_bad_at = time.time()
            return got, rest
        except (miio.MiioError, ValueError, TypeError) as e:
            if d.local_ok_at >= d.local_bad_at and d.local_ok_at:
                log("本地没回应，先走云", d.name, e)
                self.want_refresh = True  # 可能是断电了：早点去云上确认在不在线
            d.local_bad_at = time.time()
            return {}, list(items)

    def read_cloud(self, pairs):
        """pairs: [(Dev, (siid, piid))]。读到的直接存进状态，返回 {(did, siid, piid): 值}"""
        if not pairs:
            return {}
        try:
            res = self.cloud.get([(d.did, *sp) for d, sp in pairs])
        except CloudError as e:
            self._cloud_failed(e)
            return {}
        self._cloud_ok()
        now, out, hist = time.time(), {}, []
        for d, sp in pairs:
            code, v, ts = res.get((d.did, *sp), (-1, None, 0))
            if code == 0 and v is not None:
                out[(d.did, *sp)] = v
                self._store(d, {sp: v}, now, {sp: ts})
                kind = self._climate_kind(d, sp)
                if kind:
                    hist.append((d.did, kind, ts, v))
        if self.history and hist:
            self.history.add(hist)
        return out

    @staticmethod
    def _climate_kind(d, sp):
        if d.card["occupancy"] or list(sp) not in d.card["readings"]:
            return None
        return {"temperature": "t", "relative-humidity": "h"}.get((d.prop(*sp) or {}).get("key"))

    # ---------- 后台轮询 ----------
    def _loop(self):
        while True:
            try:
                self._tick()
            except Exception as e:
                log("轮询出错", repr(e))
                time.sleep(1)
            self.wake.wait(0.5 if self.clients else 20)
            self.wake.clear()

    def _tick(self):
        now, watching = time.time(), bool(self.clients)
        max_age = self.cfg.get("refresh_min", 30) * 60 if watching else 6 * 3600
        if self.want_refresh and watching:
            max_age = min(max_age, 300)
        if now - self.loaded_at > max_age and now > self.retry_at and self.cloud.has_login and not self.refresh_lock.locked():
            self.want_refresh = False
            self.retry_at = now + 30  # 占住，免得下一圈又提交一次
            self.cloud_pool.submit(self.refresh)
        if self.home is None:
            return
        cloud_ready = self.cloud.has_login and not self.cloud_busy
        if watching:
            with self.lock:
                sets = list(self.clients.values())
                devs = [d for d in self.devices.values() if d.watch and any(s is None or d.did in s for s in sets)]
            via_cloud = []
            for d in devs:
                if d.busy or now < d.due:
                    continue
                if d.local_ready:
                    d.busy = True
                    self.local_pool.submit(self._poll_local, d)
                elif d.cloud_online and cloud_ready:
                    d.due = now + CLOUD_SEC
                    via_cloud.append(d)
            if via_cloud:
                self.cloud_busy = True
                self.cloud_pool.submit(self._poll_cloud, via_cloud)
                return
        if cloud_ready and now - self.sample_at > SAMPLE_SEC:
            self.sample_at = now
            battery = now - self.battery_at > BATTERY_SEC
            if battery:
                self.battery_at = now
            self.cloud_busy = True
            self.cloud_pool.submit(self._sample, battery)

    def _poll_local(self, d):
        try:
            got, rest = self.read_local(d, d.watch)
            now = time.time()
            self._store(d, got, now)
            d.due = now + self.settings["refresh_sec"] if got else 0  # 没读到：下一圈就改走云
            if got and rest and d.cloud_online and now > d.rest_at:  # 本地读不了的那几个属性捎带走云，按云端的节奏
                d.rest_at = now + CLOUD_SEC
                self.cloud_pool.submit(lambda: (self.read_cloud([(d, sp) for sp in rest]), self._push_dev(d)))
            self._push_dev(d)
        finally:
            d.busy = False

    def _poll_cloud(self, devs):
        try:
            self.read_cloud([(d, sp) for d in devs for sp in d.watch])
            for d in devs:
                self._push_dev(d)
        finally:
            self.cloud_busy = False

    def _sample(self, battery):
        """温湿度定时记一笔；电量每小时看一次。"""
        try:
            with self.lock:
                devs = list(self.devices.values())
            pairs = [(d, tuple(sp)) for d in devs for sp in d.card["readings"] if self._climate_kind(d, tuple(sp))]
            if battery:
                pairs += [(d, tuple(d.card["battery"])) for d in devs if d.card["battery"]]
            self.read_cloud(pairs)
            for d, _ in pairs:
                self._push_dev(d)
        finally:
            self.cloud_busy = False

    # ---------- 读写（页面操作） ----------
    def dev(self, did):
        d = self.devices.get(str(did))
        if not d:
            raise BadRequest("没有这台设备")
        return d

    def read_all(self, did):
        """详情页：这台设备所有能读的属性 → {"siid/piid": 值}"""
        d = self.dev(did)
        items = [(s["siid"], p["piid"]) for s in (d.spec or {"services": []})["services"] for p in s["props"] if p["r"]]
        got, rest = self.read_local(d, items) if d.local_ready else ({}, items)
        self._store(d, got, time.time())
        if rest and d.cloud_online and self.cloud.has_login:
            got |= {k[1:]: v for k, v in self.read_cloud([(d, sp) for sp in rest]).items()}
        self._push_dev(d)
        return {f"{s}/{p}": v for (s, p), v in got.items()}

    @staticmethod
    def _check(p, value):
        """按规格核对要写的值，返回转换好的值。"""
        if not p or not p["w"]:
            raise BadRequest("这个属性不能设置")
        if p["format"] == "bool":
            if not isinstance(value, bool):
                raise BadRequest("要 true 或 false")
            return value
        if p["format"] == "string":
            return str(value)[:2000]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise BadRequest("要一个数字")
        if p["format"] != "float":
            value = int(value)
        if p["values"] and value not in [v["value"] for v in p["values"]]:
            raise BadRequest("没有这个选项")
        if p["range"]:
            lo, hi = p["range"][:2]
            if not lo <= value <= hi:
                raise BadRequest(f"要在 {lo}～{hi} 之间")
        return value

    def set_prop(self, did, siid, piid, value):
        d, sp, t = self.dev(did), (siid, piid), time.time()
        value = self._check(d.prop(siid, piid), value)
        via, why = "云端", None
        if d.local_ready:
            try:
                key = d.legacy_key(siid, piid) if d.proto == "legacy" else None
                if key:
                    _, _, cmd, conv = LEGACY[key]
                    if d.miio.send(cmd, [conv(value), "smooth", 300]) != ["ok"]:
                        raise miio.MiioError(f"{cmd} 没回 ok")
                    via = "本地"
                elif d.proto != "legacy":
                    d.miio.set_property(siid, piid, value)
                    self._set_proto(d, "miot")
                    via = "本地"
                if via == "本地":
                    d.local_ok_at = time.time()
            except miio.MiioTimeout as e:
                d.local_bad_at, why = time.time(), e
            except miio.MiioError as e:  # 设备回了错误：不是连不上，换云端试试，但不影响之后走本地
                why = e
            if why:
                log("本地写失败，改走云", d.name, why)
        if via == "云端":
            self.cloud.set(did, siid, piid, value)
        now = time.time()
        with self.lock:
            if sp in d.tracked:
                d.vals[sp] = [value, int(now)]
            d.hold[sp] = now + (HOLD_LOCAL if via == "本地" else HOLD_CLOUD)
            d.due = d.hold[sp]  # 保护时间一过就读一次，确认真的变了
        self._push_dev(d)
        self.wake.set()
        return {"ok": True, "via": via, "ms": round((now - t) * 1000)}

    def action(self, did, siid, aiid, ins):
        d, t, via = self.dev(did), time.time(), "云端"
        a = next((a for s in (d.spec or {"services": []})["services"] if s["siid"] == siid for a in s["actions"] if a["aiid"] == aiid), None)
        if not a or len(a["in"]) != len(ins):
            raise BadRequest("没有这个动作，或者参数个数不对")
        if d.local_ready and d.proto == "miot":
            try:
                d.miio.action(siid, aiid, ins)
                via = "本地"
            except miio.MiioTimeout as e:
                d.local_bad_at = time.time()
                log("本地动作没回应", d.name, a["name"], e)
                if a["key"] not in REPEATABLE:  # 可能已经执行了、只是回包丢了：再走一遍云就成了执行两次
                    raise CloudError("api", "设备没有回应，不确定有没有执行，看一眼再点") from e
            except miio.MiioError as e:
                log("本地动作失败，改走云", d.name, a["name"], e)
        if via == "云端":
            self.cloud.act(did, siid, aiid, ins)
        d.due = time.time() + 1.5
        return {"ok": True, "via": via, "ms": round((time.time() - t) * 1000)}

    def run_scene(self, scene_id):
        t = time.time()
        if self.home is None or not any(s["id"] == str(scene_id) for s in self.scenes):
            raise BadRequest("没有这个场景")
        self.cloud.scene(str(scene_id), self.home["id"])
        for d in self.devices.values():  # 场景会动到谁不知道，过一会儿全部重读
            d.due = min(d.due, time.time() + 2)
        return {"ok": True, "via": "云端", "ms": round((time.time() - t) * 1000)}

    # ---------- 登录 ----------
    def start_login(self):
        """网页扫码登录：返回二维码 SVG，后台线程等待扫码完成。"""
        import qrcode
        import qrcode.image.svg
        with self.login_lock:
            if self.login["state"] == "waiting":
                return self.login
            data = self.cloud.login_begin()
            if data.get("refreshed"):
                self._login_done("登录仍然有效，已刷新")
                return self.login
            svg = qrcode.make(data["loginUrl"], image_factory=qrcode.image.svg.SvgPathImage).to_string(encoding="unicode")
            self.login = {"state": "waiting", "msg": "请用米家 App 扫码，2 分钟内有效", "svg": svg}
            threading.Thread(target=self._finish_login, args=(data,), daemon=True).start()
            return self.login

    def _login_done(self, msg):
        self.retry_at = self.retry_gap = 0
        ok = self.refresh()
        self.login = {"state": "ok", "msg": msg} if ok else {"state": "error", "msg": self.cloud_state["msg"]}
        log(msg)

    def _finish_login(self, data):
        try:
            self.cloud.login_wait(data)
            self._login_done("登录成功")
        except Exception as e:
            self.login = {"state": "error", "msg": f"登录失败：{e}"}
            log(self.login["msg"])

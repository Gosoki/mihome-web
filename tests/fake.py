"""一个假的家：假小米云 + 在 127.0.0.x 上应答 miio 的假设备。测试和演示都用它，不碰真设备、不用登录。

假设备照着真设备的毛病来：回包超过 1024 字节截断、某个属性一读就回坏 JSON、老款灯只认旧指令、
音箱能握手但不支持 MIoT、插座断电不应答。
"""
import hashlib
import json
import math
import random
import socket
import struct
import sys
import threading
import time
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

sys.path.insert(0, str(Path(__file__).parent.parent))
from cloud import CloudError  # noqa: E402

PORT = 54391
PCT, CEL = "percentage", "celsius"


def P(piid, key, fmt="bool", acc="rw", unit="", rng=None, values=None, name=""):
    return {"piid": piid, "key": key, "name": name, "format": fmt, "r": "r" in acc, "w": "w" in acc, "unit": unit, "range": rng,
            "values": [{"value": v, "name": n} for v, n in (values or {}).items()]}


def A(aiid, key, name="", ins=()):
    return {"aiid": aiid, "key": key, "name": name, "in": list(ins)}


def S(siid, key, props=(), actions=(), name=""):
    return {"siid": siid, "key": key, "name": name, "props": list(props), "actions": list(actions)}


def light(ct=(2700, 6500), color=False, extra=()):
    props = [P(1, "on"), P(2, "brightness", "uint8", unit=PCT, rng=[1, 100, 1]), P(3, "color-temperature", "uint32", unit="kelvin", rng=[*ct, 1])]
    if color:
        props.append(P(4, "color", "uint32", unit="rgb", rng=[1, 16777215, 1]))
    props.append(P(5, "mode", "uint8", values={1: "日光", 2: "月光", 3: "彩光"}))
    return [S(2, "light", props, [A(1, "toggle")]), *extra]


ALL_VALUES = {i: f"选项 {i}" for i in range(4)}
SPECS = {
    "bulb": light((1700, 6500), True, [S(3, "yeelight", [P(1, "flow-param", "string")])]),
    "desk-lamp": light(extra=[S(4, "custom-function", [P(1, "auto-fill-light", name="自动补光")]),
                              *[S(10 + i, "extra", [P(j, f"opt-{i}-{j}", "uint8", values=ALL_VALUES, name=f"附加设置 {i}-{j}") for j in range(1, 8)], name=f"附加 {i}") for i in range(4)]]),
    "old-strip": light(color=True),
    "plug": [S(2, "switch", [P(1, "on"), P(2, "default-power-on-state", "uint8", values={0: "断开", 1: "接通", 2: "记住上次"})], [A(1, "toggle")]),
             S(11, "power-consumption", [P(1, "power-consumption", "float", "r", "kWh"), P(2, "electric-power", "uint16", "r", "watt")]),
             S(13, "indicator-light", [P(1, "on")]),
             S(8, "quick-countdown", [P(1, "on", name="倒计时关闭"), P(2, "duration", "uint16", unit="minutes", rng=[0, 1440, 1], name="时长"),
                                      P(3, "start-time", "uint16", unit="minutes", rng=[0, 1439, 1], name="开始时间")], name="倒计时"),
             S(5, "set", [P(1, "rec-one", "uint32", name="循环定时参数1")], [A(3, "restore-factory", "重置所有参数")], name="设置")],
    "fan-plug": [S(2, "switch", [P(1, "on"), P(2, "temperature", "float", "r", CEL, [0, 100, 1])]), S(3, "indicator-light", [P(1, "on")])],
    "th": [S(3, "temperature-humidity-sensor", [P(1001, "temperature", "float", "r", CEL, [-30, 100, .1]), P(1002, "relative-humidity", "uint8", "r", PCT, [0, 100, 1])], name="温湿度传感器"),
           S(2, "battery", [P(1003, "battery-level", "uint8", "r", PCT, [0, 100, 1])])],
    "occupancy": [S(2, "occupancy-sensor", [P(1, "occupancy-status", "uint8", "r", values={0: "无人", 1: "有人"}, name="有人状态"),
                                            P(5, "illumination", "float", "r", "lux", name="光照度")], name="人体传感器")],
    "speaker": [S(2, "speaker", [P(1, "volume", "uint8", unit=PCT, rng=[0, 100, 1]), P(2, "mute")], name="扬声器"),
                S(3, "play-control", [], [A(2, "play", "播放"), A(3, "pause", "暂停"), A(6, "next", "下一首")], name="播放控制")],
    "camera": [S(2, "camera-control", [P(1, "on"), P(3, "night-shot", "uint8", values={0: "自动", 1: "开", 2: "关"}, name="夜视"),
                                       P(11, "recording-mode", "uint8", values={0: "移动时", 1: "一直录", 2: "不录"}, name="录像模式")], [A(2, "restart-device", "重启设备")], name="摄像机控制"),
               S(4, "memory-card-management", [P(1, "status", "uint8", "r", values={0: "正常", 1: "没有卡"}, name="存储卡状态")], [A(1, "format", "格式化存储卡")], name="存储卡")],
    "ir-light": [S(2, "ir-light-control", [], [A(1, "turn-on"), A(2, "turn-off"), A(3, "brightness-up"), A(4, "brightness-down")])],
    "ir-tv": [S(2, "ir-tv-control", [], [A(5, "turn-on"), A(6, "turn-off"), A(4, "volume-up"), A(3, "volume-down"), A(2, "channel-up"), A(1, "channel-down"), A(7, "mute-on")])],
    "ac": [S(2, "air-conditioner", [P(1, "on"), P(2, "mode", "uint8", values={1: "制冷", 2: "除湿", 3: "送风", 5: "制热"}),
                                    P(4, "target-temperature", "float", unit=CEL, rng=[16, 31, .5])]),
           S(3, "fan-control", [P(2, "fan-level", "uint8", values={0: "自动", 1: "1 档", 2: "2 档", 3: "3 档"}), P(4, "vertical-swing")])],
    "remote": [S(3, "battery", [P(1, "ble-battery-level", "uint8", "r", PCT)])],
}

ROOMS = [("r1", "客厅"), ("r2", "卧室"), ("r3", "厨房"), ("r4", "浴室"), ("r5", "玄关")]
V = {(2, 1): True, (2, 2): 80, (2, 3): 4000, (2, 4): 16742912, (2, 5): 2}
# did, 名字, 型号, 规格, 房间, 初始值, 本地行为（None = 只走云）
DEVICES = [
    ("101", "客厅主灯", "yeelink.light.demo1", "bulb", "r1", V, "bad:3.1"),
    ("102", "落地灯", "yeelink.light.demo1", "bulb", "r1", V | {(2, 3): 2200, (2, 2): 35}, "ok"),
    ("103", "电视灯带", "yeelink.light.demo2", "old-strip", "r1", V | {(2, 4): 5929215}, "legacy"),
    ("104", "书桌台灯", "yeelink.light.demo3", "desk-lamp", "r2", V | {(2, 3): 5600}, "ok"),
    ("105", "床头灯", "yeelink.light.demo1", "bulb", "r2", V | {(2, 1): False}, "ok"),
    ("106", "厨房灯", "yeelink.light.demo1", "bulb", "r3", V | {(2, 2): 100}, "ok"),
    ("107", "玄关灯", "yeelink.light.demo1", "bulb", "r5", V | {(2, 1): False}, "ok"),
    ("108", "浴室灯", "yeelink.light.demo1", "bulb", "r4", V | {(2, 1): False}, "slow"),
    ("201", "台式电脑", "demo.plug.v4", "plug", "r2", {(2, 1): True, (2, 2): 2, (11, 1): 12.4, (11, 2): 141, (13, 1): True, (8, 1): False, (8, 2): 60, (8, 3): 1350, (5, 1): 0}, "ok"),
    ("202", "显示器插座", "demo.plug.v4", "plug", "r2", {(2, 1): True, (2, 2): 2, (11, 1): 7, (11, 2): 45, (13, 1): False, (8, 1): False, (8, 2): 0, (8, 3): 0, (5, 1): 0}, None),
    ("203", "天线放大器", "demo.plug.v4", "plug", "r1", {}, "dead"),
    ("204", "换气扇", "demo.plug.m3", "fan-plug", "r4", {(2, 1): True, (2, 2): 31, (3, 1): True}, "bad:2.2"),
    ("205", "空调", "demo.aircon.a1", "ac", "r1", {(2, 1): True, (2, 2): 5, (2, 4): 22.5, (3, 2): 0, (3, 4): True}, None),
    ("ir.1", "吸顶灯", "miir.light.ir01", "ir-light", "r1", {}, None),
    ("ir.2", "电视机", "miir.tv.ir01", "ir-tv", "r1", {}, None),
    ("blt.1", "客厅温湿度", "demo.sensor_ht.t9", "th", "r1", {(3, 1001): 21.6, (3, 1002): 44, (2, 1003): 100}, None),
    ("blt.2", "卧室温湿度", "demo.sensor_ht.t9", "th", "r2", {(3, 1001): 17.2, (3, 1002): 51, (2, 1003): 12}, None),
    ("blt.3", "浴室温湿度", "demo.sensor_ht.t9", "th", "r4", {(3, 1001): 10.4, (3, 1002): 86, (2, 1003): 80}, None),
    ("blt.4", "室外", "demo.sensor_ht.t2", "th", "r5", {(3, 1001): 3.7, (3, 1002): 79, (2, 1003): 60}, None),
    ("301", "客厅传感器", "demo.sensor_occupy.h1", "occupancy", "r1", {(2, 1): 1, (2, 5): 160.0}, None),
    ("302", "浴室传感器", "demo.sensor_occupy.h1", "occupancy", "r4", {(2, 1): 0, (2, 5): 0.0}, None),
    ("303", "玄关传感器", "demo.sensor_occupy.h1", "occupancy", "r5", {(2, 1): 0, (2, 5): 3.0}, None),
    ("401", "智能音箱", "demo.wifispeaker.x1", "speaker", "r1", {(2, 1): 35, (2, 2): False}, "none"),
    ("402", "玄关摄像机", "demo.camera.c1", "camera", "r5", {(2, 1): True, (2, 3): 0, (2, 11): 1, (4, 1): 0}, "ok"),
    ("blt.5", "无线开关", "demo.remote.k9", "remote", "r2", {(3, 1): 8}, None),
    ("501", "手环", "demo.watch.w1", None, "", {}, None),
]


class FakeDevice:
    """在 127.0.0.<n> 上应答 miio。mode：ok / slow / legacy / none / dead / bad:<siid>.<piid>（读这个属性就回坏 JSON）"""

    def __init__(self, ip, vals, mode, port=PORT):
        self.ip, self.vals, self.mode = ip, vals, mode
        self.token = hashlib.md5(ip.encode()).digest()
        self.key = hashlib.md5(self.token).digest()
        self.iv = hashlib.md5(self.key + self.token).digest()
        self.drop = 0            # 接下来丢掉几个指令包
        self.log = []            # 收到过的 (method, params)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind((ip, port))
        threading.Thread(target=self._run, daemon=True).start()

    def close(self):
        self.sock.close()

    def _run(self):
        while True:
            try:
                data, peer = self.sock.recvfrom(4096)
            except ConnectionResetError:
                continue
            except OSError:
                return
            if self.mode == "dead":
                continue
            if len(data) == 32:
                self.sock.sendto(struct.pack(">HHIII", 0x2131, 32, 0, 77, int(time.time()) % 10 ** 6) + bytes(16), peer)
                continue
            if self.drop:
                self.drop -= 1
                continue
            req = json.loads(unpad(AES.new(self.key, AES.MODE_CBC, self.iv).decrypt(data[32:]), 16).rstrip(b"\0"))
            self.log.append((req["method"], req["params"]))
            if self.mode == "slow":
                time.sleep(.25)
            body = self._answer(req["method"], req["params"])
            if body is None:
                continue
            raw = json.dumps({"id": req["id"]} | body).encode() if isinstance(body, dict) else b'{"id":%d,"result":[%s' % (req["id"], body)
            raw = raw[:1023]  # 真设备的缓冲区就这么大
            enc = AES.new(self.key, AES.MODE_CBC, self.iv).encrypt(pad(raw + b"\0", 16))
            self.sock.sendto(struct.pack(">HHIII", 0x2131, 32 + len(enc), 0, 77, 1) + bytes(16) + enc, peer)

    def _answer(self, m, ps):
        v = self.vals
        if self.mode == "legacy":
            names = {"power": (2, 1), "bright": (2, 2), "ct": (2, 3), "rgb": (2, 4)}
            if m == "get_prop":
                return {"result": [("on" if v[(2, 1)] else "off") if n == "power" else str(v[names[n]]) if n in names else "" for n in ps]}
            sets = {"set_power": ((2, 1), lambda x: x == "on"), "set_bright": ((2, 2), int), "set_ct_abx": ((2, 3), int), "set_rgb": ((2, 4), int)}
            if m in sets:
                k, f = sets[m]
                v[k] = f(ps[0])
                return {"result": ["ok"]}
            return None
        if self.mode == "none":
            return None
        if m == "get_properties":
            if any(self.mode == f"bad:{p['siid']}.{p['piid']}" for p in ps):
                return b'{"did":"x","value":,}]}'
            return {"result": [{"did": p["did"], "siid": p["siid"], "piid": p["piid"], "code": 0, "value": v[(p["siid"], p["piid"])]} if (p["siid"], p["piid"]) in v
                               else {"did": p["did"], "siid": p["siid"], "piid": p["piid"], "code": -4001} for p in ps]}
        if m == "set_properties":
            v[(ps[0]["siid"], ps[0]["piid"])] = ps[0]["value"]
            return {"result": [{"did": "set", "siid": ps[0]["siid"], "piid": ps[0]["piid"], "code": 0}]}
        if m == "action":
            if (ps["siid"], ps["aiid"]) == (2, 1) and (2, 1) in v:
                v[(2, 1)] = not v[(2, 1)]
            return {"result": {"code": 0, "out": []}}
        return {"error": {"code": -9999, "message": "unknown"}}


class FakeCloud:
    """和 cloud.Cloud 同样的接口。down 设成 "net" / "login" 模拟断网、登录失效。"""

    def __init__(self, devices=DEVICES, local=True, latency=0.0, port=PORT):
        self.down, self.latency, self.has_login, self.calls = None, latency, True, []
        self.vals, self.at, self.raws, self.fakes = {}, {}, [], {}
        now = int(time.time())
        self.rooms = {rid: [] for rid, _ in ROOMS}
        for n, (did, name, model, sp, room, vals, mode) in enumerate(devices):
            ip = f"127.0.0.{n + 10}"
            self.vals[did] = dict(vals)
            self.at[did] = {k: now - random.Random(did).randrange(60, 9000) for k in vals}
            if room:
                self.rooms[room].append(did)
            token = ""
            if mode and local:
                f = self.fakes[did] = FakeDevice(ip, self.vals[did], mode, port)
                token = f.token.hex()
            self.raws.append({"did": did, "name": name, "model": model, "spec_type": sp and f"demo:{sp}", "token": token, "localip": ip,
                              "pid": 0 if mode else 6, "isOnline": mode != "dead" and did != "501"})

    def close(self):
        for f in self.fakes.values():
            f.close()

    def _call(self, name):
        self.calls.append(name)
        time.sleep(self.latency)
        if self.down:
            raise CloudError(self.down, {"net": "连不上小米云", "login": "米家登录已失效，请重新扫码"}[self.down])

    def homes(self):
        self._call("homes")
        return [{"id": "h1", "uid": 1, "name": "演示的家", "roomlist": [{"id": i, "name": n, "dids": self.rooms[i]} for i, n in ROOMS]},
                {"id": "h2", "uid": 1, "name": "老家", "roomlist": []}]

    def devices(self, home_id):
        self._call("devices")
        return self.raws if home_id == "h1" else []

    def scenes(self, home_id):
        self._call("scenes")
        return [{"scene_id": 1, "name": "晚安"}, {"scene_id": 2, "name": "看电影"}, {"scene_id": 3, "name": "出门"}] if home_id == "h1" else []

    def get(self, items):
        self._call("get")
        return {(d, s, p): (0, self.vals[d][(s, p)], self.at[d][(s, p)]) if (s, p) in self.vals[d] else (-704042011, None, 0) for d, s, p in items}

    def set(self, did, siid, piid, value):
        self._call("set")
        self.vals[did][(siid, piid)] = value
        self.at[did][(siid, piid)] = int(time.time())

    def act(self, did, siid, aiid, ins):
        self._call("act")

    def scene(self, scene_id, home_id):
        self._call("scene")
        if scene_id == "1":
            for did in ("101", "102", "103", "105", "106"):
                self.set(did, 2, 1, False)

    def login_begin(self):
        self._call("login")
        return {"loginUrl": "https://example.com/not-a-real-login"}

    def login_wait(self, data):
        time.sleep(self.latency * 60)
        self.has_login = True


def write_specs(cache_dir):
    cache_dir.mkdir(parents=True, exist_ok=True)
    for k, services in SPECS.items():
        (cache_dir / f"demo_{k}.json").write_text(json.dumps({"services": services}), encoding="utf-8")


def fill_history(history):
    """编几天像样的温湿度曲线，好看图表。"""
    now, rows = int(time.time()), []
    for did, base, swing, hum in (("blt.1", 20.5, 1.8, 45), ("blt.2", 16.5, 2.2, 52), ("blt.3", 10, 3, 80), ("blt.4", 5, 5, 70)):
        for i in range(14 * 144):
            ts = now - i * 600
            day = math.sin((ts % 86400) / 86400 * 2 * math.pi - 2.2)
            wob = math.sin(ts / 5200) * .5 + math.sin(ts / 171000) * 1.1
            rows += [(did, "t", ts, round(base + day * swing + wob, 1)), (did, "h", ts, round(min(hum - day * 6 + wob * 3, 99)))]
    history.db.executemany("INSERT OR IGNORE INTO sample VALUES(?,?,?,?)", rows)
    history.db.commit()

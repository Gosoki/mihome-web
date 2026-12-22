"""从 miot-spec.org 取设备规格和中文名，整理成中控台要用的结构，缓存到 spec-cache/。"""
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://miot-spec.org"
SKIP_SERVICES = {"device-information"}
MISSING_TTL = 7 * 86400  # 规格库里没有的型号，多久再问一次
NO_ZH_TTL = 86400        # 当时没取到中文名的，多久再试一次

# 规格库里没有中文名时，常见的服务 / 属性 / 动作 / 取值自己译
ZH = {
    "light": "灯", "switch": "开关", "outlet": "插座", "fan": "风扇", "air-conditioner": "空调", "heater": "取暖器",
    "fan-control": "风速", "environment": "环境", "alarm": "提示音", "indicator-light": "指示灯", "battery": "电池",
    "on": "开关", "brightness": "亮度", "color-temperature": "色温", "color": "颜色", "mode": "模式", "temperature": "温度",
    "relative-humidity": "湿度", "target-temperature": "目标温度", "target-humidity": "目标湿度", "fan-level": "风速档位",
    "horizontal-swing": "左右摆风", "vertical-swing": "上下摆风", "battery-level": "电量", "ble-battery-level": "电量",
    "electric-power": "功率", "power-consumption": "用电量", "voltage": "电压", "electric-current": "电流", "status": "状态",
    "fault": "故障", "volume": "音量", "mute": "静音", "flow-param": "流光参数", "save-state": "记住状态",
    "default-power-on-state": "通电后状态", "physical-controls-locked": "童锁", "eco": "节能", "dryer": "干燥", "sleep-mode": "睡眠",
    "light-extension": "灯光微调", "brightness-delta": "亮度步进", "ct-delta": "色温步进", "delay-time": "延时关灯",
    "delay-off-enable": "延时关灯开关", "ir-light-control": "红外灯", "ir-tv-control": "红外电视",
    "volume-increase": "音量加", "volume-decrease": "音量减",
    "turn-on": "开", "turn-off": "关", "toggle": "切换开关", "brightness-up": "亮一点", "brightness-down": "暗一点",
    "volume-up": "音量 +", "volume-down": "音量 −", "channel-up": "频道 +", "channel-down": "频道 −",
    "input-source-switch": "切换信号源", "mute-on": "静音", "mute-off": "取消静音",
}
ZH_VALUES = {"auto": "自动", "cool": "制冷", "dry": "除湿", "heat": "制热", "fan": "送风", "low": "低", "medium": "中", "middle": "中",
             "high": "高", "none": "无", "on": "开", "off": "关", "normal": "正常", "no faults": "正常", "color": "彩光", "day": "日光",
             "night": "夜灯", "sunny": "日光", "moonlight": "月光", "reading": "阅读", "office": "办公", "computer": "电脑"}
# 点错了收不回来的动作：执行前要确认
DANGER = re.compile(r"format|restore|factory|clear|reset|restart|reboot|remove|delete|pop-up|match-code|unbind")
# 厂家内部参数，普通人看不懂也不该动：收进「高级」
RAW = re.compile(r"^(rec-|set-parameter|shielding|move-threshold|miro-move|radar|distortion|flow-param|test-|longitude)|-param$|-delta$|-area$|threshold|osd[xy]$")


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.load(r)


def _key(urn):
    return urn.split(":")[3] if urn and urn.count(":") >= 3 else ""


def _normalize(inst, zh):
    services = []
    for s in inst.get("services", []):
        skey = _key(s.get("type"))
        if skey in SKIP_SERVICES:
            continue
        sid = s["iid"]
        props, actions = [], []
        for p in s.get("properties", []):
            acc = p.get("access", [])
            if "read" not in acc and "write" not in acc:
                continue
            props.append({
                "piid": p["iid"],
                "key": _key(p.get("type")),
                "name": zh.get(f"service:{sid:03d}:property:{p['iid']:03d}") or p.get("description", ""),
                "format": p.get("format", ""),
                "r": "read" in acc,
                "w": "write" in acc,
                "unit": p.get("unit") if p.get("unit") not in (None, "none") else "",
                "range": p.get("value-range"),
                "values": [{"value": v["value"],
                            "name": zh.get(f"service:{sid:03d}:property:{p['iid']:03d}:valuelist:{i:03d}") or v.get("description", "")}
                           for i, v in enumerate(p.get("value-list") or [])],
            })
        for a in s.get("actions", []):
            actions.append({
                "aiid": a["iid"],
                "key": _key(a.get("type")),
                "name": zh.get(f"service:{sid:03d}:action:{a['iid']:03d}") or a.get("description", ""),
                "in": a.get("in", []),
            })
        if props or actions:
            services.append({"siid": sid, "key": skey,
                             "name": zh.get(f"service:{sid:03d}") or s.get("description", ""),
                             "props": props, "actions": actions})
    return {"services": services}


def _has_zh(t):
    return bool(re.search(r"[\u4e00-\u9fff]", t or ""))


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 没有、或者写到一半断电坏了：当没有，重新取
        return None


def _write(path, data):
    path.parent.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def fetch(spec_type, cache_dir):
    """规格原始结构（带缓存）；规格库没有、或者这会儿取不到都返回 None。"""
    path = Path(cache_dir) / (re.sub(r"[^\w.-]", "_", spec_type) + ".json")
    old = _read(path)
    if old:
        if "missing" in old:
            if time.time() - old["missing"] < MISSING_TTL:
                return None
        elif time.time() - old.get("no_zh", time.time()) < NO_ZH_TTL:
            return old
    q = urllib.parse.quote(spec_type, safe="")
    try:
        inst = _get(f"{BASE}/miot-spec-v2/instance?type={q}")
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):
            _write(path, {"missing": int(time.time())})
        return None
    except (OSError, ValueError):
        return old if old and "missing" not in old else None
    no_zh = {}
    try:
        zh = _get(f"{BASE}/instance/v2/multiLanguage?urn={q}").get("data", {}).get("zh_cn", {})
    except (OSError, ValueError):
        zh, no_zh = {}, {"no_zh": int(time.time())}
    spec = _normalize(inst, zh) | no_zh
    _write(path, spec)
    return spec


def decorate(spec):
    """补中文名，标出危险动作和厂家内部参数。每次读出来再做，改了规则不用清缓存。"""
    for s in spec["services"]:
        if not _has_zh(s["name"]):
            s["name"] = ZH.get(s["key"]) or s["name"].strip() or s["key"]
        for p in s["props"]:
            if not _has_zh(p["name"]):
                p["name"] = ZH.get(p["key"]) or p["name"].strip() or p["key"]
            for v in p["values"]:
                if not _has_zh(v["name"]):
                    v["name"] = ZH_VALUES.get(v["name"].strip().lower(), v["name"])
            p["raw"] = bool(RAW.search(p["key"])) or (p["format"] == "string") or not p["r"]
        for a in s["actions"]:
            a["danger"] = bool(DANGER.search(a["key"]))
            if not _has_zh(a["name"]):
                a["name"] = ZH.get(a["key"]) or a["name"].strip() or a["key"]
    return spec


def load(spec_type, cache_dir):
    """返回整理后的规格；取不到返回 None。"""
    spec = fetch(spec_type, cache_dir) if spec_type else None
    return decorate(spec) if spec else None

"""从 miot-spec.org 取设备规格和中文名，整理成中控台要用的结构，缓存到 spec-cache/。"""
import json
import re
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "https://miot-spec.org"
SKIP_SERVICES = {"device-information"}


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


def load(spec_type, cache_dir):
    """返回整理后的规格；取不到返回 None。"""
    if not spec_type:
        return None
    path = Path(cache_dir) / (re.sub(r"[^\w.-]", "_", spec_type) + ".json")
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    q = urllib.parse.quote(spec_type, safe="")
    try:
        inst = _get(f"{BASE}/miot-spec-v2/instance?type={q}")
    except OSError:
        return None
    try:
        zh = _get(f"{BASE}/instance/v2/multiLanguage?urn={q}").get("data", {}).get("zh_cn", {})
    except OSError:
        zh = {}
    spec = _normalize(inst, zh)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(spec, ensure_ascii=False, indent=1), encoding="utf-8")
    return spec

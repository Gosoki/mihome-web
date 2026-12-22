"""小米云：在 mijiaAPI 上补几样长时间运行需要的东西。

多线程共用一个登录会话、把「断网」和「登录失效」分开报、少打几次多余的请求、登录凭据原子写入。
"""
import json
import os
import threading
import time

import requests
from mijiaAPI import mijiaAPI
from mijiaAPI.errors import ERROR_CODE, APIError, LoginError

AUTH_KEYS = ("ua", "ssecurity", "userId", "cUserId", "serviceToken")
AUTH_OK_SEC = 600  # 登录确认有效后多久内不再问；期间请求出错会立刻重新确认


class CloudError(Exception):
    """kind：net 连不上小米云 / login 要重新扫码 / api 小米云回了错误"""

    def __init__(self, kind, msg):
        super().__init__(msg)
        self.kind = kind


def default_timeouts(seconds):
    """mijiaAPI 有的请求没设超时，碰上小米云不回应会一直卡住。"""
    orig = requests.Session.request

    def request(self, *a, **kw):
        if kw.get("timeout") is None:
            kw["timeout"] = seconds
        return orig(self, *a, **kw)

    requests.Session.request = request


def code_text(code):
    return ERROR_CODE.get(str(code), f"错误码 {code}")


class Cloud(mijiaAPI):
    def __init__(self, auth_path):
        self._auth_lock = threading.RLock()
        self._auth_ok_at = 0
        self._owners = {}  # 家庭 id → 主人 uid。原库每执行一次场景都要先拉一遍家庭列表
        super().__init__(str(auth_path))

    # ---------- 覆盖 mijiaAPI ----------
    @property
    def available(self):
        if any(k not in self.auth_data for k in AUTH_KEYS):
            return False
        if time.time() - self._auth_ok_at < AUTH_OK_SEC:
            return True
        try:
            self.check_new_msg(begin_at=int(time.time()) - 3600, refresh_token=False)
        except requests.RequestException:
            raise  # 断网不等于登录失效，别去刷新 token
        except Exception:
            return False
        self._auth_ok_at = time.time()
        return True

    def _refresh_token(self):
        with self._auth_lock:  # 几个线程同时发现要刷新时，只刷一次
            if not self.auth_data.get("passToken") and not self.has_login:
                raise LoginError(-1, "还没有登录")
            return super()._refresh_token()

    def _request(self, uri, data, refresh_token=True):
        try:
            return super()._request(uri, data, refresh_token)
        except (APIError, ValueError, KeyError):
            self._auth_ok_at = 0  # 可能是登录刚失效：下一次请求先确认
            raise

    def _save_auth_data(self):
        self.auth_data["saveTime"] = int(time.time() * 1000)
        write_private(self.auth_data_path, self.auth_data)

    def _get_home_owner(self, home_id):
        if home_id not in self._owners:
            self.homes()
        return self._owners[home_id]

    # ---------- 给 Hub 用的 ----------
    @property
    def has_login(self):
        return all(k in self.auth_data for k in AUTH_KEYS)

    def call(self, fn, *a):
        try:
            return fn(*a)
        except requests.RequestException as e:
            raise CloudError("net", "连不上小米云") from e
        except LoginError as e:
            if "code: -1" in str(e):
                raise CloudError("login", "米家登录已失效，请重新扫码" if self.auth_data.get("userId") else "还没有登录米家账号") from e
            raise CloudError("net", f"小米账号服务异常：{e}") from e
        except APIError as e:
            raise CloudError("api", f"小米云返回错误：{e}") from e
        except (KeyError, ValueError, TypeError) as e:
            raise CloudError("api", f"小米云的回复看不懂：{e!r}") from e

    def homes(self):
        homes = self.call(self.get_homes_list)
        self._owners = {h["id"]: int(h["uid"]) for h in homes}
        return homes

    def devices(self, home_id):
        return self.call(self.get_devices_list, home_id)

    def scenes(self, home_id):
        return self.call(self.get_scenes_list, home_id)

    def get(self, items):
        """items: [(did, siid, piid)] → {(did, siid, piid): (code, 值, 上报时间)}"""
        out = {}
        for i in range(0, len(items), 50):
            part = [{"did": d, "siid": s, "piid": p} for d, s, p in items[i:i + 50]]
            for r in self.call(self.get_devices_prop, part) or []:
                out[(r["did"], r["siid"], r["piid"])] = (r.get("code", 0), r.get("value"), r.get("updateTime") or 0)
        return out

    def _result(self, r):
        code = r.get("code", 0) if isinstance(r, dict) else -1
        if code not in (0, 1):
            raise CloudError("api", code_text(code))

    def set(self, did, siid, piid, value):
        self._result(self.call(self.set_devices_prop, {"did": did, "siid": siid, "piid": piid, "value": value}))

    def act(self, did, siid, aiid, ins):
        self._result(self.call(self.run_action, {"did": did, "siid": siid, "aiid": aiid, "value": ins}))

    def scene(self, scene_id, home_id):
        if not self.call(self.run_scene, scene_id, home_id):
            raise CloudError("api", "场景没有执行成功")

    def login_begin(self):
        """→ {"refreshed": True} 或含 loginUrl 的二维码数据"""
        with self._auth_lock:
            r = self.call(self._get_qr_login_data)
        if r.get("refreshed"):
            self._auth_ok_at = 0
        return r

    def login_wait(self, data):
        self.call(self._complete_qr_login, data)
        self._auth_ok_at = 0


def write_private(path, data):
    """原子写入、只有自己能读：断电或两个线程同时写都不会留下半个文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{threading.get_ident()}.tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)

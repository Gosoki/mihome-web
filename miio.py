"""最小 miio 局域网客户端（UDP 54321）。只实现中控台用到的 MIoT 读写和动作。"""
import hashlib
import json
import socket
import struct
import threading
import time

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad


class MiioError(Exception):
    pass


class MiioTimeout(MiioError):
    """设备没回话（Wi-Fi 上偶尔丢包，或者是不认这条指令的老设备）"""


class Device:
    def __init__(self, ip, token_hex, timeout=1.0):
        self.ip = ip
        self.token = bytes.fromhex(token_hex)
        self.key = hashlib.md5(self.token).digest()
        self.iv = hashlib.md5(self.key + self.token).digest()
        self.timeout = timeout
        self.did = None
        self.stamp = 0
        self.stamp_at = 0.0
        self.msg_id = int(time.time()) % 10000
        self.lock = threading.Lock()

    def _sock(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(self.timeout)
        return s

    def _hello(self, s):
        s.sendto(bytes.fromhex("21310020" + "ff" * 28), (self.ip, 54321))
        h = s.recv(1024)
        self.did, self.stamp = struct.unpack(">II", h[8:16])
        self.stamp_at = time.time()

    def _crypt(self, data, enc):
        c = AES.new(self.key, AES.MODE_CBC, self.iv)
        return c.encrypt(pad(data, 16)) if enc else unpad(c.decrypt(data), 16)

    def send(self, method, params):
        with self.lock:
            s = self._sock()
            try:
                # 握手结果缓存 60 秒；时间戳按经过的秒数往前推
                if self.did is None or time.time() - self.stamp_at > 60:
                    self._hello(s)
                self.msg_id += 1
                body = self._crypt(json.dumps({"id": self.msg_id, "method": method, "params": params}).encode() + b"\x00", True)
                stamp = self.stamp + int(time.time() - self.stamp_at) + 1
                hdr = struct.pack(">HHIII", 0x2131, 32 + len(body), 0, self.did, stamp)
                s.sendto(hdr + hashlib.md5(hdr + self.token + body).digest() + body, (self.ip, 54321))
                while True:
                    r = s.recv(4096)
                    if len(r) <= 32:
                        continue
                    msg = json.loads(self._crypt(r[32:], False).rstrip(b"\x00"))
                    if msg.get("id") == self.msg_id:
                        break
            except TimeoutError as e:
                self.did = None  # 下次重新握手
                raise MiioTimeout(f"{self.ip}: timed out") from e
            except (OSError, ValueError) as e:
                self.did = None
                raise MiioError(f"{self.ip}: {e}") from e
            finally:
                s.close()
        if "error" in msg:
            raise MiioError(f"{self.ip}: {msg['error']}")
        return msg.get("result")

    def get_properties(self, items):
        """items: [(siid, piid)] → [{"siid","piid","code","value"}]"""
        return self.send("get_properties", [{"did": f"{s}-{p}", "siid": s, "piid": p} for s, p in items])

    def set_property(self, siid, piid, value):
        r = self.send("set_properties", [{"did": "set", "siid": siid, "piid": piid, "value": value}])
        code = r[0].get("code", -1) if r else -1
        if code not in (0, 1):
            raise MiioError(f"{self.ip}: set code {code}")
        return code

    def action(self, siid, aiid, ins):
        r = self.send("action", {"did": "call", "siid": siid, "aiid": aiid, "in": ins})
        if isinstance(r, dict) and r.get("code", 0) not in (0, 1):
            raise MiioError(f"{self.ip}: action code {r.get('code')}")
        return r

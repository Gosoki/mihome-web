"""最小 miio 局域网客户端（UDP 54321）。只实现中控台用到的 MIoT 读写和动作。"""
import hashlib
import json
import socket
import struct
import threading
import time

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad, unpad

CHUNK = 6  # 一次最多读几个属性：很多设备的回包到 1024 字节就截断，慢的设备一次读十个要一秒多


class MiioError(Exception):
    pass


class MiioTimeout(MiioError):
    """设备没回话（Wi-Fi 上偶尔丢包，或者是不认这条指令的老设备）"""


class MiioBadReply(MiioError):
    """回了，但内容是坏的（截断、或者某个属性让设备拼出了非法 JSON）"""


class Device:
    def __init__(self, ip, token_hex, timeout=1.0, port=54321):
        self.ip, self.port, self.token_hex = ip, port, token_hex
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
        s.connect((self.ip, self.port))  # connect 之后只收这台设备发来的包
        return s

    def _hello(self, s):
        s.send(bytes.fromhex("21310020" + "ff" * 28))
        h = s.recv(1024)
        if len(h) < 16:
            raise ValueError("握手回包太短")
        self.did, self.stamp = struct.unpack(">II", h[8:16])
        self.stamp_at = time.time()

    def _crypt(self, data, enc):
        c = AES.new(self.key, AES.MODE_CBC, self.iv)
        return c.encrypt(pad(data, 16)) if enc else unpad(c.decrypt(data), 16)

    def alive(self):
        """只握手：设备在不在局域网里（不管它认不认 MIoT）。"""
        with self.lock:
            s = self._sock()
            try:
                self._hello(s)
                return True
            except (OSError, ValueError):
                self.did = None
                return False
            finally:
                s.close()

    def send(self, method, params):
        with self.lock:
            s = self._sock()
            try:
                # 握手结果缓存 60 秒；时间戳按经过的秒数往前推
                if self.did is None or time.time() - self.stamp_at > 60:
                    self._hello(s)
                self.msg_id = self.msg_id % 9999999 + 1
                body = self._crypt(json.dumps({"id": self.msg_id, "method": method, "params": params}).encode() + b"\x00", True)
                stamp = self.stamp + int(time.time() - self.stamp_at) + 1
                hdr = struct.pack(">HHIII", 0x2131, 32 + len(body), 0, self.did, stamp)
                s.send(hdr + hashlib.md5(hdr + self.token + body).digest() + body)
                deadline = time.time() + self.timeout
                while True:
                    s.settimeout(max(deadline - time.time(), 0.01))
                    r = s.recv(4096)
                    if len(r) <= 32:
                        continue
                    try:
                        msg = json.loads(self._crypt(r[32:], False).rstrip(b"\x00"))
                    except ValueError as e:  # 解密或 JSON 坏了。握手没问题，不用重来
                        raise MiioBadReply(f"{self.ip}: 回包无法解析：{e}") from e
                    if msg.get("id") == self.msg_id:
                        break
            except TimeoutError as e:
                self.did = None  # 下次重新握手
                raise MiioTimeout(f"{self.ip}: 没有回应") from e
            except (OSError, ValueError) as e:
                self.did = None
                raise MiioError(f"{self.ip}: {e}") from e
            finally:
                s.close()
        if "error" in msg:
            err = msg["error"]
            if isinstance(err, dict) and err.get("code") == -30001:  # 设备自己说「Resp invalid json」
                raise MiioBadReply(f"{self.ip}: {err}")
            raise MiioError(f"{self.ip}: {err}")
        return msg.get("result")

    def _get(self, items):
        r = self.send("get_properties", [{"did": f"{s}-{p}", "siid": s, "piid": p} for s, p in items])
        if not isinstance(r, list) or len(r) < len(items):
            raise MiioBadReply(f"{self.ip}: 要 {len(items)} 个属性，只回了 {len(r) if isinstance(r, list) else r}")
        return {(x["siid"], x["piid"]): x["value"] for x in r if x.get("code", 0) == 0 and "value" in x}

    def _get_retry(self, items):
        try:
            return self._get(items)
        except MiioTimeout:  # Wi-Fi 上偶尔丢一个 UDP 包：读是幂等的，重试一次再说
            return self._get(items)

    def get_properties(self, items):
        """items: [(siid, piid)] → ({(siid, piid): 值}, {让设备回坏包的 (siid, piid)})

        分块读。某一块的回包是坏的，就拆成一个一个读，把有问题的那个属性挑出来，不连累其他属性。
        整台设备没回应才抛 MiioTimeout；不在两个返回值里的，是设备说没有、或者这次没读到的。"""
        out, bad = {}, set()
        for i in range(0, len(items), CHUNK):
            part = items[i:i + CHUNK]
            try:
                out |= self._get_retry(part)
            except MiioTimeout:
                if not out:
                    raise
                break  # 前面的块读到了，这会儿才丢包：剩下的交给调用方走云，不算设备有问题
            except MiioBadReply:
                for it in part:
                    try:
                        out |= self._get([it])
                    except MiioError:
                        bad.add(it)
                if len(part) > 1 and bad.issuperset(part):  # 全坏：不是个别属性的问题
                    raise
        return out, bad

    def set_property(self, siid, piid, value):
        params = [{"did": "set", "siid": siid, "piid": piid, "value": value}]
        try:
            r = self.send("set_properties", params)
        except MiioTimeout:  # 设成某个值是幂等的，丢包就再发一次，别为一个包绕去云端
            r = self.send("set_properties", params)
        code = r[0].get("code", -1) if isinstance(r, list) and r else -1
        if code not in (0, 1):
            raise MiioError(f"{self.ip}: 设置失败 code {code}")

    def action(self, siid, aiid, ins):
        # 动作不一定幂等（切换、步进），丢包也不重发
        r = self.send("action", {"did": "call", "siid": siid, "aiid": aiid, "in": ins})
        if isinstance(r, dict) and r.get("code", 0) not in (0, 1):
            raise MiioError(f"{self.ip}: 动作失败 code {r.get('code')}")

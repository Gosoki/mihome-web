"""mihome-web：网页版米家中控台的 HTTP 层。

页面、接口、状态推送（SSE）。没有访问密码，只适合内网；但会拒绝别的网站借浏览器发来的请求。
核心逻辑在 hub.py。
"""
import gzip
import hashlib
import ipaddress
import json
import queue
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from cloud import Cloud, CloudError, default_timeouts
from history import History
from hub import BadRequest, Hub, log

HERE = Path(__file__).parent
STATIC = HERE / "static"
TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon", ".webmanifest": "application/manifest+json"}
MAX_BODY = 256 * 1024
LAN_SUFFIX = (".local", ".lan", ".home", ".internal", ".home.arpa", ".localhost")


def host_allowed(host, extra):
    """防 DNS 重绑定：只认 IP、不带点的主机名、内网常用后缀，以及 config 里 allow_hosts 列的域名（".example.com" 含所有子域名）。"""
    name = urlsplit("//" + host).hostname or ""
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return "." not in name or name.endswith(LAN_SUFFIX) or any(
            name == h or (h.startswith(".") and name.endswith(h)) for h in extra)


class Assets:
    """静态文件一次读进内存，带内容哈希；BUILD 变了说明部署过新版，开着的页面会自己刷新。"""

    def __init__(self):
        raw = {f.name: f.read_bytes() for f in sorted(STATIC.iterdir()) if f.suffix in TYPES}
        self.build = hashlib.sha256(b"".join(raw.values())).hexdigest()[:10]
        raw["index.html"] = raw["index.html"].replace(b"__BUILD__", self.build.encode())
        self.files = {n: (b, gzip.compress(b, 9) if len(b) > 1000 and not n.endswith(".png") else None, TYPES[Path(n).suffix])
                      for n, b in raw.items()}


def make_handler(hub, cfg, assets, data_dir):
    extra_hosts = cfg.get("allow_hosts", [])

    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 75  # 空闲的长连接多久断开

        def log_message(self, *a):
            pass

        # ---------- 应答 ----------
        def _send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store", zipped=None):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
                zipped = gzip.compress(body, 5) if len(body) > 2000 else None
            use_gz = zipped and "gzip" in self.headers.get("Accept-Encoding", "")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            if zipped:
                self.send_header("Vary", "Accept-Encoding")
            if use_gz:
                body = zipped
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _error(self, code, msg):
            self._send(code, {"ok": False, "error": msg})

        def _asset(self, name, cache="no-cache"):
            f = assets.files.get(name)
            if not f:
                return self._error(404, "not found")
            self._send(200, f[0], f[2], cache, f[1])

        def _host_ok(self):
            host = self.headers.get("Host", "")
            if host_allowed(host, extra_hosts):
                return True
            self._error(403, f"不认识的域名 {host}：要用域名访问，把它加到 config.toml 的 allow_hosts 里再重启")
            return False

        # ---------- GET ----------
        def do_GET(self):
            if not self._host_ok():
                return
            u = urlsplit(self.path)
            path, q = u.path, parse_qs(u.query)
            try:
                self._get(path, q)
            except BadRequest as e:
                self._error(400, str(e))
            except (BrokenPipeError, ConnectionError, TimeoutError):
                self.close_connection = True
            except Exception as e:
                log("请求出错", self.path, repr(e))
                self._error(500, "服务出错了，看日志：journalctl -u mihome-web")

        do_HEAD = do_GET

        def _get(self, path, q):
            dids = q["dids"][0].split(",") if q.get("dids") else None
            if path in ("/", "/index.html", "/home"):  # /home：挂屏用，只显示首页
                return self._asset("index.html")
            if path.startswith("/static/"):  # 页面引用时带着 ?v=版本，可以一直缓存
                return self._asset(path[8:], "public, max-age=31536000, immutable" if "v" in q else "no-cache")
            if path in ("/favicon.ico", "/favicon.svg"):  # /favicon.ico 也给，别的页面（比如 hiyori）按惯例来取
                # data/favicon.png|svg|ico（git 忽略）可换成本机自己的图标，没有就用仓库自带的 SVG
                for f in (data_dir / n for n in ("favicon.png", "favicon.svg", "favicon.ico")):
                    if f.is_file():
                        return self._send(200, f.read_bytes(), TYPES[f.suffix], "max-age=3600")
                return self._asset("favicon.svg", "max-age=3600")
            if path == "/api/events" and self.command == "GET":
                return self._events(dids)
            if path == "/api/home":
                return self._send(200, hub.public_home() | {"build": assets.build})
            if path == "/api/settings":
                return self._send(200, hub.public_settings())
            if path == "/api/state":
                return self._send(200, {d.did: d.public() for d in list(hub.devices.values()) if dids is None or d.did in dids})
            if path == "/api/history":
                if not dids:
                    raise BadRequest("要带 dids")
                try:
                    hours, points = min(max(float(q.get("hours", ["24"])[0]), 1), 24 * 90), min(max(int(q.get("points", ["96"])[0]), 2), 500)
                except ValueError:
                    raise BadRequest("hours、points 要是数字") from None
                return self._send(200, hub.history.query(dids[:100], hours, points) if hub.history else {})
            if path.startswith("/api/spec/"):
                d = hub.devices.get(path[10:])
                return self._send(200, d.spec) if d and d.spec else self._error(404, "这台设备没有公开规格")
            if path == "/api/health":
                return self._send(200, {"ok": True, "ready": hub.home is not None, "cloud": hub.cloud_state["kind"], "build": assets.build})
            self._error(404, "not found")

        def _events(self, dids):
            """SSE：先推一份现有状态，之后有变化就推。"""
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")  # 前面有 nginx 时别攒着
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            q = hub.subscribe(dids)
            try:
                self._event("hello", {"build": assets.build})
                while True:
                    try:
                        self._event(*q.get(timeout=15))
                    except queue.Empty:
                        if q not in hub.clients:  # 积压太多被踢了：断开，让浏览器自己重连、重新拿全量
                            return
                        self._event("ping", {})
            except OSError:
                pass  # 页面关了
            finally:
                hub.unsubscribe(q)

        def _event(self, name, data):
            self.wfile.write(f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()

        # ---------- POST ----------
        def _same_origin(self):
            """别的网站可以让你的浏览器往这里发请求（CSRF）。要求 JSON 类型（跨站发要先过预检，这里不放行），带 Origin 的还要和 Host 一致。"""
            origin = self.headers.get("Origin")
            if self.headers.get_content_type() != "application/json":
                return False
            return not origin or urlsplit(origin).netloc.lower() == self.headers.get("Host", "").lower()

        def do_POST(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            if not 0 <= n <= MAX_BODY:
                self.close_connection = True
                return self._error(413, "请求太大")
            raw = self.rfile.read(n)
            if not self._host_ok():
                return
            if not self._same_origin():
                return self._error(403, "只接受本页面发来的 JSON 请求")
            path, body = urlsplit(self.path).path, {}
            try:
                body = json.loads(raw or b"{}")
                if not isinstance(body, dict):
                    raise BadRequest("要一个 JSON 对象")
                self._send(200, self._post(path, body))
            except BadRequest as e:
                self._error(400, str(e))
            except (KeyError, ValueError, TypeError) as e:
                log("参数不对", path, repr(e))
                self._error(400, f"参数不对：{e!r}")
            except CloudError as e:
                if e.kind != "api":
                    hub._cloud_failed(e)
                log("操作失败", path, self._what(body), "→", e)
                self._send(200, {"ok": False, "error": str(e)})
            except (BrokenPipeError, ConnectionError):
                self.close_connection = True
            except Exception as e:
                log("请求出错", path, repr(e))
                self._error(500, "服务出错了，看日志：journalctl -u mihome-web")

        def _what(self, body):
            d = hub.devices.get(str(body.get("did")))
            return " ".join([d.name if d else str(body.get("id", "")), str({k: v for k, v in body.items() if k not in ("did", "id")})])

        def _post(self, path, b):
            if path == "/api/settings":
                return hub.update_settings(b)
            if path == "/api/login":
                return hub.start_login()
            if path == "/api/refresh":
                return {"ok": hub.refresh(), "error": hub.cloud_state["msg"]}
            if path == "/api/get":
                return hub.read_all(b["did"])
            if path == "/api/set":
                r = hub.set_prop(b["did"], int(b["siid"]), int(b["piid"]), b["value"])
            elif path == "/api/action":
                r = hub.action(b["did"], int(b["siid"]), int(b["aiid"]), b.get("in", []))
            elif path == "/api/scene":
                r = hub.run_scene(b["id"])
            else:
                raise BadRequest("没有这个接口")
            log(self.client_address[0], path[5:], self._what(b), "→", r["via"], f"{r['ms']}ms")
            return r

    return H


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        pass  # 客户端半路断开之类，不用打一整段堆栈


def serve(cfg, hub, data_dir):
    srv = Server((cfg.get("bind", "0.0.0.0"), cfg.get("port", 12347)), make_handler(hub, cfg, Assets(), data_dir))
    hub.start()
    log(f"监听 {srv.server_address}")
    return srv


def main():
    with open(HERE / "config.toml", "rb") as f:
        cfg = tomllib.load(f)
    default_timeouts(cfg.get("cloud_timeout", 5))
    auth, data = (HERE / cfg.get("auth", "auth/auth.json")).resolve(), HERE / "data"
    auth.parent.mkdir(parents=True, exist_ok=True)
    hub = Hub(cfg, Cloud(auth), data, auth.parent, HERE / "spec-cache", History(data / "history.db"))
    serve(cfg, hub, data).serve_forever()


if __name__ == "__main__":
    main()

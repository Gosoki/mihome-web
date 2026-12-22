"""python -m unittest discover tests    （不用联网、不用登录、不碰真设备）"""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

import fake  # noqa: I001  先导入它，把项目目录放进 sys.path
import hub as hub_mod
import miio
import server
import spec
from history import History

NEXT_PORT = iter(range(54400, 54500))
hub_mod.log = server.log = lambda *a: None


def quiet(fn):
    try:
        fn()
    except (OSError, ValueError, AttributeError):  # 测试结束时连接被关掉
        pass


def wait(cond, sec=6):
    end = time.time() + sec
    while time.time() < end:
        if cond():
            return True
        time.sleep(.03)
    return False


class Base(unittest.TestCase):
    only = None      # 只要这几台设备，跑得快
    clean = ()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.root = Path(self.tmp.name)
        fake.write_specs(self.root / "spec")
        port = next(NEXT_PORT)
        self.cfg = {"port": 0, "bind": "127.0.0.1", "miio_port": port, "local_timeout": .25}
        self.cloud = fake.FakeCloud([d for d in fake.DEVICES if not self.only or d[0] in self.only], port=port)
        self.hub = self.new_hub()

    def new_hub(self):
        return hub_mod.Hub(self.cfg, self.cloud, self.root / "data", self.root / "auth", self.root / "spec", History(self.root / "data" / "h.db"))

    def tearDown(self):
        self.cloud.close()
        self.hub.history.db.close()
        self.tmp.cleanup()


class Miio(Base):
    only = {"101", "104", "107", "204"}

    def device(self, did):
        f = self.cloud.fakes[did]
        return f, miio.Device(f.ip, f.token.hex(), .25, self.cfg["miio_port"])

    def test_long_reply_is_read_in_chunks(self):
        """台灯属性多，一次全读会被截断在 1024 字节"""
        f, d = self.device("104")
        items = [(s["siid"], p["piid"]) for s in fake.SPECS["desk-lamp"] for p in s["props"]]
        f.vals.update({it: 1 for it in items})
        with self.assertRaises(miio.MiioBadReply):
            d._get(items)
        got, bad = d.get_properties(items)
        self.assertEqual((len(got), bad), (len(items), set()))

    def test_one_bad_property_does_not_spoil_the_rest(self):
        _, d = self.device("101")
        got, bad = d.get_properties([(2, 1), (2, 2), (2, 3), (3, 1)])
        self.assertEqual(bad, {(3, 1)})
        self.assertEqual(got[(2, 1)], True)

    def test_lost_packet_is_retried(self):
        f, d = self.device("107")
        f.drop = 1
        self.assertEqual(d.get_properties([(2, 2)])[0], {(2, 2): 80})
        f.drop = 1
        d.set_property(2, 2, 40)
        self.assertEqual(f.vals[(2, 2)], 40)

    def test_dead_device_times_out(self):
        f, d = self.device("107")
        f.mode = "dead"
        with self.assertRaises(miio.MiioTimeout):
            d.get_properties([(2, 1)])
        self.assertFalse(d.alive())


class HubTest(Base):
    def setUp(self):
        super().setUp()
        self.assertTrue(self.hub.refresh())

    def v(self, did, sp="2/1"):
        return self.hub.devices[did].public()["p"].get(sp, [None])[0]

    def test_poll_reads_everything_and_pushes(self):
        self.hub.start()
        q = self.hub.subscribe(None)
        self.addCleanup(self.hub.unsubscribe, q)
        self.assertTrue(wait(lambda: self.v("101") and self.v("103") and self.v("blt.1", "3/1001") and self.v("202", "11/2") == 45))
        self.assertTrue(wait(lambda: self.hub.devices["401"].proto == "none" or not self.hub.devices["401"].watch))
        self.assertEqual(self.hub.devices["103"].proto, "legacy")
        self.assertEqual(self.hub.devices["101"].proto, "miot")
        self.assertFalse(self.hub.devices["203"].online)
        # 设备自己变了（比如有人按了墙上开关），会推给页面
        while not q.empty():
            q.get()
        self.hub.settings["refresh_sec"] = 0
        self.hub.devices["106"].due = 0
        self.cloud.vals["106"][(2, 1)] = False
        self.assertTrue(wait(lambda: self.v("106") is False))
        self.assertTrue(wait(lambda: any("106" in d for e, d in list(q.queue) if e == "state")))

    def test_only_watched_devices_are_polled(self):
        self.hub.start()
        q = self.hub.subscribe(["105"])
        self.addCleanup(self.hub.unsubscribe, q)
        self.assertTrue(wait(lambda: self.v("105") is False))
        self.assertEqual(self.cloud.fakes["101"].log, [])

    def test_control_goes_local_and_keeps_new_value(self):
        r = self.hub.set_prop("105", 2, 1, True)
        self.assertEqual((r["via"], self.cloud.vals["105"][(2, 1)]), ("本地", True))
        # 在途的旧读数不许把刚设的值盖回去
        self.hub._store(self.hub.devices["105"], {(2, 1): False}, time.time())
        self.assertTrue(self.v("105"))
        self.hub._store(self.hub.devices["105"], {(2, 1): False}, time.time() + 5)
        self.assertFalse(self.v("105"))

    def test_bad_property_does_not_push_control_to_cloud(self):
        """打开详情读到坏属性，之后开关仍然走本地（以前会绕云端两分钟）"""
        vals = self.hub.read_all("101")
        self.assertEqual(vals["2/2"], 80)
        self.assertEqual(self.hub.set_prop("101", 2, 1, False)["via"], "本地")

    def test_legacy_lamp_is_fully_local(self):
        d = self.hub.devices["103"]
        self.hub.read_local(d, d.watch)
        self.assertEqual(d.proto, "legacy")
        for piid, val in ((1, False), (2, 20), (3, 3000), (4, 255)):
            self.assertEqual(self.hub.set_prop("103", 2, piid, val)["via"], "本地")
            self.assertEqual(self.cloud.vals["103"][(2, piid)], val)

    def test_speaker_without_local_support_is_remembered(self):
        d = self.hub.devices["401"]
        for _ in range(2):
            d.local_bad_at = 0
            self.assertEqual(self.hub.read_all("401")["2/1"], 35)
        self.assertEqual(d.proto, "none")
        self.assertFalse(d.public()["local"])
        self.assertEqual(self.new_hub().devices["401"].proto, "none")  # 重启后不用重新摸索

    def test_unreachable_device_falls_back_to_cloud(self):
        self.cloud.fakes["106"].mode = "dead"
        self.assertEqual(self.hub.set_prop("106", 2, 1, False)["via"], "云端")
        t = time.time()
        self.hub.set_prop("106", 2, 1, True)
        self.assertLess(time.time() - t, .2)  # 退避期内不再等本地超时

    def test_toggle_is_not_run_twice(self):
        """切换类动作：设备没回应时不许再走一遍云"""
        self.hub.devices["106"].proto = "miot"
        self.cloud.fakes["106"].drop = 9
        with self.assertRaises(hub_mod.CloudError):
            self.hub.action("106", 2, 1, [])
        self.assertNotIn("act", self.cloud.calls)

    def test_values_are_checked_against_spec(self):
        for args in (("101", 2, 2, 101), ("101", 2, 1, 1), ("101", 2, 5, 9), ("blt.1", 3, 1001, 5), ("101", 9, 9, 1), ("nope", 2, 1, True), ("101", 2, 2, "x")):
            with self.assertRaises(hub_mod.BadRequest, msg=args):
                self.hub.set_prop(*args)

    def test_starts_from_cache_when_cloud_is_down(self):
        self.cloud.down = "net"
        h = self.new_hub()
        self.assertEqual(len(h.devices), len(fake.DEVICES))
        self.assertFalse(h.refresh())
        self.assertEqual(h.cloud_state["kind"], "net")
        self.assertEqual(h.set_prop("105", 2, 1, True)["via"], "本地")
        h.start()  # 网络恢复后自己好
        self.cloud.down = None
        h.retry_at = 0
        h.wake.set()
        self.assertTrue(wait(lambda: h.cloud_state["kind"] == "ok"))

    def test_first_start_without_network_recovers(self):
        self.hub.home_cache.unlink()
        self.cloud.down = "net"
        h = self.new_hub()
        self.assertFalse(h.public_home()["ready"])
        h.start()
        self.assertTrue(wait(lambda: h.cloud_state["kind"] == "net"))
        self.cloud.down = None
        h.retry_at = 0
        h.wake.set()
        self.assertTrue(wait(lambda: h.public_home()["ready"]))

    def test_new_install_asks_for_login_then_loads(self):
        self.hub.home_cache.unlink()
        self.cloud.has_login = False
        h = self.new_hub()
        h.start()
        self.assertEqual((h.public_home()["ready"], h.cloud_state["kind"]), (False, "login"))
        self.assertIn("<svg", h.start_login()["svg"])
        self.assertTrue(wait(lambda: h.login["state"] == "ok"))
        self.assertTrue(h.public_home()["ready"])
        self.assertEqual(h.cloud_state["kind"], "ok")

    def test_settings_survive_and_bad_file_is_kept(self):
        self.hub.update_settings({"pinned": ["d:101", "d:101", "x"], "refresh_sec": 1, "names": {"101": "  大灯 ", "102": " "}, "junk": 1, "hidden": "no"})
        s = self.new_hub().settings
        self.assertEqual((s["pinned"], s["refresh_sec"], s["names"], s["hidden"]), (["d:101"], 2, {"101": "大灯"}, []))
        self.hub.settings_path.write_text("{oops", encoding="utf-8")
        self.assertEqual(self.new_hub().settings["pinned"], [])
        self.assertTrue(self.hub.settings_path.with_suffix(".bad.json").exists())

    def test_one_cloud_timeout_is_not_an_outage(self):
        self.cloud.down = "net"
        d = self.hub.devices["202"]
        self.hub.read_cloud([(d, (2, 1))])
        self.assertEqual(self.hub.cloud_state["kind"], "ok")
        self.hub.read_cloud([(d, (2, 1))])
        self.assertEqual(self.hub.cloud_state["kind"], "net")
        self.cloud.down = None
        self.hub.read_cloud([(d, (2, 1))])
        self.assertEqual(self.hub.cloud_state["kind"], "ok")

    def test_history_is_recorded_once_per_report(self):
        for _ in range(3):
            self.hub._sample(True)
        got = self.hub.history.query(["blt.1", "blt.2"], 24, 50)
        self.assertEqual(got["blt.1"]["t"][0][1], 21.6)
        self.assertEqual(self.hub.history.db.execute("SELECT count(*) FROM sample WHERE did='blt.1'").fetchone()[0], 2)
        self.assertEqual(self.v("blt.2", "2/1003"), 12)


class Http(Base):
    def setUp(self):
        super().setUp()
        self.hub.refresh()
        self.srv = server.serve(self.cfg, self.hub, self.root / "data")
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)
        self.port = self.srv.server_address[1]

    def req(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        h = {"Content-Type": "application/json"} | {k.replace("_", "-"): v for k, v in headers.items()}
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def test_other_sites_cannot_control(self):
        body = {"did": "105", "siid": 2, "piid": 1, "value": True}
        me = f"127.0.0.1:{self.port}"
        self.assertEqual(self.req("POST", "/api/set", body, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.req("POST", "/api/set", body, Content_Type="text/plain")[0], 403)
        self.assertEqual(self.req("GET", "/api/home", Host="evil.example")[0], 403)
        self.assertFalse(self.cloud.vals["105"][(2, 1)])
        self.assertEqual(self.req("POST", "/api/set", body, Origin=f"http://{me}")[0], 200)
        self.assertTrue(self.cloud.vals["105"][(2, 1)])

    def test_hosts(self):
        for host, ok in (("10.0.0.5:1", 1), ("nas", 1), ("nas.local:80", 1), ("[::1]:5", 1), ("a.example.com", 0), ("mi.my.net", 1), ("notmy.net", 0), ("", 1)):
            self.assertEqual(server.host_allowed(host, [".my.net"]), bool(ok), host)

    def test_errors_are_json(self):
        self.assertEqual(self.req("POST", "/api/set", {"did": "101"})[0], 400)
        self.assertEqual(self.req("POST", "/api/nope", {})[0], 400)
        self.assertEqual(self.req("GET", "/static/../server.py")[0], 404)
        self.cloud.down = "net"
        code, data = self.req("POST", "/api/set", {"did": "202", "siid": 2, "piid": 1, "value": False})
        self.assertEqual((code, json.loads(data)["error"]), (200, "连不上小米云"))

    def test_events(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        c.request("GET", "/api/events?dids=105,blt.1")
        r = c.getresponse()
        self.assertEqual(r.status, 200)
        got = []

        def read():
            ev = None
            for line in r:
                line = line.decode().strip()
                if line.startswith("event:"):
                    ev = line[7:]
                elif line.startswith("data:"):
                    got.append((ev, json.loads(line[6:])))
        threading.Thread(target=lambda: quiet(read), daemon=True).start()
        self.assertTrue(wait(lambda: any(e == "state" and d.get("blt.1", {}).get("p") for e, d in got)))
        self.assertEqual(got[0][0], "hello")
        self.hub.set_prop("105", 2, 2, 33)
        self.assertTrue(wait(lambda: any(e == "state" and d.get("105", {}).get("p", {}).get("2/2", [0])[0] == 33 for e, d in got)))
        self.assertFalse(any("101" in d for e, d in got if e == "state"))
        c.close()

    def test_pages(self):
        for p in ("/", "/home", "/favicon.ico", "/api/home", "/api/settings", "/api/spec/101", "/api/state", "/api/health", "/api/history?dids=blt.1"):
            self.assertEqual(self.req("GET", p)[0], 200, p)
        self.assertNotIn(b"__BUILD__", self.req("GET", "/")[1])
        self.assertNotIn(b"token", self.req("GET", "/api/home")[1])


class SpecTest(unittest.TestCase):
    def test_decorate(self):
        s = spec.decorate({"services": [json.loads(json.dumps(x)) for x in fake.SPECS["plug"]]})
        acts = {a["key"]: a for x in s["services"] for a in x["actions"]}
        self.assertTrue(acts["restore-factory"]["danger"])
        self.assertFalse(acts["toggle"]["danger"])
        self.assertEqual(s["services"][0]["props"][0]["name"], "开关")
        self.assertTrue(next(p for x in s["services"] for p in x["props"] if p["key"] == "rec-one")["raw"])


if __name__ == "__main__":
    unittest.main()

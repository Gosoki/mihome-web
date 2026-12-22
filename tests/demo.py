"""演示模式：不用登录、不碰真设备，看看页面长什么样。

    python tests/demo.py [端口]        默认 12399；加 --net-down 看断网时的样子，--new 看还没登录时的样子
"""
import sys
import tempfile
from pathlib import Path

import fake  # noqa: I001  先导入它，把项目目录放进 sys.path
import hub as hub_mod
import server
from history import History

args = [a for a in sys.argv[1:] if not a.startswith("--")]
root = Path(tempfile.mkdtemp(prefix="mihome-demo-"))
fake.write_specs(root / "spec")
cloud = fake.FakeCloud(latency=.15)
history = History(root / "data" / "history.db")
fake.fill_history(history)
cfg = {"bind": "127.0.0.1", "port": int(args[0]) if args else 12399, "miio_port": fake.PORT, "local_timeout": .6}
if "--new" in sys.argv:
    cloud.has_login = False
hub = hub_mod.Hub(cfg, cloud, root / "data", root / "auth", root / "spec", history)
hub.settings["pinned"] = ["d:101", "d:102", "d:106", "d:ir.1", "d:ir.2", "d:201", "d:203", "d:204", "d:205", "d:blt.1", "d:blt.3", "d:blt.4", "d:301", "d:302", "d:401", "s:1", "s:2"]
if "--new" not in sys.argv:
    hub.refresh()
if "--net-down" in sys.argv:
    cloud.down = "net"
srv = server.serve(cfg, hub, root / "data")
print(f"打开 http://127.0.0.1:{cfg['port']}  （挂屏：/home）", flush=True)
srv.serve_forever()

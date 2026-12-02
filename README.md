# mihome-web

网页版米家中控台。在家里任意一台常开的 Linux 机器上装好，手机、平板、电脑用浏览器打开，就能按房间查看和控制米家设备。

思路参考 [MiHome-Windows](https://github.com/huanyuejue/MiHome-Windows)：同样基于 [mijiaAPI](https://github.com/Do1e/mijia-api)，按设备规格自动生成控件，只是做成网页。

**和米家 App 最大的不同**：有内网 IP 的 Wi-Fi 设备（灯、插座等），指令直接在局域网里用 miio 协议发给设备，不绕小米云，单条指令一般 20–40ms。直连没回话会先重试一次，仍失败才改走云端，这台设备之后 2 分钟内走云。卡片状态只读当前页面显示的设备，走云的设备 30 秒才读一次，尽量少打小米云。人在海外、小米云延迟高或丢包时，差别最明显。

## 功能
| 功能 | 说明 |
|---|---|
| 首页 | 常用的设备和场景收在第一个标签「首页」里，按电器、温湿度、人体传感器、其他设备、场景分栏：设备在详情里点「加到首页」，场景点卡片上的「☆」 |
| 编辑 | 在「首页」「全部」点右上「✎ 编辑」：直接拖动卡片排序（同一栏里换位置）；卡片角上「☆ / ★」快速加到首页、移出首页，首页里是「✕」移出。编辑时卡片上的开关先停用，点「✓ 完成」退出。挂屏页没有编辑 |
| 挂屏模式 | 打开 `http://<地址>:12347/home` 只显示首页，没有房间标签和设置，适合平板常亮挂着当开关面板 |
| 按房间浏览 | 首页之后是「全部」（同样按类分栏）和各房间标签，最后一个是「场景」 |
| 设备卡片 | 主开关一键开关；传感器显示温度、湿度、有人 / 无人；红外设备有「开」「关」按钮；离线设备变灰；走局域网直连的带「本地」标记 |
| 设备详情 | 点卡片打开，按设备规格自动生成控件：开关、滑块、下拉框、执行按钮，名称用规格里的中文；可以加到首页、改名、隐藏 |
| 手动场景 | 一键执行米家 App 里建的手动场景 |
| 网页扫码登录 | 第一次打开页面直接扫码登录米家，不用在服务器上跑命令；登录过期了在设置里重新扫码 |
| 设置页 | 标签行最右边的「⚙ 设置」，见下文 |
| 深浅色 | 跟随系统，手机、平板、电脑都能用 |

## 🚀 快速开始
需要：Linux + systemd，和米家设备在同一个局域网里（要能访问设备的 UDP 54321 端口）。Python 不用自己装：`install.sh` 用 [uv](https://github.com/astral-sh/uv) 装一份独立的 Python 3.12（没有 uv 会先自动装上）。

```bash
git clone https://github.com/Gosoki/mihome-web.git
cd mihome-web
sudo ./install.sh
```
装好后浏览器打开脚本最后打印的地址（默认端口 12347），用米家 App 扫码登录即可。

| 操作 | 命令 |
|---|---|
| 更新 | `sudo ./install.sh`（自动 `git pull`） |
| 用本地代码重装、不拉更新 | `sudo ./install.sh --no-pull` |
| 看日志 | `journalctl -u mihome-web -f` |
| 卸载（保留登录凭据和设置） | `sudo ./install.sh --uninstall` |
| 卸载并删除凭据、设置、虚拟环境 | `sudo ./install.sh --uninstall --purge` |

`install.sh` 做的事：`git pull --ff-only` 拉最新代码（以仓库主人的身份执行，不会在 `.git` 里留下 root 的文件；代码有更新就换新版脚本接着跑；本地改过代码或和远端分叉时停下来提示）→ 用 uv 在项目目录里建 `.venv`（Python 3.12）并装依赖 → 没有 `config.toml` 就从模板复制一份 → 按项目实际路径生成 `/etc/systemd/system/mihome-web.service` → 启动并检查服务。重复运行就是更新。

### 不用 systemd（Windows、macOS 或临时试用）
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows：.venv\Scripts\pip
cp config.example.toml config.toml
.venv/bin/python server.py                      # Windows：.venv\Scripts\python server.py
```

## 🤖 给 AI 智能体的安装指令
```bash
git clone https://github.com/Gosoki/mihome-web.git && cd mihome-web && sudo ./install.sh
# 成功标志：最后一行打印「已启动：http://<IP>:12347」，且 systemctl is-active mihome-web 为 active
# 接着让用户在浏览器里打开该地址，用米家 App 扫码登录（扫码只能由用户本人完成）
```

## ⚙ 设置页
| 设置 | 说明 |
|---|---|
| 米家账号 | 显示登录状态，可以重新扫码登录 |
| 家庭 | 账号下有多个家庭时切换 |
| 隐藏离线设备 | |
| 隐藏没有可用功能的设备 | 既不能控制、也没有读数的设备，比如无线开关、打印机 |
| 首页 | 显示挂屏地址（首页的增删和排序在页面上的「✎ 编辑」里做） |
| 排序 | 「全部」里拖过顺序后出现，可以恢复默认排序 |
| 打开页面时显示 | 默认打开哪个标签（首页、全部或某个房间） |
| 自动刷新间隔 | 页面在前台时多久刷新一次状态 |
| 已隐藏的设备 / 改过名的设备 | 在设备详情里隐藏或改名的，在这里恢复 |

设置保存在服务器的 `data/settings.json`，所有打开这个页面的设备共用（包括首页内容，所以在电脑上调好，平板上的挂屏页刷新后就是同样的）。改名只在本页面生效，不会改米家 App 里的名字。

## 控制路径
| 设备 | 怎么控制 |
|---|---|
| Wi-Fi 设备，支持 MIoT（大部分灯、插座、摄像机） | 局域网 `get_properties` / `set_properties` / `action` |
| 老款 Yeelight（只认旧指令的，比如部分灯带、台灯） | 主开关走局域网 `get_prop` / `set_power`，其他属性走云 |
| 蓝牙、蓝牙 Mesh、红外设备，以及拿不到内网 IP 的设备 | 小米云 |
| 手动场景 | 小米云 |

局域网直连要用的设备 token 和内网 IP，都来自米家云的设备列表，不用自己抓。
设备规格和中文名取自 [miot-spec.org](https://home.miot-spec.com/)，缓存在 `spec-cache/`。

## 配置（`config.toml`）
一般不用改。改完重启：`sudo systemctl restart mihome-web`。

| 项 | 默认 | 说明 |
|---|---|---|
| `home` | 空 | 默认家庭；网页设置里选过家庭的话以网页为准 |
| `auth` | `auth/auth.json` | 米家登录凭据存放位置 |
| `bind` / `port` | `0.0.0.0` / `12347` | 监听地址和端口 |
| `cloud_timeout` | 5 | 小米云请求超时（秒） |
| `local_timeout` | 1.0 | 局域网直连超时（秒） |
| `refresh_min` | 30 | 多久重新拉一次设备列表（分钟） |

## 接口
| 接口 | 作用 |
|---|---|
| `GET /home` | 挂屏页（同一个前端，只显示首页） |
| `GET /api/home` | 家庭、房间、设备、场景；没登录时返回 `{"ready": false}` |
| `GET /api/state?dids=a,b` | 设备卡片上的值（主开关、温湿度、有人），不带 `dids` 就是全部在线设备；按设备缓存（本地 2 秒、走云 30 秒）。页面只请求当前标签显示的设备，挂屏只看首页时不会把整个家都拉一遍 |
| `GET /api/spec/<did>` | 某台设备整理后的规格 |
| `POST /api/get` | `{"items":[{"did","siid","piid"}]}` 读属性 |
| `POST /api/set` | `{"did","siid","piid","value"}` 写属性，返回走的是本地还是云端、耗时 |
| `POST /api/action` | `{"did","siid","aiid","in":[]}` 执行动作 |
| `POST /api/scene` | `{"id"}` 执行手动场景 |
| `GET` / `POST /api/settings` | 读 / 改网页设置 |
| `POST /api/login` | 开始扫码登录，返回二维码 SVG；进度看 `/api/settings` 里的 `login` |

## 📁 仓库结构
| 文件 | 作用 |
|---|---|
| `install.sh` | 一键安装、更新（自动 git pull）、卸载（`--uninstall`） |
| `server.py` | 服务端：设备列表、状态、读写、设置、登录接口，静态页面 |
| `miio.py` | 最小 miio 局域网客户端（UDP 54321） |
| `spec.py` | 取设备规格，整理成控件要用的结构 |
| `static/index.html` | 前端页面（单文件，不用构建） |
| `static/favicon.svg` | 网站图标（`/favicon.ico` 也返回它） |
| `login.py` | 命令行扫码登录（网页登录不方便时用） |
| `config.example.toml` | 配置模板 |

## 🛡️ 安全说明
- **没有访问密码，只适合内网使用。** 能打开这个页面的人，就能开关你家所有设备，也能在设置页重新扫码登录。不要直接映射到公网；在外面要用，就走 VPN 或 Tailscale 这类内网通道。
- `auth/auth.json` 相当于米家账号的登录凭据（`install.sh` 会把 `auth/` 设成只有 root 能读）。`config.toml`、`auth/`、`data/`、`spec-cache/` 都在 `.gitignore` 里，不会提交。
- 如果同一个账号还有别的程序在用 mijiaAPI，各用各的 `auth.json` 副本，避免两个进程同时刷新 token、互相覆盖文件。

## 已知限制
- 云端返回的是设备**最后一次上报的值**，蓝牙设备的状态可能比实际晚一些。
- 红外设备的「开」「关」只是发一次遥控码，页面上看不到它的真实状态。
- 只在作者自己家的设备上测过（Yeelight 灯、几款插座、领普传感器、米家温湿度计、红外遥控等），别的设备的控件可能不完美，欢迎提 issue。

## 许可证
[GPL-3.0](LICENSE)

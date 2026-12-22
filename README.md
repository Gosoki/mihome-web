# mihome-web

网页版米家中控台。在家里任意一台常开的 Linux 机器上装好，手机、平板、电脑用浏览器打开，就能按房间查看和控制米家设备。

思路参考 [MiHome-Windows](https://github.com/huanyuejue/MiHome-Windows)：同样基于 [mijiaAPI](https://github.com/Do1e/mijia-api)，按设备规格自动生成控件，只是做成网页。

<picture>
  <source media="(prefers-color-scheme: light)" srcset="docs/desktop-light.png">
  <img src="docs/desktop.png" alt="电脑上：左边是房间导航，右边是设备卡片，灯的填充宽度是亮度、颜色是色温">
</picture>

| 首页 | 灯的详情 | 温湿度曲线 |
|:---:|:---:|:---:|
| <img src="docs/phone-home.png" width="250" alt="手机上的首页"> | <img src="docs/phone-lamp.png" width="250" alt="灯的详情：开关、亮度、色温、颜色"> | <img src="docs/phone-climate.png" width="250" alt="7 天的温度和湿度曲线"> |

<sub>截图来自自带的演示模式，都是假数据。</sub>

**和米家 App 最大的不同**
- **快**：有内网 IP 的 Wi-Fi 设备（灯、插座等），指令直接在局域网里用 miio 协议发给设备，不绕小米云，一般 20–40ms。直连连着两次没回应才改走云端。人在海外、小米云延迟高或丢包时，差别最明显。
- **断网也能用**：设备列表在本机存了一份。宽带断了、小米云挂了、登录过期了，局域网里的灯和插座照样能看能控；网络恢复后自己好，不用重启。
- **不用等**：状态由服务器在后台读，有变化立刻推给所有打开的页面。打开就有内容，某台设备失联也不会拖慢别的。

## 功能
| 功能 | 说明 |
|---|---|
| 灯的卡片 | 填充的宽度是亮度，颜色是当前色温；**在卡片上横着拖就是调亮度**，圆按钮开关，点卡片进详情调色温和颜色 |
| 插座 | 支持计量的直接显示现在多少瓦 |
| 温湿度 | 大数字加近 24 小时小曲线，点开看 24 小时 / 7 天 / 30 天；偏潮、偏干会标出来。历史由本机每 10 分钟记一次，保留 90 天 |
| 人体传感器 | 有人 / 没人，以及这个状态持续多久了 |
| 顶部摘要 | 室外温度、几盏灯亮着（点开可以逐个关、一键全关）、哪些房间有人、哪些设备要留意（连不上、电量低于 20%、温湿度计很久没上报） |
| 首页 | 常用的设备和场景收在这里。点「编辑」后点卡片角上的星星加入，直接拖动排序 |
| 挂屏模式 | `http://<地址>:12347/home` 只显示首页，固定深色，适合平板常亮挂着，或者内嵌到别的看板里。服务器更新后会自己换成新版，不用去平板上刷新 |
| 按房间浏览 | 导航里直接看到每个房间的温度、有没有人、有没有灯亮着 |
| 设备详情 | 按设备规格自动生成控件，常用的在前，其余的折叠；格式化存储卡、恢复出厂之类的操作会先确认 |
| 手动场景 | 一键执行米家 App 里建的手动场景 |
| 网页扫码登录 | 第一次打开页面直接扫码登录米家，不用在服务器上跑命令 |
| 手机、平板、电脑 | 深浅色跟随系统；手机上可以「添加到主屏幕」当 App 用 |

### 挂屏页
平板常亮挂着用的 `/home`：只有首页上的东西，没有导航和设置，右上角留空给内嵌它的看板放关闭按钮。

![挂屏页](docs/kiosk.png)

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
只想先看看长什么样：装好依赖后把最后一行换成 `python tests/demo.py`，打开 http://127.0.0.1:12399 ，不用登录，也不碰真设备。

## 🤖 给 AI 智能体的安装指令
```bash
git clone https://github.com/Gosoki/mihome-web.git && cd mihome-web && sudo ./install.sh
# 成功标志：最后一行打印「已启动：http://<IP>:12347」，且 systemctl is-active mihome-web 为 active
# 接着让用户在浏览器里打开该地址，用米家 App 扫码登录（扫码只能由用户本人完成）
```

## ⚙ 设置页
| 设置 | 说明 |
|---|---|
| 米家账号 | 登录状态，可以重新扫码 |
| 设备列表 | 在米家 App 里加了设备、改了名字或房间之后，点「刷新」立刻同步（平时有人开着页面时每 30 分钟自动刷一次） |
| 家庭 | 账号下有多个家庭时切换 |
| 隐藏连不上的设备 / 隐藏没有可用功能的设备 | 后者指既不能控制、也没有读数的，比如无线开关、打印机 |
| 打开页面时显示 | 默认打开哪个标签 |
| 状态刷新间隔 | 局域网直连的设备多久读一次；走小米云的固定 30 秒 |
| 卡片顺序 | 拖动过之后出现，可以恢复默认 |
| 已隐藏的设备 / 改过名的设备 | 在设备详情里隐藏或改名的，在这里恢复 |

设置保存在服务器的 `data/settings.json`，所有打开的页面共用、立刻同步：在电脑上调好首页，平板上的挂屏页马上就变。改名只在本页面生效，不会改米家 App 里的名字。

## 控制路径
| 设备 | 怎么控制 |
|---|---|
| Wi-Fi 设备，支持 MIoT（大部分灯、插座、摄像机） | 局域网 `get_properties` / `set_properties` / `action` |
| 老款 Yeelight（只认旧指令的，比如部分灯带、台灯） | 局域网 `get_prop` / `set_power` / `set_bright` / `set_ct_abx` / `set_rgb` |
| 蓝牙、蓝牙 Mesh、红外设备，不支持局域网控制的 Wi-Fi 设备（比如小爱音箱），以及拿不到内网 IP 的设备 | 小米云 |
| 手动场景 | 小米云 |

一台设备支持哪种，第一次用到时自动试出来并记住。局域网直连要用的设备 token 和内网 IP，都来自米家云的设备列表，不用自己抓。
真设备有些怪脾气，这里都处理了：回包超过 1024 字节会被截断（所以每次只读 6 个属性）；有的设备某一个属性一读就回坏 JSON（挑出来只让它走云，不连累整台）；切换类动作没收到回应时不会再走一遍云，免得执行两次。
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
| `refresh_min` | 30 | 有人开着页面时，多久重新拉一次设备列表（分钟） |
| `allow_hosts` | `[]` | 用域名访问时要列出来，比如 `["home.example.com"]`；用 IP 或主机名访问不用管 |

## 接口
`POST` 都要带 `Content-Type: application/json`。

| 接口 | 作用 |
|---|---|
| `GET /home` | 挂屏页（同一个前端，只显示首页） |
| `GET /api/home` | 家庭、房间、设备、场景；还没有设备列表时返回 `{"ready": false}` |
| `GET /api/state?dids=a,b` | 设备最新状态：`{did: {online, local, p: {"siid/piid": [值, 时间]}}}`，不带 `dids` 就是全部。读的是缓存，立刻返回 |
| `GET /api/events?dids=a,b` | 实时推送（SSE）：先推一份全量 `state`，之后有变化才推；另有 `settings`、`home`（设备列表变了）、`cloud`（小米云状态）事件 |
| `GET /api/history?dids=a&hours=24&points=96` | 温湿度历史：`{did: {t: [[时间, 平均, 最低, 最高]], h: …}}` |
| `GET /api/spec/<did>` | 某台设备整理后的规格 |
| `POST /api/get` | `{"did"}` 现场读这台设备的所有属性 |
| `POST /api/set` | `{"did","siid","piid","value"}` 写属性，会按规格检查；返回走的是本地还是云端、耗时 |
| `POST /api/action` | `{"did","siid","aiid","in":[]}` 执行动作 |
| `POST /api/scene` | `{"id"}` 执行手动场景 |
| `GET` / `POST /api/settings` | 读 / 改网页设置 |
| `POST /api/refresh` | 立刻重新拉设备列表 |
| `POST /api/login` | 开始扫码登录，返回二维码 SVG；进度看 `/api/settings` 里的 `login` |
| `GET /api/health` | 服务是否正常、有没有设备列表、小米云状态 |

没有页面开着时，后台只做一件事：每 10 分钟读一次温湿度（一个请求）。

## 📁 仓库结构
| 文件 | 作用 |
|---|---|
| `install.sh` | 一键安装、更新（自动 git pull）、卸载（`--uninstall`） |
| `server.py` | HTTP 层：页面、接口、实时推送、来源检查 |
| `hub.py` | 核心：设备列表和本机缓存、后台轮询、本地 / 云端选路、控制、设置 |
| `miio.py` | 最小 miio 局域网客户端（UDP 54321） |
| `cloud.py` | 小米云（在 mijiaAPI 上补多线程、断网和登录失效的区分） |
| `spec.py` | 取设备规格，整理成控件要用的结构 |
| `history.py` | 温湿度历史（SQLite） |
| `static/` | 前端：`index.html`、`app.css`、`app.js`，不用构建 |
| `tests/` | 自动测试，和一个假的家（`fake.py`：假小米云加会应答 miio 的假设备） |
| `login.py` | 命令行扫码登录（网页登录不方便时用） |
| `config.example.toml` | 配置模板 |

## 开发
```bash
python tests/demo.py                  # 演示模式：不用登录、不碰真设备，打开 http://127.0.0.1:12399
python -m unittest discover tests     # 自动测试
```

## 🛡️ 安全说明
- **没有访问密码，只适合内网使用。** 能打开这个页面的人，就能开关你家所有设备，也能在设置页重新扫码登录。不要直接映射到公网；在外面要用，就走 VPN 或 Tailscale 这类内网通道。
- 别的网站借你的浏览器往这里发请求（CSRF、DNS 重绑定）会被拒绝：控制接口只收本页面发来的 JSON，用域名访问要先在 `allow_hosts` 里登记。
- `auth/` 里是米家账号的登录凭据和设备 token，`data/` 里是网页设置和温湿度历史（`install.sh` 把这两个目录设成只有 root 能读）。它们和 `config.toml`、`spec-cache/` 都在 `.gitignore` 里，不会提交。
- 如果同一个账号还有别的程序在用 mijiaAPI，各用各的 `auth.json` 副本，避免两个进程同时刷新 token、互相覆盖文件。

## 已知限制
- 云端返回的是设备**最后一次上报的值**，蓝牙设备的状态可能比实际晚一些。
- 红外设备的「开」「关」只是发一次遥控码，页面上看不到它的真实状态。
- 彩光灯的规格里分不出现在亮的是白光还是彩光，卡片颜色按色温画。
- 只在作者自己家的设备上测过（Yeelight 灯、几款插座、领普传感器、米家温湿度计、红外遥控等），别的设备的控件可能不完美，欢迎提 issue。

## 许可证
[GPL-3.0](LICENSE)

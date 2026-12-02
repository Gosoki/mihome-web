# mihome-web

网页版米家中控台。在家里任意一台常开的机器上跑起来，手机、平板、电脑用浏览器打开，就能按房间查看和控制米家设备。

思路参考 [MiHome-Windows](https://github.com/huanyuejue/MiHome-Windows)：同样基于 [mijiaAPI](https://github.com/Do1e/mijia-api)，按设备规格自动生成控件，只是做成网页。

**和米家 App 最大的不同**：有内网 IP 的 Wi-Fi 设备（灯、插座等），指令直接在局域网里用 miio 协议发给设备，不绕小米云，单条指令一般 20–40ms。直连失败会自动改走云端，这台设备之后 10 分钟内都走云。服务器在海外、小米云延迟高或丢包时，差别最明显。

## 功能
| 功能 | 说明 |
|---|---|
| 按房间浏览 | 顶部是房间标签，会记住上次选的标签 |
| 设备卡片 | 主开关一键开关；传感器显示温度、湿度、有人 / 无人；红外设备有「开」「关」按钮；离线设备变灰；走局域网直连的带「本地」标记 |
| 设备详情 | 点卡片打开，按设备规格自动生成控件：开关、滑块、下拉框、执行按钮，名称用规格里的中文 |
| 手动场景 | 「场景」标签里一键执行米家 App 里建的手动场景 |
| 自动刷新 | 页面在前台时每 5 秒刷新一次状态 |
| 深浅色 | 跟随系统，手机、平板、电脑都能用 |

## 控制路径
| 设备 | 怎么控制 |
|---|---|
| Wi-Fi 设备，支持 MIoT（大部分灯、插座、摄像机） | 局域网 `get_properties` / `set_properties` / `action` |
| 老款 Yeelight（只认旧指令的，比如部分灯带、台灯） | 主开关走局域网 `get_prop` / `set_power`，其他属性走云 |
| 蓝牙、蓝牙 Mesh、红外设备，以及拿不到内网 IP 的设备 | 小米云 |
| 手动场景 | 小米云 |

局域网直连用的设备 token 和内网 IP，都来自米家云的设备列表，不用自己抓。
设备规格和中文名取自 [miot-spec.org](https://home.miot-spec.com/)，缓存在 `spec-cache/`。

## 快速开始
需要 Python 3.11 及以上，运行的机器要和设备在同一个局域网里（要能访问设备的 UDP 54321 端口）。

```bash
git clone <本仓库地址> mihome-web && cd mihome-web
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt      # Windows：.venv\Scripts\pip
.venv/bin/python login.py                       # 用米家 App 扫 auth/login-qr.png 里的二维码
cp config.example.toml config.toml              # 有多个家庭时，在 home 里写家庭名
.venv/bin/python server.py
```
然后浏览器打开 `http://<这台机器的 IP>:12347`。

### 用 systemd 常驻（Linux）
```bash
sudo cp -r . /opt/mihome-web                    # 或者改 deploy/mihome-web.service 里的路径
sudo cp deploy/mihome-web.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now mihome-web
journalctl -u mihome-web -f
```
卸载：
```bash
sudo systemctl disable --now mihome-web && sudo rm /etc/systemd/system/mihome-web.service && sudo systemctl daemon-reload
```

## 配置（`config.toml`）
| 项 | 默认 | 说明 |
|---|---|---|
| `home` | 空 | 米家 App 里的家庭名；账号下只有一个家庭时可以不填 |
| `auth` | `auth/auth.json` | `login.py` 生成的登录凭据 |
| `bind` / `port` | `0.0.0.0` / `12347` | 监听地址和端口 |
| `cloud_timeout` | 5 | 小米云请求超时（秒） |
| `local_timeout` | 1.0 | 局域网直连超时（秒） |
| `refresh_min` | 10 | 多久重新拉一次设备列表（分钟） |

## 接口
| 接口 | 作用 |
|---|---|
| `GET /api/home` | 家庭、房间、设备、场景 |
| `GET /api/state` | 所有在线设备卡片上的值（主开关、温湿度、有人），2 秒缓存 |
| `GET /api/spec/<did>` | 某台设备整理后的规格 |
| `POST /api/get` | `{"items":[{"did","siid","piid"}]}` 读属性 |
| `POST /api/set` | `{"did","siid","piid","value"}` 写属性，返回走的是本地还是云端、耗时 |
| `POST /api/action` | `{"did","siid","aiid","in":[]}` 执行动作 |
| `POST /api/scene` | `{"id"}` 执行手动场景 |

## 文件
| 文件 | 作用 |
|---|---|
| `server.py` | 服务端：设备列表、状态、读写接口、静态页面 |
| `miio.py` | 最小 miio 局域网客户端（UDP 54321） |
| `spec.py` | 取设备规格，整理成控件要用的结构 |
| `static/index.html` | 前端页面（单文件，不用构建） |
| `login.py` | 米家扫码登录，凭据存到 `auth/auth.json` |
| `config.example.toml` | 配置模板 |
| `deploy/mihome-web.service` | systemd 单元 |

## 注意
- **没有登录功能，只适合内网使用。** 能打开这个页面的人，就能开关你家所有设备。不要直接映射到公网；在外面要用，就走 VPN 或 Tailscale 这类内网通道。
- `auth/auth.json` 相当于米家账号的登录凭据，`config.toml`、`auth/`、`spec-cache/` 都已经写进 `.gitignore`，不会提交。
- 如果同一个账号还有别的程序在用 mijiaAPI，各用各的 `auth.json` 副本，避免两个进程同时刷新 token、互相覆盖文件。
- 米家登录过期后，日志会一直报云端请求失败，重新运行 `login.py` 扫码就行。
- 云端返回的是设备**最后一次上报的值**，蓝牙设备的状态可能比实际晚一些。
- 红外设备的「开」「关」只是发一次遥控码，页面上看不到它的真实状态。
- 只在作者自己家的设备上测过（Yeelight 灯、几款插座、领普传感器、米家温湿度计、红外遥控等），别的设备的控件可能不完美，欢迎提 issue。

## 许可证
[GPL-3.0](LICENSE)

#!/usr/bin/env bash
# mihome-web 一键安装 / 更新 / 卸载（Linux + systemd）。
#   sudo ./install.sh                        安装 / 更新：先 git pull，再建 venv、装依赖、生成 systemd 服务并启动
#   sudo ./install.sh --no-pull              不拉代码，用目录里现有的代码装
#   sudo ./install.sh --uninstall [--purge]  卸载服务；加 --purge 连登录凭据、设置、venv 一起删（代码不删）
set -euo pipefail
cd "$(dirname "$0")"
DIR=$(pwd)
NAME=mihome-web
UNIT=/etc/systemd/system/$NAME.service
PYVER=3.12   # 用 uv 装的独立 Python，不依赖系统 python / python3-venv

NO_PULL=0; UNINSTALL=0; PURGE=0
for a in "$@"; do
  case "$a" in
    --no-pull)   NO_PULL=1 ;;
    --uninstall) UNINSTALL=1 ;;
    --purge)     PURGE=1 ;;
    *) echo "用法：sudo ./install.sh [--no-pull]  |  sudo ./install.sh --uninstall [--purge]"; exit 1 ;;
  esac
done
[ "$PURGE" = 0 ] || [ "$UNINSTALL" = 1 ] || { echo "--purge 要和 --uninstall 一起用"; exit 1; }

[ "$(id -u)" -eq 0 ] || { echo "请用 root 运行：sudo ./install.sh $*"; exit 1; }

if [ "$UNINSTALL" = 1 ]; then
  if [ -f "$UNIT" ]; then
    # 指着别的目录的服务（另一份克隆装的）不归这一份管
    WD=$(sed -n 's/^WorkingDirectory=//p' "$UNIT" | head -1)
    [ -z "$WD" ] || [ "$WD" = "$DIR" ] || { echo "$UNIT 指着 $WD，不是这一份装的，没动"; exit 1; }
    systemctl disable --now -q "$NAME" || true
    rm -f "$UNIT"
    systemctl daemon-reload
    echo "已停止并删除服务 $NAME"
  else
    echo "没有找到 $UNIT，服务可能没装过"
  fi
  if [ "$PURGE" = 1 ]; then
    rm -rf .venv auth data spec-cache config.toml
    echo "已删除 .venv、auth/（米家登录凭据）、data/（网页设置、温湿度历史）、spec-cache/、config.toml"
    echo "项目代码还在 $DIR，不需要了可以直接删除这个目录"
  else
    echo "保留了 auth/（米家登录凭据）、data/（网页设置、温湿度历史）、config.toml 和 .venv"
    echo "要一起删掉：sudo ./install.sh --uninstall --purge"
  fi
  exit 0
fi

command -v systemctl >/dev/null || { echo "这台机器没有 systemd，请看 README 手动运行 server.py"; exit 1; }

if [ "$NO_PULL" = 0 ] && [ -d .git ] && command -v git >/dev/null; then
  echo "[0/4] 拉取最新代码"
  # 用仓库主人的身份跑 git：root 直接操作别人的仓库会被 git 拒绝（dubious ownership），
  # 硬绕过去又会在 .git 里留下 root 的文件，主人之后自己 git pull 就没权限了
  OWNER=$(stat -c %U .)
  if [ "$OWNER" = root ]; then
    g() { git "$@"; }
  else
    OWNER_HOME=$(getent passwd "$OWNER" | cut -d: -f6)
    g() { runuser -u "$OWNER" -- env HOME="$OWNER_HOME" git "$@"; }
  fi
  OLD=$(g rev-parse HEAD)
  g pull --ff-only -q || {
    echo "git pull 失败（没联网、本地改过代码或和远端分叉了）。"
    echo "处理好再重跑；只想用现在的代码重装：sudo ./install.sh --no-pull"
    exit 1
  }
  NEW=$(g rev-parse HEAD)
  if [ "$OLD" != "$NEW" ]; then
    echo "代码已更新：${OLD:0:7} → ${NEW:0:7}，用新版安装脚本继续"
    exec bash "$DIR/install.sh" --no-pull
  fi
  echo "已是最新（${NEW:0:7}）"
fi
echo "[1/4] 准备 Python 虚拟环境（uv）"
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
  echo "安装 uv"
  command -v curl >/dev/null || { apt-get update -qq && apt-get install -y -qq curl ca-certificates; }
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi
command -v uv >/dev/null || { echo "uv 安装失败，检查这台机器能否联网"; exit 1; }
uv python install -q "$PYVER"
# 只在没有 venv 或版本不对时重建：uv venv 会整个换掉目录，不能在运行中的服务脚下做
if [ ! -x .venv/bin/python ] || ! .venv/bin/python -V 2>/dev/null | grep -q " $PYVER"; then
  systemctl stop "$NAME" 2>/dev/null || true
  uv venv -q --clear --python "$PYVER"
fi
uv pip install -q -r requirements.txt

echo "[2/4] 准备配置"
[ -f config.toml ] || cp config.example.toml config.toml
mkdir -p auth data
chmod 700 auth data

echo "[3/4] 写入 systemd 服务 $UNIT"
cat > "$UNIT" <<EOF
[Unit]
Description=mihome-web: 网页版米家中控台
After=network-online.target
Wants=network-online.target

[Service]
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python server.py
Environment=PYTHONUNBUFFERED=1
Restart=always
RestartSec=5
# 只需要写自己的目录、连内网设备和小米云，别的都不给
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=read-only
ReadWritePaths=$DIR
ProtectKernelTunables=true
ProtectControlGroups=true
RestrictSUIDSGID=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX AF_NETLINK

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q "$NAME"

echo "[4/4] 启动服务"
systemctl restart "$NAME"
PORT=$(sed -n 's/^port *= *\([0-9][0-9]*\).*/\1/p' config.toml)
# is-active 不够：崩溃重启的间隙里也会短暂显示 active。真去请求一次接口
health() { .venv/bin/python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:${PORT:-12347}/api/health', timeout=3)" 2>/dev/null; }
for _ in $(seq 20); do health && break; sleep 1; done
if ! health; then
  echo "启动失败（端口 ${PORT:-12347} 没有应答），最近的日志："
  journalctl -u "$NAME" -n 20 --no-pager
  exit 1
fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "已启动：http://${IP:-<这台机器的IP>}:${PORT:-12347}"
echo "第一次打开会提示扫码登录米家。看日志：journalctl -u $NAME -f"
echo "更新：sudo ./install.sh    卸载：sudo ./install.sh --uninstall"

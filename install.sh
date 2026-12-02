#!/usr/bin/env bash
# mihome-web 一键安装 / 更新（Linux + systemd）。
# 先 git pull 拉最新代码，再建 venv、装依赖、按当前目录生成 systemd 服务并启动。
# 重复运行就是更新。加 --no-pull 跳过拉代码（比如改了本地代码想直接重装）。
set -euo pipefail
cd "$(dirname "$0")"
DIR=$(pwd)
NAME=mihome-web
UNIT=/etc/systemd/system/$NAME.service
PY=${PYTHON:-python3}

[ "$(id -u)" -eq 0 ] || { echo "请用 root 运行：sudo ./install.sh"; exit 1; }
command -v systemctl >/dev/null || { echo "这台机器没有 systemd，请看 README 手动运行 server.py"; exit 1; }

if [ "${1:-}" != "--no-pull" ] && [ -d .git ] && command -v git >/dev/null; then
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
command -v "$PY" >/dev/null || { echo "找不到 $PY，请先安装 Python 3.11 以上"; exit 1; }
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "需要 Python 3.11 以上（当前：$("$PY" -V 2>&1)）"; exit 1; }

echo "[1/4] 准备 Python 虚拟环境"
if [ ! -x .venv/bin/python ]; then
  "$PY" -m venv .venv || { echo "创建 venv 失败。Debian / Ubuntu 请先运行：apt install python3-venv"; exit 1; }
fi
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "[2/4] 准备配置"
[ -f config.toml ] || cp config.example.toml config.toml
mkdir -p auth data
chmod 700 auth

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
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable -q "$NAME"

echo "[4/4] 启动服务"
systemctl restart "$NAME"
sleep 3
if ! systemctl is-active --quiet "$NAME"; then
  echo "启动失败，最近的日志："
  journalctl -u "$NAME" -n 20 --no-pager
  exit 1
fi

PORT=$(sed -n 's/^port *= *\([0-9][0-9]*\).*/\1/p' config.toml)
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo
echo "已启动：http://${IP:-<这台机器的IP>}:${PORT:-12347}"
echo "第一次打开会提示扫码登录米家。看日志：journalctl -u $NAME -f"
echo "更新：sudo ./install.sh    卸载：sudo ./uninstall.sh"

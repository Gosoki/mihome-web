#!/usr/bin/env bash
# mihome-web 卸载：停掉并删除 systemd 服务。
# 默认保留本目录里的登录凭据、设置和虚拟环境；加 --purge 一起删掉（项目代码本身不删）。
set -euo pipefail
cd "$(dirname "$0")"
NAME=mihome-web
UNIT=/etc/systemd/system/$NAME.service

[ "$(id -u)" -eq 0 ] || { echo "请用 root 运行：sudo ./uninstall.sh"; exit 1; }

if [ -f "$UNIT" ]; then
  systemctl disable --now -q "$NAME" || true
  rm -f "$UNIT"
  systemctl daemon-reload
  echo "已停止并删除服务 $NAME"
else
  echo "没有找到 $UNIT，服务可能没装过"
fi

if [ "${1:-}" = "--purge" ]; then
  rm -rf .venv auth data spec-cache config.toml
  echo "已删除 .venv、auth/（米家登录凭据）、data/（网页设置）、spec-cache/、config.toml"
  echo "项目代码还在 $(pwd)，不需要了可以直接删除这个目录"
else
  echo "保留了 auth/（米家登录凭据）、data/（网页设置）、config.toml 和 .venv"
  echo "要一起删掉：sudo ./uninstall.sh --purge"
fi

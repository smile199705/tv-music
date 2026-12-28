#!/usr/bin/env bash
# tsov — macOS 双击启动器
# 在 Finder 里双击本文件：首次会自动准备环境（装依赖 / 下音色库 / 编译宿主），
# 之后每次双击都会直接启动工作台并打开浏览器。

set -euo pipefail
cd "$(dirname "$0")"
ROOT="$PWD"

VENV_OK=0
HOST_OK=0
SF2_OK=0
[ -x "$ROOT/tsov/.venv/bin/tsov" ] && VENV_OK=1
[ -x "$ROOT/native/tsov-host/build/bin/tsov-host" ] && HOST_OK=1
[ -f "$ROOT/vendor/soundfonts/FluidR3_GM.sf2" ] && SF2_OK=1

if [ "$VENV_OK" = "0" ] || [ "$HOST_OK" = "0" ] || [ "$SF2_OK" = "0" ]; then
  echo "[tsov] 首次使用，先准备运行环境（只需一次，之后会快很多）..."
  if ! bash scripts/setup_macos.sh; then
    echo ""
    echo "[tsov] 环境准备失败，请查看上面的错误信息。按任意键关闭窗口。"
    read -r -n 1 -s || true
    exit 1
  fi
fi

# 如果脚本是从“隔离”下载状态来的（比如浏览器下载 zip），去掉 quarantine 属性
xattr -dr com.apple.quarantine "$ROOT" >/dev/null 2>&1 || true

bash scripts/start_web.sh

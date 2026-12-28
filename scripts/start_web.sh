#!/usr/bin/env bash
# tsov — macOS 启动工作台（等价于 Windows 的 scripts/start_web.ps1）
#
# 用法：bash scripts/start_web.sh
# 自定义端口：TSOV_PORT=9000 bash scripts/start_web.sh

set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$PWD"
PORT="${TSOV_PORT:-8790}"
URL="http://127.0.0.1:${PORT}"
TSOV_BIN="$ROOT/tsov/.venv/bin/tsov"

if [ ! -x "$TSOV_BIN" ]; then
  echo "[tsov] 还没有准备好运行环境。请先运行：bash scripts/setup_macos.sh"
  exit 1
fi

# 端口已被占用：如果就是 tsov，直接打开浏览器；否则提示换端口
if command -v lsof >/dev/null 2>&1 && lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >/dev/null 2>&1; then
  if curl -fsS --max-time 2 "$URL/api/health" >/dev/null 2>&1; then
    echo "[tsov] 工作台已经在运行：$URL ，正在打开浏览器 ..."
    if [ "${TSOV_NO_BROWSER:-0}" != "1" ]; then
      open "$URL" >/dev/null 2>&1 || true
    fi
    exit 0
  fi
  echo "[tsov] 端口 $PORT 被其他程序占用。可换个端口：TSOV_PORT=8791 bash scripts/start_web.sh"
  exit 1
fi

# 服务起来后自动打开默认浏览器（TSOV_NO_BROWSER=1 可禁用，便于脚本/测试）
if [ "${TSOV_NO_BROWSER:-0}" != "1" ]; then
  ( sleep 3; open "$URL" >/dev/null 2>&1 || true ) &
fi

echo ""
echo "=============================================="
echo "  tsov - 可视化音乐工作台"
echo "  地址   : $URL"
echo "  浏览器 : 约 3 秒后自动打开（也可手动输入上面的地址）"
echo "  停止   : 在本窗口按 Ctrl+C"
echo "=============================================="
echo ""

exec "$TSOV_BIN" web --host 127.0.0.1 --port "$PORT"

#!/usr/bin/env bash
# tsov 一键开箱包 · macOS 启动器（在 Finder 里双击本文件运行）
# 首次运行会去掉浏览器下载带来的 quarantine 属性；之后每次启动都由 bootstrap.py 自愈路径。
set -u
cd "$(dirname "$0")" || exit 1
ROOT="$(pwd)"

if [ ! -x "$ROOT/python-base/bin/python3" ]; then
  echo "[错误] 找不到 python-base/bin/python3 —— 请确认整个文件夹已完整解压（不要只拖出单个文件），再双击本启动器。"
  echo "       详见 使用说明.txt。"
  read -r -n 1 -s -p "按任意键关闭窗口…" _ || true
  echo
  exit 1
fi

# 去掉浏览器下载带来的隔离属性（否则 Gatekeeper 会拦截未签名的原生宿主与 python）
xattr -dr com.apple.quarantine "$ROOT" >/dev/null 2>&1 || true

"$ROOT/python-base/bin/python3" "$ROOT/bootstrap.py" "$@"
rc=$?
if [ "$rc" -ne 0 ]; then
  echo
  echo "[tsov] 已停止（退出码 $rc）。可运行下面命令查看自检结果："
  echo "  \"$ROOT/python-base/bin/python3\" \"$ROOT/bootstrap.py\" check"
  read -r -n 1 -s -p "按任意键关闭窗口…" _ || true
  echo
fi
exit "$rc"

#!/usr/bin/env bash
# tsov — macOS 一键环境准备（Apple Silicon / Intel 通用）
#
# 做的事情（幂等，可反复运行）：
#   1. 检查 Homebrew，缺什么装什么：uv / ffmpeg / fluid-synth
#   2. 用 uv 建 Python 3.12 虚拟环境 tsov/.venv 并安装项目依赖（含 cmake、ninja 构建工具）
#   3. 下载 GM 音色库 vendor/soundfonts/FluidR3_GM.sf2（约 148 MB，已存在则跳过）
#   4. 编译原生实时宿主 native/tsov-host/build/bin/tsov-host
#   5. 跑一遍宿主自检（--selftest --device null）确认可用
#
# 用法：bash scripts/setup_macos.sh

set -euo pipefail

cd "$(dirname "$0")/.."
ROOT="$PWD"
VENV="$ROOT/tsov/.venv"
VENV_PY="$VENV/bin/python"
HOST="$ROOT/native/tsov-host/build/bin/tsov-host"
SOUNDFONT="$ROOT/vendor/soundfonts/FluidR3_GM.sf2"

log()  { printf '\033[36m[tsov mac]\033[0m %s\n' "$*"; }
warn() { printf '\033[33m[tsov mac]\033[0m %s\n' "$*"; }
fail() { printf '\033[31m[tsov mac][错误]\033[0m %s\n' "$*" >&2; exit 1; }

if [ "$(uname -s)" != "Darwin" ]; then
  fail "这个脚本只能在 macOS 上运行。Linux 请手动参考 docs/setup-engines.md。"
fi

log "当前目录：$ROOT"

# 编译原生宿主需要 Xcode 命令行工具（clang++ / make 等）
if ! xcode-select -p >/dev/null 2>&1; then
  fail "缺少 Xcode Command Line Tools。请先在终端执行：xcode-select --install ，按弹窗提示装完后再重新运行本脚本。"
fi

# ---------- 1) Homebrew 依赖 ----------
if ! command -v brew >/dev/null 2>&1; then
  if [ -x /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
  elif [ -x /usr/local/bin/brew ]; then
    eval "$(/usr/local/bin/brew shellenv)"
  else
    fail "没找到 Homebrew。请先安装 Homebrew（https://brew.sh/ ，复制官网那一行命令到终端执行），装好后再重新运行本脚本。"
  fi
fi

brew_install_if_missing() {
  local pkg="$1"
  if brew list --versions "$pkg" >/dev/null 2>&1; then
    log "已安装：$pkg"
  else
    log "安装 Homebrew 包：$pkg ..."
    HOMEBREW_NO_AUTO_UPDATE=1 HOMEBREW_NO_INSTALL_CLEANUP=1 brew install "$pkg"
  fi
}

brew_install_if_missing uv
brew_install_if_missing ffmpeg
# FluidSynth：Python 离线渲染（pyfluidsynth）和原生宿主（dlopen）共用系统库
brew_install_if_missing fluid-synth

# ---------- 2) Python 3.12 虚拟环境 + 依赖 ----------
if [ ! -x "$VENV_PY" ]; then
  log "创建 Python 3.12 虚拟环境：tsov/.venv ..."
  uv venv "$VENV" --python 3.12
fi

log "安装 Python 依赖（uv pip install -e .）..."
uv pip install --python "$VENV_PY" -e "$ROOT" "numpy<2" "scipy<1.18"

# cmake / ninja 装进 venv，避免额外折腾系统路径
if [ ! -x "$VENV/bin/cmake" ] && ! command -v cmake >/dev/null 2>&1; then
  log "安装 cmake / ninja 到虚拟环境 ..."
  uv pip install --python "$VENV_PY" cmake ninja
fi
if [ ! -x "$VENV/bin/ninja" ] && ! command -v ninja >/dev/null 2>&1; then
  uv pip install --python "$VENV_PY" ninja
fi

# ---------- 3) 音色库 ----------
if [ -f "$SOUNDFONT" ]; then
  log "音色库已存在：vendor/soundfonts/FluidR3_GM.sf2"
else
  log "下载 GM 音色库 FluidR3_GM.sf2（约 148 MB，请耐心等待）..."
  "$VENV_PY" scripts/fetch_engines.py --only soundfont --no-verify
  [ -f "$SOUNDFONT" ] || fail "音色库下载失败：$SOUNDFONT"
fi

# ---------- 4) 编译原生宿主 ----------
CMAKE_BIN="cmake"
[ -x "$VENV/bin/cmake" ] && CMAKE_BIN="$VENV/bin/cmake"
export PATH="$VENV/bin:$PATH"

NEED_BUILD=0
if [ ! -x "$HOST" ]; then
  NEED_BUILD=1
elif [ -n "$(find "$ROOT/native/tsov-host/Source" "$ROOT/native/tsov-host/CMakeLists.txt" -newer "$HOST" -print -quit 2>/dev/null)" ]; then
  NEED_BUILD=1
fi

if [ "$NEED_BUILD" = "1" ]; then
  log "编译原生宿主 tsov-host（首次会下载 JUCE，需要几分钟）..."
  if [ ! -f "$ROOT/native/tsov-host/build/CMakeCache.txt" ]; then
    "$CMAKE_BIN" -S native/tsov-host -B native/tsov-host/build -G Ninja -DCMAKE_BUILD_TYPE=Release
  fi
  "$CMAKE_BIN" --build native/tsov-host/build
  [ -x "$HOST" ] || fail "原生宿主编译失败（未生成 $HOST）"
else
  log "原生宿主已是最新：$HOST"
fi

# ---------- 5) 自检 ----------
log "运行原生宿主自检 ..."
if "$HOST" --selftest --device null 2>/dev/null | grep -q "selftest=ok"; then
  log "宿主自检通过 ✓"
else
  warn "宿主自检未返回 selftest=ok，请手动检查：$HOST --selftest --device null"
fi

# 顺便确认 pyfluidsynth 能加载系统 FluidSynth 库
if "$VENV_PY" -c "import fluidsynth" >/dev/null 2>&1; then
  log "pyfluidsynth 系统库可用 ✓"
else
  warn "pyfluidsynth 未找到 FluidSynth 库：请确认 'brew install fluid-synth' 成功"
fi

log "全部完成！下次直接双击仓库根目录的「启动tsov.command」，或运行 bash scripts/start_web.sh"

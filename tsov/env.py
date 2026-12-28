"""极简 .env 加载（不引 python-dotenv）+ 平台能力查询。

- 从项目根 `.env` 读 KEY=VALUE；**已存在的环境变量不覆盖**（env 优先于 .env）
- .env 已被 .gitignore 排除（密钥不入库，AGENTS.md 硬约束）
- 平台能力（macOS / Windows / Linux 的宿主二进制、音频设备类型）集中在文件末尾，
  供 host / webapp / dsp 等上层按需读取，避免各模块各自写 `sys.platform` 判断。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_ENV_PATH = Path(__file__).resolve().parents[1] / ".env"


def platform_tag() -> str:
    """规范化的平台标识：win32 / darwin / linux。"""
    if sys.platform.startswith("win"):
        return "win32"
    if sys.platform == "darwin":
        return "darwin"
    return "linux"


def is_windows() -> bool:
    return platform_tag() == "win32"


def is_macos() -> bool:
    return platform_tag() == "darwin"


def default_live_device_type() -> str:
    """tsov-host 的「系统共享」音频设备类型名（JUCE AudioIODeviceType 名称）。

    - Windows：`Windows Audio`（WASAPI 共享）
    - macOS：`CoreAudio`
    - Linux：`ALSA`
    """
    tag = platform_tag()
    if tag == "win32":
        return "Windows Audio"
    if tag == "darwin":
        return "CoreAudio"
    return "ALSA"


def supports_exclusive_live_mode() -> bool:
    """是否支持 WASAPI 独占模式（当前仅 Windows 有该设备类型）。"""
    return platform_tag() == "win32"


def load_env(path: str | Path | None = None) -> None:
    """把 .env 里的 KEY=VALUE 注入 os.environ（不覆盖已有值）。"""
    p = Path(path) if path else _ENV_PATH
    if not p.is_file():
        return
    try:
        text = p.read_text(encoding="utf-8")
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value

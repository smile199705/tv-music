"""macOS / 跨平台适配回归测试。

覆盖本次改造新增的平台辅助函数与平台分支：
- tsov.env：platform_tag / default_live_device_type / supports_exclusive_live_mode
- host_client：宿主二进制候选路径与 TSOV_HOST_BIN 覆盖
- live_transport：设备类型按平台取值、非 Windows 忽略 exclusive
- record_sidecar：默认录音设备名回退
- locations：打开目录的平台分支（mock 不真正打开）
- sources：DEFAULT_ROOTS 的 macOS 路径
- sfizz_state：macOS VST3 bundle 布局识别
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from tsov import env as tsov_env
from tsov.host import host_client as hc
from tsov.host import locations
from tsov.host import sfizz_state
from tsov.webapp import record_sidecar as rs

pytestmark = pytest.mark.unit


def test_platform_tag_matches_sys_platform(monkeypatch):
    assert tsov_env.platform_tag() == (
        "win32" if sys.platform.startswith("win") else ("darwin" if sys.platform == "darwin" else "linux")
    )


@pytest.mark.parametrize(
    ("platform", "device_type", "exclusive"),
    [
        ("win32", "Windows Audio", True),
        ("darwin", "CoreAudio", False),
        ("linux", "ALSA", False),
    ],
)
def test_device_type_and_exclusive_support_by_platform(monkeypatch, platform, device_type, exclusive):
    monkeypatch.setattr(tsov_env.sys, "platform", platform)
    assert tsov_env.platform_tag() == platform
    assert tsov_env.default_live_device_type() == device_type
    assert tsov_env.supports_exclusive_live_mode() is exclusive


def test_host_binary_resolution_prefers_existing_candidate_and_env(tmp_path, monkeypatch):
    monkeypatch.delenv("TSOV_HOST_BIN", raising=False)
    root = tmp_path / "repo"
    bin_dir = root / "native" / "tsov-host" / "build" / "bin"
    bin_dir.mkdir(parents=True)
    candidate = hc.default_host_candidates(root)[0]
    assert not candidate.is_file()
    # 候选都不存在时返回平台首选路径
    assert hc.resolve_host_binary(root) == candidate
    # 放进一个同名可执行文件后应被选中（用候选实际路径，避免假设平台后缀）
    real = hc.default_host_candidates(root)[0]
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_bytes(b"bin")
    assert hc.resolve_host_binary(root) == real
    # 环境变量覆盖优先级最高
    override = tmp_path / "custom-host"
    override.write_bytes(b"bin")
    monkeypatch.setenv("TSOV_HOST_BIN", str(override))
    assert hc.resolve_host_binary(root) == override


def test_host_client_default_host_uses_resolver(monkeypatch, tmp_path):
    monkeypatch.delenv("TSOV_HOST_BIN", raising=False)
    client = hc.HostClient(tmp_path / "manifest.json")
    assert client.host == hc.resolve_host_binary(client.root)


def test_live_transport_device_types_per_platform(monkeypatch):
    from tsov.webapp import live_transport as lt
    from tsov.webapp.state import EventBus

    monkeypatch.delenv("TSOV_LIVE_DEVICE_TYPE", raising=False)
    monkeypatch.delenv("TSOV_LIVE_DEVICE_FALLBACK", raising=False)
    monkeypatch.setattr(lt, "get_global_settings", lambda: {"live_device_mode": "exclusive"})

    if tsov_env.is_windows():
        expected_shared = "Windows Audio"
    elif tsov_env.is_macos():
        expected_shared = "CoreAudio"
    else:
        expected_shared = "ALSA"

    transport = lt.LiveTransport(EventBus())
    if tsov_env.is_windows():
        assert transport._device_mode == "exclusive"
        assert transport._device_types() == ["Exclusive", expected_shared]
    else:
        # 非 Windows 没有 WASAPI 独占：即使全局设置里存了 exclusive，也按系统共享类型播放
        assert transport._device_mode == "shared"
        assert transport._device_types() == [expected_shared]


def test_status_exposes_exclusive_supported(monkeypatch):
    from tsov.webapp import live_transport as lt
    from tsov.webapp.state import EventBus

    monkeypatch.delenv("TSOV_LIVE_DEVICE_TYPE", raising=False)
    monkeypatch.setattr(lt, "get_global_settings", lambda: {})
    transport = lt.LiveTransport(EventBus())
    status = transport.status()
    assert status["exclusive_supported"] is tsov_env.supports_exclusive_live_mode()
    assert status["device_type"] == lt._DEVICE_TYPE_SHARED


def test_record_device_name_falls_back_per_platform(monkeypatch):
    monkeypatch.delenv("TSOV_RECORD_DEVICE", raising=False)
    # sounddevice 不可用时走默认回退：Windows 保留 GP-50，其他平台交给宿主自选（空串）
    monkeypatch.setattr(rs, "is_windows", lambda: True)
    assert rs._default_record_device_name() == "GP-50"
    monkeypatch.setattr(rs, "is_windows", lambda: False)
    assert rs._default_record_device_name() == ""
    monkeypatch.setenv("TSOV_RECORD_DEVICE", "My Mic")
    assert rs._default_record_device_name() == "My Mic"


def test_record_sidecar_default_device_type_is_platform(monkeypatch):
    assert tsov_env.default_live_device_type() in {"Windows Audio", "CoreAudio", "ALSA"}


def test_open_location_uses_platform_opener(monkeypatch, tmp_path):
    calls: list[tuple] = []

    class _FakePopen:
        def __init__(self, args, *a, **kw):
            calls.append(tuple(args))

    project_root = tmp_path / "proj"
    (project_root / "exports").mkdir(parents=True)
    (project_root / "score.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(locations.subprocess, "Popen", _FakePopen)
    monkeypatch.setattr(locations.sys, "platform", "darwin")
    locations.open_location("exports", project_root)
    assert calls and calls[-1][0] == "open"

    monkeypatch.setattr(locations.sys, "platform", "linux")
    monkeypatch.setattr(locations.shutil, "which", lambda name: "/usr/bin/xdg-open" if name == "xdg-open" else None)
    locations.open_location("exports", project_root)
    assert calls[-1][0] == "/usr/bin/xdg-open"


def test_sources_default_roots_include_macos_vst3(monkeypatch):
    import importlib

    from tsov import sources

    # 直接验证当前平台上的常量形态（macOS 上应包含用户级 VST3 目录）
    if sys.platform == "darwin":
        assert any("Library/Audio/Plug-Ins/VST3" in root for root in sources.DEFAULT_ROOTS)
    else:
        assert sources.DEFAULT_ROOTS  # 其他平台保持非空
    importlib.reload(sources)


def test_sfizz_valid_vst3_accepts_macos_bundle_layout(tmp_path):
    bundle = tmp_path / "sfizz.vst3"
    macos_dir = bundle / "Contents" / "MacOS"
    macos_dir.mkdir(parents=True)
    (macos_dir / "sfizz").write_bytes(b"bin")
    found = sfizz_state._valid_sfizz_vst3(bundle)
    assert found == bundle.resolve()


def test_game_python_path_platform_suffix():
    from tsov.dsp.backends import game

    if sys.platform.startswith("win"):
        assert game._GAME_VENV_PY.parts[-2:] == ("Scripts", "python.exe")
    else:
        assert game._GAME_VENV_PY.parts[-2:] == ("bin", "python")

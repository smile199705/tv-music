"""make_bundle（网盘一键包打包器）纯函数单测 —— E3 网盘包（2026-10-04）。

只测不落盘/不拷贝的逻辑（版本读取、过滤规则、目录白名单）；全流程 GB 级实测走人工验收（output/netdisk-bundle-2026-10-04/）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_make_bundle():
    spec = importlib.util.spec_from_file_location("make_bundle_mod", ROOT / "scripts" / "make_bundle.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_bootstrap():
    spec = importlib.util.spec_from_file_location(
        "bundle_bootstrap_mod", ROOT / "scripts" / "bundle-template" / "bootstrap.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_read_version_matches_package():
    import tsov

    mod = _load_make_bundle()
    assert mod.read_version() == tsov.__version__


def test_ignore_rules():
    mod = _load_make_bundle()
    # 普通源码目录：缓存 + 禁品都排除
    out = mod._ignore(r"C:\b\tsov", [".env", "main.py", "__pycache__", "x.pyc"])
    assert ".env" in out and "__pycache__" in out and "x.pyc" in out and "main.py" not in out
    # venv 内部：保留 pyc（启动更快），但 .env 仍永远排除
    keep = mod._ignore(r"C:\b\tsov\.venv\Lib\site-packages", ["__pycache__", "x.pyc", ".env"])
    assert "x.pyc" not in keep and "__pycache__" not in keep
    assert ".env" in keep
    # GAME venv 同理
    keep2 = mod._ignore(r"C:\b\vendor\GAME\.venv\Lib\site-packages", ["x.pyc"])
    assert "x.pyc" not in keep2


def test_whitelists():
    mod = _load_make_bundle()
    for d in ("tsov", "vendor", "scripts", "docs", "presets"):
        assert d in mod.ROOT_DIRS
    assert ".env.example" in mod.ROOT_FILES
    assert ".env" not in mod.ROOT_FILES


def test_git_tracked_has_no_process_archives():
    """docs 打包以公开面为准：跟踪集内不得含过程档案类文件。"""
    mod = _load_make_bundle()
    tracked = mod.git_tracked_files()
    assert "docs/glossary.md" in tracked
    assert not [x for x in tracked if "讨论记录" in x or "复述单" in x]


def test_gate_stage_zero_tolerance(tmp_path: Path):
    """门禁：stage 出现非公开面文件必须中止。"""
    mod = _load_make_bundle()
    tracked = {"docs/glossary.md"}
    stage = tmp_path / "stage"
    (stage / "docs").mkdir(parents=True)
    (stage / "docs" / "glossary.md").write_text("ok", encoding="utf-8")
    (stage / "bootstrap.py").write_text("ok", encoding="utf-8")
    mod.gate_stage(stage, tracked)  # 干净 → 通过
    (stage / "docs" / "内部档案.md").write_text("leak", encoding="utf-8")
    with pytest.raises(SystemExit):
        mod.gate_stage(stage, tracked)


def test_copy_docs_public_keeps_docs_prefix(tmp_path: Path):
    """docs 复制必须落在 stage/docs/ 下（保留相对路径；曾因剥前缀落错位被门禁抓出）。"""
    mod = _load_make_bundle()
    n = mod.copy_docs_public(tmp_path, {"docs/glossary.md"})
    assert n == 1
    assert (tmp_path / "docs" / "glossary.md").is_file()


def test_bundle_only_allows_release_host_and_public_docs(tmp_path: Path):
    mod = _load_make_bundle()
    assert mod.copy_docs_public(tmp_path, {"docs/tasks/private.md", "docs/archive/old.md"}) == 0
    host = tmp_path / mod.HOST_EXE
    host.parent.mkdir(parents=True)
    host.write_bytes(b"test")
    mod.gate_stage(tmp_path, set())
    host.with_suffix(".pdb").touch()
    with pytest.raises(SystemExit):
        mod.gate_stage(tmp_path, set())


def test_minimal_runtime_closure_is_web_only():
    """最小运行时闭包包含 dawdreamer，不含 torch/转录/分离等重型依赖。"""
    mod = _load_make_bundle()
    names = {d.metadata.get("Name", "").lower() for d in mod.minimal_runtime_closure()}
    for needed in ("fastapi", "uvicorn", "numpy", "soundfile", "pretty_midi", "mcp", "dawdreamer"):
        assert needed in names
    for excluded in ("torch", "transformers", "librosa", "scipy",
                     "audio-separator", "noisereduce", "onnxruntime"):
        assert excluded not in names


def test_vendor_whitelist_gate(tmp_path: Path):
    mod = _load_make_bundle()
    for rel in mod.VENDOR_FILES:
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    (tmp_path / "vendor" / "README.txt").write_text("ok", encoding="utf-8")
    mod.gate_vendor_minimal(tmp_path)
    extra = tmp_path / "vendor" / "GAME" / "model.pt"
    extra.parent.mkdir(parents=True)
    extra.write_bytes(b"x")
    with pytest.raises(SystemExit):
        mod.gate_vendor_minimal(tmp_path)


def test_default_paths_stay_inside_repo():
    mod = _load_make_bundle()
    assert str(mod.DEFAULT_STAGE).lower().startswith(str(ROOT).lower())
    assert str(mod.DEFAULT_OUT_DIR).lower().startswith(str(ROOT).lower())


def test_bundle_cleanup_removes_bootstrap_log_and_source_caches(tmp_path: Path):
    mod = _load_make_bundle()
    root = tmp_path / "bundle"
    log = root / "启动日志.txt"
    log.parent.mkdir(parents=True)
    log.write_text("selftest residue", encoding="utf-8")
    source_cache = root / "tsov" / "host" / "__pycache__"
    source_cache.mkdir(parents=True)
    (source_cache / "host_client.pyc").write_bytes(b"cache")
    venv_cache = root / "tsov" / ".venv" / "Lib" / "site-packages" / "__pycache__"
    venv_cache.mkdir(parents=True)
    (venv_cache / "dependency.pyc").write_bytes(b"kept startup cache")

    result = mod.cleanup_stage_runtime_artifacts(root)

    assert result == {"logs": 1, "caches": 1}
    assert not log.exists()
    assert not source_cache.exists()
    assert (venv_cache / "dependency.pyc").is_file()


def test_bundle_bootstrap_diagnostics_redact_secrets_and_explain_bound_ports(capsys):
    bootstrap = _load_bootstrap()
    text = bootstrap._redact_log_text(
        "api_key=super-secret Authorization: Bearer top-secret sk-abcdefghijklmnop"
    )
    assert "super-secret" not in text
    assert "top-secret" not in text
    assert "sk-abcdefghijklmnop" not in text
    assert "[REDACTED]" in text

    assert bootstrap._is_port_bind_failure(["[WinError 10013] cannot listen on 127.0.0.1:8790"])
    bootstrap._print_port_recovery(8790)
    output = capsys.readouterr().out
    assert "Get-NetTCPConnection -State Bound -LocalPort 8790" in output
    assert "启动tsov.bat --port 8791" in output


def test_bundle_launcher_template_has_persistent_startup_log_and_crlf():
    data = (ROOT / "scripts" / "bundle-template" / "start-tsov.bat").read_bytes()
    crlf = data.count(b"\r\n")
    assert crlf > 0
    assert data.count(b"\n") == crlf
    assert "启动日志.txt".encode("utf-8") in data
    assert b"python-base_missing" in data


def test_bound_port_and_sfz_diagnostics(tmp_path, capsys, monkeypatch):
    import socket
    bootstrap = _load_bootstrap()
    monkeypatch.setattr(bootstrap, "LOG_PATH", tmp_path / "check.log")
    with socket.socket() as bound:
        bound.bind(("127.0.0.1", 0))
        port = bound.getsockname()[1]
        failures = []
        assert bootstrap._pick_port(port, 2, failures) != port
        assert failures[0][0] == port
    path = tmp_path / "piano.sfz"
    path.write_text("<region> sample=钢琴/音.wav key=60", encoding="utf-8")
    assert bootstrap._check_sfz(path) == 1
    assert "纯英文目录" in capsys.readouterr().out
    missing = tmp_path / "missing.sfz"
    assert bootstrap._check_sfz(missing) == 1
    assert "找不到 SFZ" in capsys.readouterr().out


def test_platform_helpers_keep_windows_defaults():
    mod = _load_make_bundle()
    assert mod.host_bin_rel() == mod.HOST_EXE
    assert mod.host_bin_rel("win") == mod.HOST_EXE
    assert mod.host_bin_rel("macos") == mod.HOST_BIN_MAC
    assert "vendor/soundfonts/FluidR3_GM.sf2" in mod.vendor_files("macos")
    assert not any(x.endswith((".dll", ".exe")) for x in mod.vendor_files("macos"))
    assert mod.default_platform() in ("win", "macos")


def test_marker_excludes_platform():
    mod = _load_make_bundle()
    # Windows 包：!= win32 的依赖不装
    assert mod._marker_excludes_platform("sys_platform != 'win32'", "win")
    assert not mod._marker_excludes_platform("sys_platform == 'win32'", "win")
    # macOS 包：win32-only / 非 darwin 的依赖不装
    assert mod._marker_excludes_platform("sys_platform == 'win32'", "macos")
    assert mod._marker_excludes_platform("sys_platform != 'darwin'", "macos")
    assert not mod._marker_excludes_platform("sys_platform == 'darwin'", "macos")
    assert not mod._marker_excludes_platform("extra == 'dev'", "macos")


def test_macos_gate_stage_allows_command_launcher(tmp_path: Path):
    mod = _load_make_bundle()
    host = tmp_path / mod.HOST_BIN_MAC
    host.parent.mkdir(parents=True)
    host.write_bytes(b"bin")
    (tmp_path / "启动tsov.command").write_text("#!/bin/bash\n", encoding="utf-8")
    (tmp_path / "bootstrap.py").write_text("ok", encoding="utf-8")
    mod.gate_stage(tmp_path, set(), "macos")
    (tmp_path / "extra.txt").write_text("leak", encoding="utf-8")
    with pytest.raises(SystemExit):
        mod.gate_stage(tmp_path, set(), "macos")


def test_macos_vendor_whitelist_gate(tmp_path: Path):
    mod = _load_make_bundle()
    sf2 = tmp_path / "vendor" / "soundfonts" / "FluidR3_GM.sf2"
    sf2.parent.mkdir(parents=True)
    sf2.write_bytes(b"x")
    (tmp_path / "vendor" / "README.txt").write_text("ok", encoding="utf-8")
    mod.gate_vendor_minimal(tmp_path, "macos")
    extra = tmp_path / "vendor" / "fluidsynth" / "bin" / "libfluidsynth-3.dll"
    extra.parent.mkdir(parents=True)
    extra.write_bytes(b"x")
    with pytest.raises(SystemExit):
        mod.gate_vendor_minimal(tmp_path, "macos")


def test_gate_command_requires_lf_exec_and_bootstrap_call(tmp_path: Path):
    mod = _load_make_bundle()
    launcher = tmp_path / "启动tsov.command"
    launcher.write_text("#!/bin/bash\n\"$ROOT/python-base/bin/python3\" \"$ROOT/bootstrap.py\"\n", encoding="utf-8")
    launcher.chmod(0o755)
    mod.gate_command(tmp_path)
    launcher.chmod(0o644)
    with pytest.raises(SystemExit):
        mod.gate_command(tmp_path)
    launcher.chmod(0o755)
    launcher.write_bytes(launcher.read_bytes().replace(b"\n", b"\r\n"))
    with pytest.raises(SystemExit):
        mod.gate_command(tmp_path)


def test_sanitize_portable_paths_macos_layout(tmp_path: Path):
    mod = _load_make_bundle()
    venv = tmp_path / "tsov" / ".venv"
    sp = venv / mod.MACOS_VENV_SITE
    sp.mkdir(parents=True)
    (venv / "bin").mkdir()
    (venv / "bin" / "python").symlink_to("/opt/does/not/exist/python3")
    (venv / "pyvenv.cfg").write_text("home = /Users/someone/python\nversion_info = 3.12\n", encoding="utf-8")
    (sp / "_editable_impl_tsov.pth").write_text("/abs/stage\n", encoding="utf-8")
    (sp / "tsov-0.3.2.dist-info").mkdir()
    (sp / "tsov-0.3.2.dist-info" / "direct_url.json").write_text("{}", encoding="utf-8")
    mod.sanitize_portable_paths(tmp_path, "macos")
    assert (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()[0] == "home = python-base/bin"
    assert not (venv / "bin" / "python").exists()
    assert "/abs/stage" not in (sp / "_editable_impl_tsov.pth").read_text(encoding="utf-8")
    assert not (sp / "tsov-0.3.2.dist-info" / "direct_url.json").exists()


def test_verify_zip_command_requires_exec_bit(tmp_path: Path):
    import zipfile

    mod = _load_make_bundle()
    folder = "tsov-v0.3.2-macos-arm64"

    def _make(path: Path, mode: int) -> None:
        with zipfile.ZipFile(path, "w") as zf:
            info = zipfile.ZipInfo(f"{folder}/启动tsov.command")
            info.external_attr = (mode & 0o777) << 16
            zf.writestr(info, "#!/bin/bash\necho ok\n")
            info.flag_bits |= 0x800

    good = tmp_path / "good.zip"
    _make(good, 0o755)
    # zipfile.writestr 不保留 UTF-8 标志位，用真实文件写入路径重做
    src = tmp_path / "src" / "启动tsov.command"
    src.parent.mkdir()
    src.write_text("#!/bin/bash\necho ok\n", encoding="utf-8")
    src.chmod(0o755)
    good2 = tmp_path / "good2.zip"
    with zipfile.ZipFile(good2, "w") as zf:
        zf.write(src, f"{folder}/启动tsov.command")
    mod.verify_zip_command(good2, folder)
    src.chmod(0o644)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(bad, "w") as zf:
        zf.write(src, f"{folder}/启动tsov.command")
    with pytest.raises(SystemExit):
        mod.verify_zip_command(bad, folder)

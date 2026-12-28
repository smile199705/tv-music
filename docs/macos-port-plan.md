# macOS 本机运行改造计划与记录

> 目标：在不改变 Windows 行为、不破坏核心编曲/播放/导出能力的前提下，让 tsov 在 macOS（Apple Silicon 与 Intel）上从源码原生运行。
>
> 范围：平台适配层 + 一键脚本 + 文档 + 回归测试。**不触碰**乐谱模型、命令事务层、Agent、编曲、渲染等核心逻辑。

## 1. 现状盘点：哪里是 Windows-only

| 模块 | Windows 假设 | 影响 |
|---|---|---|
| `tsov/host/host_client.py` | 宿主二进制写死 `build/bin/Release/tsov-host.exe` | macOS 上找不到宿主，实时播放直接失败 |
| `tsov/webapp/live_transport.py` | 设备类型写死 `"Windows Audio"` / `"Exclusive"` | macOS（CoreAudio）上 `tsov-host` 报 `audio device type not found` |
| `tsov/webapp/record_sidecar.py` | 录音设备类型默认 `"Windows Audio"`、默认设备回退 `"GP-50"` | macOS 上录音拿不到输入 |
| `tsov/webapp/record_sidecar.py` / `live_transport.py` 前端默认值 | JS 初始值写死 `'Windows Audio'`，设置菜单展示 WASAPI 独占 | macOS 设置菜单出现无意义的独占选项 |
| `tsov/host/locations.py` | 只支持 `os.startfile`（资源管理器） | macOS 上「打开本机目录」按钮报错 |
| `tsov/sources.py` | 音源默认扫描目录写死 `C:/...`、`D:/...` | macOS 上 VST3 扫描为空 |
| `tsov/host/sfizz_state.py` | SFZ 依赖的 sfizz VST3 只识别 Windows 布局 | macOS 上 SFZ 轨不可用（可选能力） |
| `tsov/dsp/backends/game.py` | GAME 子进程 venv 路径写死 `Scripts/python.exe` | macOS 上 GAME 转录不可用（可选能力） |
| `native/tsov-host/Source/SF2Synth.cpp` | 只用 `LoadLibraryExW` 加载 `libfluidsynth-3.dll`，非 Windows 直接报 `SF2 playback is currently Windows-only` | macOS 上所有 GM/SF2 音色轨全部无声——**最核心的阻塞点** |
| `native/tsov-host/Source/MixEngine.cpp` | 自检里写死 DLL 路径 | macOS 自检无法加载 SF2 |
| `native/tsov-host/CMakeLists.txt` | `project(... LANGUAGES CXX)`：macOS 生成阶段报 `CMAKE_C_COMPILE_OBJECT` 缺失 | CMake 无法生成构建文件 |
| `native/tsov-host/Source/MixEngine.cpp`、`Main.cpp` | `juce::jmax<size_t>` / `jmin<size_t>` 在 ARM64 NEON 下命中未定义的 `SIMDNativeOps<unsigned long>` | macOS ARM64 编译失败 |
| `native/tsov-host/Source/Main.cpp` | IPC 服务用 `[NSApp run]`（`runDispatchLoop()`）阻塞；控制台进程（非 `.app`）下会立即返回 | macOS 上 `tsov-host --serve` 打印 `ipc_ready` 后秒退，网页播放连不上 |
| `native/tsov-host/Source/SF2Synth.cpp` | FluidSynth（macOS Homebrew 版带 PortAudio）并发 `new_fluid_settings()` 非线程安全 | 多轨并行预加载 SF2 时随机 SIGSEGV |
| 启动脚本 / 文档 | 只有 `scripts/start_web.ps1` 与 Windows 便携包 | macOS 用户没有傻瓜式入口 |

## 2. 改造原则

1. **平台差异收敛到一处**：`tsov/env.py` 提供 `platform_tag() / default_live_device_type() / supports_exclusive_live_mode()`，上层只读这些函数，不再散落 `sys.platform` 判断。
2. **Windows 路径零变化**：所有平台分支都保留原 Windows 值（`"Windows Audio"`、`"Exclusive"`、`.exe` 路径、`LoadLibraryExW`、`runDispatchLoop()`），Windows 原有测试继续通过。
3. **原生宿主最小改动**：SF2 动态库加载抽象为「Windows `LoadLibrary` / 其余 `dlopen`」两套实现；其他平台分支不改渲染、混音、图同步逻辑。
4. **核心路径经既有测试**：新增 `tests/unit/test_platform_support.py` 覆盖平台辅助函数；适配已有跨平台测试（`test_coldstart_batch1.py`、`test_live_transport.py`、`test_batch2_live_parity.py`、`test_host_cli_unicode_args.py`）使其在 Windows 与 macOS 都成立。
5. **入口做得足够傻瓜**：`scripts/setup_macos.sh`（一次性环境准备）、`scripts/start_web.sh`（启动并开浏览器）、根目录 `启动tsov.command`（Finder 双击入口）。

## 3. 实施步骤

### 阶段 0：可行性验证（已完成）
- 用 `uv` 建 Python 3.12 虚拟环境，`uv pip install -e . "numpy<2" "scipy<1.18"` 在 macOS arm64 全部成功（`dawdreamer 0.9.0` 有 `cp312-macosx_11_0_arm64` 轮子）。
- Homebrew 安装 `fluid-synth` 后 `import fluidsynth` 成功，`FluidR3_GM.sf2` 可加载；`ffmpeg` 已在 PATH。
- 用 `cmake 4.5.2 + Ninja + JUCE 8.0.9` 编译出 `native/tsov-host/build/bin/tsov-host`，`--selftest --device null` 通过，设备类型枚举为 `CoreAudio`。

### 阶段 1：Python 平台适配层
- `tsov/env.py`：`platform_tag / is_windows / is_macos / default_live_device_type / supports_exclusive_live_mode`。
- `tsov/host/host_client.py`：`default_host_candidates()` + `resolve_host_binary()`（支持 `TSOV_HOST_BIN` 覆盖；Windows 仍优先 `build/bin/Release/tsov-host.exe`，macOS/Linux 为 `build/bin/tsov-host`）。
- `tsov/webapp/live_transport.py`：`_DEVICE_TYPE_SHARED` 按平台取值（`Windows Audio` / `CoreAudio` / `ALSA`）；非 Windows 忽略持久化的 exclusive 模式；`/api/live/status` 增加 `exclusive_supported` 字段。
- `tsov/webapp/record_sidecar.py`：录音设备类型与默认设备名按平台回退（macOS 传空串让宿主选系统默认输入）。
- `tsov/host/locations.py`：Windows 用 `startfile`，macOS 用 `open`，Linux 用 `xdg-open`。
- `tsov/sources.py`：`DEFAULT_ROOTS` 按平台给默认扫描目录（macOS 增加 `~/Library/Audio/Plug-Ins/VST3` 与 `/Library/Audio/Plug-Ins/VST3`）。
- `tsov/host/sfizz_state.py`：识别 macOS VST3 bundle（`Contents/MacOS/*`）并补充 macOS sfizz 候选路径。
- `tsov/dsp/backends/game.py`：GAME venv 解释器路径按平台（`Scripts/python.exe` / `bin/python`）。

### 阶段 2：前端跟随平台
- `tsov/web/static/js/state.js`、`tsov/web/static/js/main.js`：去掉写死的 `'Windows Audio'` 兜底；当 `exclusive_supported === false` 时隐藏「输出模式」行与独占提示，并共享项显示为「系统默认输出（系统音频）」。Windows 界面保持原样。

### 阶段 3：原生宿主（C++ / JUCE）macOS 适配
- `CMakeLists.txt`：`LANGUAGES C CXX`。
- `SF2Synth.cpp`：
  - 非 Windows 新增 `dlopen/dlsym` 实现，候选顺序：显式路径 → `TSOV_FLUIDSYNTH_LIB` → `vendor/fluidsynth/lib/libfluidsynth.3.dylib` → `/opt/homebrew/lib/...` → `/usr/local/lib/...` → `libfluidsynth.3.dylib`（Linux 对应 `.so.3`）。
  - 新增 `fluidSynthInitMutex`，把 FluidSynth 的初始化 + 音色加载整段串行化（macOS brew 版 FluidSynth 的 PortAudio 后端在多线程同时 `new_fluid_settings()` 时会崩）。
- `MixEngine.cpp`：自检改为空路径（走平台默认探测）；两处 `jmin<size_t>` 显式转型使 ARM64 编译通过。
- `Main.cpp`：两处 `jmax<size_t>` 同款处理；非 Windows 用 `runDispatchLoopUntil(50)` 有界消息泵替代 `[NSApp run]`，让 IPC 服务常驻、编辑器窗口正常工作。

### 阶段 4：一键入口与文档
- `scripts/setup_macos.sh`：检查 Xcode CLT → `brew install uv ffmpeg fluid-synth` → `uv venv` + 依赖 → 下载音色库 → 编译宿主 → 自检。
- `scripts/start_web.sh`：起 `tsov web`（默认 8790）并自动打开浏览器；端口被占时提示或复用。
- `启动tsov.command`：Finder 双击入口（首次自动调用 setup，之后直接启动）。
- `docs/macos-setup.md`：零基础图文步骤式教程（本文件是计划，教程见该文件）。

### 阶段 5：验证
- 单元测试：`tests/unit/test_architecture.py`、`tests/unit/test_coldstart_batch1.py`、`tests/unit/test_live_transport.py`、`tests/unit/web/`、`tests/unit/live/`、`tests/unit/host/`、`tests/unit/core/`、`tests/unit/sources/`、`tests/unit/test_batch2_live_parity.py`（真实启动原生宿主）等。
- 端到端：`tsov host render` / `tsov render` 离线合成 WAV 有非零峰值；`tsov web` 启动后 `/api/live/status` 返回 `device_type=CoreAudio`、`exclusive_supported=false`；播放一个钢琴工程返回 `ok`，`playing=true`，`device_name` 为当前输出设备，停止正常。
- 原生自检：`tsov-host --selftest --device null` 输出 `selftest=ok` 且不再出现 `SF2 ... failed`。

### 阶段 6：VST3 插件链路实测（Dexed 1.1.1，免费开源）
- 安装：GitHub 下载 `Dexed-1.1.1-macOS.zip` 解压，`Dexed.vst3` 拷到 `~/Library/Audio/Plug-Ins/VST3/` 与仓库 `vendor/vst3/`（`vendor/` 已 gitignore），`xattr -dr com.apple.quarantine` 去隔离。
- 修复：
  - `native/tsov-host/Source/PluginHost.cpp`：`defaultSearchPaths()` 原来写死 Windows 的两个目录，改为平台相关（macOS：`~/Library/Audio/Plug-Ins/VST3`、`/Library/Audio/Plug-Ins/VST3`），并支持 `TSOV_VST3_PATH` 环境变量追加搜索目录。
  - `tsov/webapp/live_transport.py`：`_resolve_plugin()` 识别 macOS bundle（`Contents/MacOS/*`，文件名无 `.vst3` 后缀），否则实时播放报「VST3 插件不存在」；离线渲染（dawdreamer）本来就接受 bundle 目录。
- 实测：
  - `tsov-host --scan-vst3` → `vst3_count=1`（`plugin=Dexed / format=VST3`）。
  - `tsov-host --plugin-test <Dexed.vst3>` → `plugin=Dexed sample_rate=48000 parameters=2264 peak=0.132158 plugin_test=ok`。
  - `tsov-host --plugin-live <Dexed.vst3> --device null` → `run=ok`。
  - 离线渲染：`VST3Source("vendor/vst3/Dexed.vst3").render(...)`（dawdreamer 常驻 worker 子进程）peak≈0.132；`tsov render output/mac-vst3-test/score.json -o out.wav`（VST3 轨道工程）生成非零 WAV（peak≈0.097）。
  - 实时播放：工程含 `program: "vst3:vendor/vst3/Dexed.vst3"` 轨道，`POST /api/projects/<name>/play` 返回 200，`/api/live/status` 显示 `playing=true`、`plugin_load.state=ready`、`device_type=CoreAudio`，停止正常。
  - 音源库：`SourceLibrary.scan()` 识别 `~/Library/Audio/Plug-Ins/VST3/Dexed.vst3` 与 `vendor/soundfonts/FluidR3_GM.sf2`。

### 阶段 7：macOS 一键开箱包（`scripts/make_bundle.py --platform macos`）
- `make_bundle.py` 增加 `--platform {auto,win,macos}`（默认 auto：macOS 上出 macOS 包，Windows/Linux 上保持原 Windows 流程与全部原有门禁不变）。
- macOS 包结构：`启动tsov.command`（`scripts/bundle-template/start-tsov-macos.command`）+ `bootstrap.py`（跨平台化：POSIX venv 布局 `bin/python`、`lib/python3.12/site-packages`、`python-base/bin/python3`、`Contents/MacOS/*` 宿主路径、FluidSynth/ffmpeg 按系统查找）+ `python-base/`（python-build-standalone）+ 最小 venv（46 个发行包，约 242 MB）+ `vendor/soundfonts/FluidR3_GM.sf2` + `native/tsov-host/build/bin/tsov-host` + 文档/许可/示例工程。
- 搬家自愈：`bootstrap.fixup()` 在 macOS 上重写 `pyvenv.cfg`、重建 `tsov/.venv/bin/python → python-base/bin/python3` 链接、还原 `_sysconfigdata` 的 `@TSOV_PYTHON_BASE@` 占位符；`sanitize_portable_paths()` 打包前抹掉 symlink 与绝对路径；`sanitize_python_base()` 抹掉 python-build-standalone 里写死的开发机路径（否则私有路径门禁失败）。
- 门禁：`gate_command`（LF、可执行位、调用包内 python/bootstrap）、`verify_zip_command`（zip 内 UTF-8 标志 + 可执行位）、包内 `bootstrap.py check` 全部通过。
- 产物与验证：`work/verify/v03-bundle/tsov-v0.3.2-macos-arm64.zip`（约 256 MB）；解压到全新临时目录后运行 `bootstrap.py check` 全部 OK；经 `启动tsov.command` 启动，`/api/health` 返回 ok，`/api/live/status` 为 `CoreAudio`、`exclusive_supported=false`。
- 测试：`tests/unit/test_make_bundle.py` 新增 macOS 平台辅助、标记过滤、macOS 门禁、路径抹除、zip 可执行位等用例（21 passed）。

## 4. 已知限制与后续可做项

- **VST3 插件**：已用免费开源的 Dexed 1.1.1 完成扫描 / 离线渲染 / 实时播放全链路实测（见阶段 6）。仍未验证付费插件、插件编辑器窗口与插件 state 持久化在 macOS 下的显示/保存；`dawdreamer` 原生窗口泵在部分插件上可能需要额外处理。
- **可选转录引擎（RMVPE / GAME）**：属于大模型可选组件，本次只修了 GAME venv 路径的跨平台；并未在 macOS 上验证安装流程，未安装时相关功能按原有逻辑报错提示，不影响核心编曲/播放/导出。
- **macOS 便携包**：已支持 `python scripts/make_bundle.py --platform macos`（见阶段 7）；包内不随附 FluidSynth / ffmpeg（需目标机 `brew install fluid-synth ffmpeg`），且 Python 运行时为构建机架构（Apple Silicon 上生成 arm64 包）。
- **录音权限**：macOS 首次使用麦克风会弹权限框；需要给启动终端（Terminal / iTerm）授权。
- **已有 Windows 写入的全局设置**：若 `live_device_mode` 曾设为 `exclusive`，在 macOS 上会自动按 `shared`（CoreAudio）处理，无需手动清理。

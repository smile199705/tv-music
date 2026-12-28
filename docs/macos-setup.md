# tsov 在 macOS 上从零运行 · 小白教程

> 适用系统：macOS 13 及以上（Apple Silicon M 系列 / Intel 均可）。
> 全程只需要「双击一个文件」或者「复制粘贴几行命令」。
> 看不懂的步骤可以直接照着编号做，不需要理解原理。
> 已经能打开了、想直接开始做歌：看 [零乐理新手上手教程](beginner-guide.md)。

---

## 一、最省事的方式：双击启动（推荐）

### 第 1 步：打开项目文件夹

在「访达 / Finder」里进入 `tv-music` 文件夹（就是你 fork 下来、克隆到本机的那份代码）。

### 第 2 步：双击 `启动tsov.command`

- 第一次双击时，系统会自动做完这些事（**只需一次**，大概 5~15 分钟，取决于网速）：
  1. 安装 Homebrew 依赖：`uv`、`ffmpeg`、`fluid-synth`（如果缺）
  2. 创建 Python 3.12 虚拟环境并安装依赖
  3. 下载音色库文件 `FluidR3_GM.sf2`（约 148 MB）
  4. 编译原生音频宿主 `tsov-host`（首次会下载 JUCE 源码）
- 跑完后终端会显示：

  ```
  [tsov mac] 全部完成！...
  ==============================================
    tsov - 可视化音乐工作台
    地址   : http://127.0.0.1:8790
  ==============================================
  ```

- 约 3 秒后，浏览器会自动打开 `http://127.0.0.1:8790`，看到工作台界面就成功了。

之后每次用：**直接双击 `启动tsov.command`**，几秒就打开。停止服务：在终端窗口按 `Ctrl + C`，或直接关掉终端窗口。

### 如果双击后提示「无法打开，因为来自身份不明的开发者」

在 Finder 里 **右键点击 `启动tsov.command` → 打开 → 在弹窗里再点「打开」**，之后就不会再问了。

### 或者用终端直接运行

```bash
cd ~/Desktop/开发项目/personal/tv-music    # 换成你本机的实际路径
bash scripts/setup_macos.sh               # 首次环境准备（可重复运行）
bash scripts/start_web.sh                 # 启动工作台并自动打开浏览器
```

---

## 二、手动方式（只想弄明白每一步时看这里）

> 如果你已经用上面「双击」成功跑起来，可以跳过本节。

### 0. 先确认有几样工具

打开「终端」（聚焦搜索里输入 `Terminal`）。依次执行：

```bash
xcode-select -p          # 没有输出/报错 → 先执行：xcode-select --install
brew --version           # 没有 → 去 https://brew.sh 按官网命令装 Homebrew
uv --version             # 没有 → brew install uv
```

### 1. 安装音频依赖

```bash
brew install fluid-synth ffmpeg
```

- `fluid-synth`：负责把 MIDI 变成声音（GM 音色合成）。
- `ffmpeg`：音频格式转换/处理（很多功能会用到）。
- 如果提示已经装过（`already installed`），不用管。

### 2. 准备 Python 环境

```bash
cd ~/Desktop/开发项目/personal/tv-music

uv venv tsov/.venv --python 3.12
uv pip install --python tsov/.venv/bin/python -e . "numpy<2" "scipy<1.18"
uv pip install --python tsov/.venv/bin/python cmake ninja
```

- 第一条创建隔离的 Python 3.12 环境（不会污染系统）。
- 第二条安装项目依赖（会自动下载 `dawdreamer`、`pedalboard`、`fastapi` 等）。
- 第三条装编译工具（只在需要编译原生宿主时用得到）。

### 3. 下载音色库（148 MB）

```bash
tsov/.venv/bin/python scripts/fetch_engines.py --only soundfont --no-verify
```

下载完成后文件在 `vendor/soundfonts/FluidR3_GM.sf2`。

### 4. 编译原生音频宿主

```bash
PATH="$PWD/tsov/.venv/bin:$PATH" tsov/.venv/bin/cmake \
  -S native/tsov-host -B native/tsov-host/build -G Ninja -DCMAKE_BUILD_TYPE=Release
tsov/.venv/bin/cmake --build native/tsov-host/build
```

- 第一次会下载 JUCE 8.0.9 并编译 1~3 分钟。
- 成功后会生成 `native/tsov-host/build/bin/tsov-host`。

### 5. 自检

```bash
./native/tsov-host/build/bin/tsov-host --selftest --device null | tail -3
```

看到 `selftest=ok` 就说明宿主正常。

### 6. 启动工作台

```bash
tsov/.venv/bin/tsov web --host 127.0.0.1 --port 8790
```

然后浏览器打开 **http://127.0.0.1:8790** 。（推荐用 `bash scripts/start_web.sh`，它会自动帮你开浏览器。）

---

## 三、打开示例工程试一试

1. 在 Finder 里进入 `docs/assets/carnival/`，把 `Creation-Carnival.zip` 解压。
2. 把解压出来的 `Creation-Carnival` 文件夹整个放进 `tv-music/output/` 下：
   ```
   output/Creation-Carnival/score.json
   ```
3. 浏览器里刷新工程列表，就能看到并打开 `Creation-Carnival`。
4. 把鼠标放到播放按钮上 / 按空格试听。第一次播放会花 1~2 秒启动实时宿主，属于正常现象。

> 也可以在终端一行搞定：
> ```bash
> unzip -o docs/assets/carnival/Creation-Carnival.zip -d output/
> ```

---

## 四、常见问题 FAQ

### Q1：提示 `缺少 Xcode Command Line Tools`

在终端执行：

```bash
xcode-select --install
```

按弹窗提示安装（几分钟），装完重新跑 `bash scripts/setup_macos.sh`。

### Q2：提示 `没找到 Homebrew`

（1）打开 [https://brew.sh](https://brew.sh)，复制首页那一行 `/bin/bash -c "$(curl ...)"` 命令到终端执行；
（2）装完后再跑一次 `bash scripts/setup_macos.sh`。

### Q3：提示端口 `8790` 被占用

说明 tsov 已经在运行（或别的程序占了这个端口）。可以：

```bash
TSOV_PORT=8791 bash scripts/start_web.sh
```

或者先关掉之前开着的 tsov 终端窗口。

### Q4：网页打开了，但是点播放没声音

按顺序检查：

1. **系统音量与输出设备**：点击屏幕右上角音量图标，确认输出不是静音，选的是你正在用的耳机/音箱。
2. **首次启动宿主需要 1~2 秒**：再点一次播放。
3. **确认宿主二进制存在**：
   ```bash
   ls -l native/tsov-host/build/bin/tsov-host
   ```
   没有就重新跑 `bash scripts/setup_macos.sh`。
4. **确认音色库存在**：
   ```bash
   ls -lh vendor/soundfonts/FluidR3_GM.sf2
   ```
5. **确认 FluidSynth 库存在**：
   ```bash
   brew list --versions fluid-synth
   ```

### Q5：设置里的「音频输出 / WASAPI 独占」不见了

这是正常的。macOS 用的是 **CoreAudio**，没有 Windows 的 WASAPI 独占模式，所以设置菜单会自动隐藏「输出模式」这一行，直接使用系统默认输出设备。Windows 上仍然和以前一样显示。

### Q6：`brew install fluid-synth` 很慢或者失败

Homebrew 有时会从源码编译依赖，耐心等完即可；如果卡住可以 `Ctrl + C` 后再执行一次（Homebrew 会接着装）。也可以先用国内镜像（例如设置 `HOMEBREW_API_DOMAIN` / `HOMEBREW_BOTTLE_DOMAIN`），再重试。

### Q7：录音没有声音 / 麦克风权限

macOS 会弹窗询问是否允许「终端（Terminal / iTerm）」使用麦克风，点「允许」。如果之前点过拒绝，到：

**系统设置 → 隐私与安全性 → 麦克风**，把终端 App 打开。

### Q8：我想彻底重来一次

删除这几样再重新运行 `bash scripts/setup_macos.sh` 即可（不会影响你的工程文件 `output/`）：

```bash
rm -rf tsov/.venv native/tsov-host/build
```

### Q9：我用的是 Windows / 想装回 Windows 便携版

Windows 用法见仓库根目录 `README.zh-CN.md`，或者直接用原来的便携包；本次 macOS 改造没有动 Windows 的逻辑。

### Q10：网页/命令行里显示的中文路径乱码或宿主找不到工程

本教程默认把项目放在你的个人目录下（例如 `~/Desktop/开发项目/personal/tv-music`）。macOS 原生宿主按 UTF-8 读取参数，中文路径可以正常使用；如果遇到问题，先把工程移到纯英文路径下排除干扰。

---

## 五、日常使用速查

| 想做什么 | 怎么做 |
|---|---|
| 启动工作台 | 双击 `启动tsov.command`，或 `bash scripts/start_web.sh` |
| 停止工作台 | 在运行它的终端窗口按 `Ctrl + C`，或关闭终端窗口 |
| 换端口 | `TSOV_PORT=8791 bash scripts/start_web.sh` |
| 不自动打开浏览器 | `TSOV_NO_BROWSER=1 bash scripts/start_web.sh` |
| 工程文件在哪 | 仓库里的 `output/<工程名>/score.json` |
| 重新检查环境 | `bash scripts/setup_macos.sh`（可反复执行） |
| 验证原生宿主 | `./native/tsov-host/build/bin/tsov-host --selftest --device null` |
| 离线渲染一个工程 | `tsov/.venv/bin/tsov render <score.json> -o out.wav` |
| 用 MCP 给 Agent 接 | 工作目录设为仓库根目录，命令用 `tsov/.venv/bin/python -m tsov.cli mcp`（需要写入时加 `--allow-write`） |
| 扫描已装 VST3 插件 | `./native/tsov-host/build/bin/tsov-host --scan-vst3`（扫描 `~/Library/Audio/Plug-Ins/VST3`、`/Library/Audio/Plug-Ins/VST3` 及 `TSOV_VST3_PATH` 里的目录） |
| 测试某个 VST3 插件 | `./native/tsov-host/build/bin/tsov-host --plugin-test <插件.vst3>` |
| 试听某个 VST3 插件 | `./native/tsov-host/build/bin/tsov-host --plugin-live <插件.vst3> --device null` |
| 打 macOS 一键包 | `tsov/.venv/bin/python scripts/make_bundle.py --platform macos`（产物在 `work/verify/v03-bundle/tsov-v<版本>-macos-<架构>.zip`） |

---

## 六、进阶：装一个免费的 VST3 插件（以 Dexed 为例）

1. 到 Dexed 的发布页（<https://github.com/asb2m10/dexed/releases>）下载 `Dexed-<版本>-macOS.zip`，解压。
2. 把里面的 `Dexed.vst3` 整个文件夹拷到 `~/Library/Audio/Plug-Ins/VST3/`（也可以放在仓库的 `vendor/vst3/`）。
3. 去掉浏览器下载带来的隔离属性（否则系统会拦截未签名/临时签名的插件）：

   ```bash
   xattr -dr com.apple.quarantine ~/Library/Audio/Plug-Ins/VST3/Dexed.vst3
   ```

4. 自测（三条命令都应输出 `ok`）：

   ```bash
   H=./native/tsov-host/build/bin/tsov-host
   $H --scan-vst3                                   # 应能看到 vst3_count=1、plugin=Dexed
   $H --plugin-test ~/Library/Audio/Plug-Ins/VST3/Dexed.vst3   # 末尾 plugin_test=ok
   $H --plugin-live ~/Library/Audio/Plug-Ins/VST3/Dexed.vst3 --device null   # 末尾 run=ok
   ```

5. 在工作台里用：新建或打开一个工程，把某条轨道的 `instrument` 改成
   `"backend": "vst3", "program": "vst3:~/Library/Audio/Plug-Ins/VST3/Dexed.vst3"`（`vst3:` 后面写绝对路径或相对仓库根目录的路径），
   然后点播放即可。没有装 VST3 插件时，其它功能（GM 音色、导入导出、编辑）不受影响。

小提示：`tsov-host --scan-vst3` 默认扫描的是系统 VST3 目录；想让它额外扫描仓库里的 `vendor/vst3`，运行前加
`TSOV_VST3_PATH="$PWD/vendor/vst3"`。插件由独立子进程加载（崩溃不会带崩服务），首次加载需要 1 秒左右。

---

## 七、进阶：打一个 macOS 一键开箱包（可选）

已经在本机跑通后，可以把「源码 + 自带 Python 运行时 + 最小依赖 + GM 音色库 + 原生宿主」打成一个 zip 发给别的 Mac：

```bash
bash scripts/setup_macos.sh                         # 确保宿主已编译、音色库已下载
tsov/.venv/bin/python scripts/make_bundle.py --platform macos   # 全流程：stage → 门禁 → 包内自检 → 压缩
```

- 产物：`work/verify/v03-bundle/tsov-v<版本>-macos-<架构>.zip`（当前约 250 MB），解压后双击 `启动tsov.command` 即可。
- 包内自检会自动运行一遍 `bootstrap.py check`（宿主自检、tsov 导入、Web 壳、dawdreamer、FluidSynth、音色库、ffmpeg）。
- 目标机仍然需要 `brew install fluid-synth ffmpeg`（这两个库不随包分发）；Python 运行时与音色库已经自带。
- 只出 stage 不压缩：加 `--skip-zip`；Windows 包仍用原来的无参命令行（`python scripts/make_bundle.py`），原逻辑未变。

---

## 八、给想深入了解的人：这次改了哪里

改造清单、设计原则和已知限制写在 [`docs/macos-port-plan.md`](macos-port-plan.md)。

核心思路：把所有「只有 Windows 才成立」的地方集中成平台开关（`tsov/env.py`），Windows 原路径原样保留；原生宿主补上 macOS 的 FluidSynth 动态加载和消息循环，其余核心代码（乐谱、编辑事务、混音、导出）一行未动。

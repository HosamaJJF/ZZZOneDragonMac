# ZZZOneDragonMac

为 [ZenlessZoneZero-OneDragon](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon) 提供 macOS（Apple Silicon + PlayCover）适配，采用 **外置运行时适配层（不改动上游仓库）+ PlayCover 进程内手柄与窗口对齐插件** 方案。

> ⚠️ 插件会向 PlayCover 运行的《绝区零》进程加载自定义 `.dylib`（提供虚拟 `GCController` 手柄输入与动态分辨率窗口精确对齐）。如介意注入带来的账号风险，请勿使用本项目。

## 架构概览

1. **纯净上游 + 外置适配层 (`src/zzz_mac/`)**
   - 上游 `ZenlessZoneZero-OneDragon` 完整存放在 `upstream/` 中，不修改其任何磁盘文件，保留原版 PySide6 界面与自带的 Git 一键更新能力。
   - 启动时在内存中挂载 Windows 模块桩（`win32_shims.py`）与控制器替换（`patches.py`），将控制层切换为 `ZPlayCoverController`。
2. **PlayCover 进程内插件 (`plugin/src/` + `third_party/unideskinput/` → `build/libZZZPlayCoverBridge.dylib`)**
   - **PC 键鼠 UI 与后台原生键鼠输入（基于 MIT 协议的 [UnideskInput](https://github.com/viatearz/UnideskInput)）**：解锁 iOS 版《绝区零》内置的「键鼠」PC UI 与键位设置，向 Unity New Input System（`Mouse` / `Keyboard` `StateEvent`）、Legacy `Input` 与 `MouseToTouch` 直接注入后台鼠标移动、点击（含大世界 `LeftAlt` 解锁光标）、拖拽、滚轮、相对转向与键盘按键；运行期间与停止后不锁定玩家物理键鼠，随时可手动介入，任务暂停/结束自动松开所有注入按键。
   - **虚拟手柄按需接入**：保留 Apple `GameController.framework`（`GCController` / `GCExtendedGamepad`）虚拟 Xbox / DS4 控制器能力，默认待机不抢占 PC 键鼠模式，仅在 `input_mode: hybrid` 或主动探测时按需接入。
   - **动态分辨率窗口精确对齐**：针对《绝区零》新版适配动态窗口（`SceneDelegate` / `UIRequiresFullScreen=false`）导致 PlayCover 固定分辨率画面与窗口大小不一致的问题——在 PlayCover 中保持**可调整大小（16:9）**，由插件直接调用宿主 `NSWindow` 的 `setContentSize:` 与 `setContentAspectRatio:`，按当前显示器 `backingScaleFactor` 精确把内容区对齐到 `1920×1080` 物理像素（并支持锁定/解锁尺寸防止误拖）。
3. **画面读取、按进程音频捕获与启停管理**
   - **画面与退出 (`src/zzz_mac/maatools.py`, `src/zzz_mac/game_lifecycle.py`)**：接入带 `MaaTools` 的社区版 [PlayCover](https://github.com/hguandl/PlayCover/releases)，通过 `SCRN` 获取 1920×1080 RGB 图像，自动拉起 PlayCover 绝区零并等待 MaaTools 与 PC 键鼠插件就绪，关闭游戏采用 `MaaTools TERM → SIGTERM → SIGKILL` 分级优雅退出并清理残留描述符。
   - **战斗声音闪避 (`plugin/audio/` → `build/libZZZAudioTap.dylib`)**：基于 macOS 14.2+ CoreAudio Process Tap 按绝区零进程 PID 捕获游戏音频并重采样至 32kHz，无缝对接上游声音闪避模块。
4. **无头运行、macOS 定时调度与 `.app` 就绪分层 (`src/zzz_mac/headless.py`, `scheduler.py`, `paths.py`)**
   - 支持兼容原版启动器参数的无头一条龙运行（`run-onedragon` / `-o --close-game --sleep`），内置单实例互斥锁与 `caffeinate` 防空闲睡眠。
   - 内置 macOS `launchd` 用户级定时任务管理（`zzz-mac schedule` 与 GUI「一条龙运行 → 定时每日运行（macOS）」）。
   - 已将只读原生库/启动器与可写数据目录解耦（源码模式使用仓库目录，`.app` 打包模式自动落盘至 `~/Library/Application Support/ZZZOneDragonMac`，支持 `ZZZ_MAC_DATA_DIR` 覆盖，确保后续覆盖更新 `.app` 即可更新启动器且不丢失配置与上游仓库）。

## 快速开始

### 1. 环境准备

需要 Apple Silicon Mac、Xcode（含 macOS SDK）、CMake、Ninja、uv 与带 `MaaTools` 的社区版 PlayCover。

```bash
# 同步 Python 运行环境（macOS arm64）
uv sync --group dev

# 拉取纯净上游仓库到 upstream/
uv run zzz-mac sync-upstream

# 编译 PlayCover 游戏插件
cmake -S . -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo
cmake --build build
ctest --test-dir build --output-on-failure
```

编译产物位于 `build/libZZZPlayCoverBridge.dylib`。

### 2. PlayCover 配置建议（解决新版动态分辨率问题）

1. 完全退出《绝区零》，在社区版 PlayCover 中打开绝区零 **设置**：
   - **画面 / 分辨率**：选择 **可调整大小（Resizable）**，比例选择 **16:9**（避免固定分辨率导致画面比窗口大或小）。
   - **杂项**：开启 **MaaTools**（记下端口，默认如 `1717`），并运行 `uv run zzz-mac install-plugin`（或在 PlayCover 杂项中手动添加 `build/libZZZPlayCoverBridge.dylib` 为自定义插件）。
   - **键位映射**：建议关闭“启用键盘映射布局”，避免拦截输入。
2. 启动游戏，进入游戏内 **设置 → 输入**，将 UI 布局切换为 **键鼠**（由插件自动解锁，与上游 PC 一条龙模板 100% 一致；如之前切到了手柄，请先用手柄进设置改回「键鼠」）。

### 3. 诊断、窗口对齐与启动

```bash
# 检查 PlayCover、插件（含 PC 键鼠就绪状态）、MaaTools 与上游仓库状态
uv run zzz-mac doctor

# 检查上游依赖策略、module_manifest 导入与 1A 猴补丁契约是否兼容（支持 --verbose / --json / --strict）
uv run zzz-mac check-upstream

# 一键将可调整大小的绝区零窗口内容区精确对齐到 1920×1080 物理像素并锁定 16:9
uv run zzz-mac align-window --width 1920 --height 1080 --lock-size

# 抓取一帧并测试 MaaTools 延迟与分辨率
uv run zzz-mac poc-capture

# 测试后台 PC 键鼠模式状态与点击/按键（例如在菜单页后台点击「邮件」）
uv run zzz-mac probe-desktop --click 554 975

# 测试虚拟手柄插件状态与测试按键
uv run zzz-mac probe-gamepad

# 启动完整绝区零一条龙 PySide6 界面（接入 PlayCover 控制器，按上游「自动更新」配置同步代码；加 --no-auto-update 可跳过本次启动更新）
uv run zzz-mac launch

# 启动 / 优雅关闭 PlayCover 绝区零
uv run zzz-mac start-game --wait
uv run zzz-mac close-game

# 探测单进程 CoreAudio 音频捕获（战斗声音闪避用）
uv run zzz-mac probe-audio --duration 2.0
```

### 4. 无头运行与每日定时执行（macOS `launchd`）

支持类似 Windows 原版启动器的无头命令行参数，同时提供原生 macOS `launchd` 定时任务管理（也可以直接在 GUI 的「一条龙运行 → 定时每日运行（macOS）」卡片中可视化配置）：

```bash
# 无头执行一次一条龙日常，结束后关闭游戏（也兼容原版 `-o -c -i 1,2 --sleep` 写法）
uv run zzz-mac run-onedragon --close-game
uv run zzz-mac -o -c --instance 1,2 --sleep

# 设置每天 05:00 自动无头执行日常并在完成后关闭游戏
uv run zzz-mac schedule set --time 05:00 --close-game

# 支持多个时间点与指定星期（如每周一、三、五 05:00 和 20:00，完成后关闭游戏并睡眠）
uv run zzz-mac schedule set --time 05:00 --time 20:00 --weekday 周一,周三,周五 --close-game --sleep

# 查看定时任务状态与日志路径 / 立即试跑一次 / 移除定时任务
uv run zzz-mac schedule status
uv run zzz-mac schedule run-now
uv run zzz-mac schedule remove

# 定时运行时默认会后台打开系统默认终端（如 iTerm2/Terminal，不抢焦点）查看实时日志；
# 终端内支持按 s/Ctrl+C 优雅停止（不关游戏/不睡眠）、按 p 暂停/继续、按 k 强制结束；
# 如需纯静默运行可加 `--no-show-terminal`。也可随时手动查看日志或停止后台任务：
uv run zzz-mac logs --terminal
uv run zzz-mac logs -f
uv run zzz-mac stop
```

> 提示：若 Mac 在计划时间处于睡眠状态，macOS `launchd` 会在唤醒后自动补跑；如需让 Mac 每天按时自动唤醒（接通电源时），可执行一次 `sudo pmset repeat wakeorpoweron MTWRFSU 04:58:00`。

### 5. 打包开箱即用 `.app` 与 `.dmg`

```bash
# 安装打包依赖（PyInstaller）
uv sync --group dev --group packaging

# 一键构建原生动态库 + 生成图标 + 打包 ZZZOneDragonMac.app + 签名冒烟 + 生成 DMG
uv run python packaging/build_app.py --dmg
```

构建产物位于：
- `dist/ZZZOneDragonMac.app`（独立 Apple Silicon 应用包，可直接拖入 `/Applications` 双击运行）
- `dist/libZZZPlayCoverBridge.dylib`（独立导出的 Mac Catalyst PlayCover 插件，便于手动在 PlayCover「自定义插件」中选择添加或单独发布）
- `dist/ZZZOneDragonMac-mac-<version>-arm64.dmg`（带 `/Applications` 快捷方式与 `libZZZPlayCoverBridge.dylib` 的安装镜像）

开箱即用说明：
- **首次启动自动配置**：双击 `ZZZOneDragonMac.app` 后会弹出启动准备窗口，自动使用内置 `pygit2` 拉取纯净上游仓库到 `~/Library/Application Support/ZZZOneDragonMac/upstream/`（无需安装 Python、uv、Xcode 或 git），并自动将包内 `libZZZPlayCoverBridge.dylib` 同步到 PlayCover `UserPlugins`。
- **更新 `.app` = 更新启动器**：后续发布新版 `.app` 时直接覆盖替换 `/Applications/ZZZOneDragonMac.app` 即可保留全部账号配置、运行记录、模型与上游仓库；新版启动时会自动检测并同步新版 PlayCover 桥接插件。
- **命令行与定时任务调用 `.app`**：可直接运行 `/Applications/ZZZOneDragonMac.app/Contents/MacOS/ZZZOneDragonMac -o -c`（兼容原版启动器参数），在 `.app` 中开启「定时每日运行（macOS）」也会自动注册指向 `.app` 自身可执行文件的 `launchd` 任务。

## 运行测试

```bash
# 原生插件 C++ / Catalyst 单元测试
ctest --test-dir build --output-on-failure

# Python 单元测试
uv run pytest
```

## 许可证（License）

本项目采用 **[GNU General Public License v3.0 (GPL-3.0)](LICENSE)** 开源协议，与上游 [ZenlessZoneZero-OneDragon](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon) 及核心 GUI 依赖 [PySide6-Fluent-Widgets](https://github.com/zhiyiYo/PyQt-Fluent-Widgets) 保持许可兼容。

第三方组件声明：
- `third_party/unideskinput/` 基于 [UnideskInput](https://github.com/viatearz/UnideskInput)，遵循 MIT 协议并保留原始许可声明（见 `third_party/unideskinput/LICENSE`）。
- 画面采集协议适配社区版 [PlayCover](https://github.com/hguandl/PlayCover) 的 `MaaTools` 接口。

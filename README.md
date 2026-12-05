# ZZZOneDragonMac

为 [ZenlessZoneZero-OneDragon](https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon) 提供 macOS（Apple Silicon + PlayCover）适配，采用 **外置运行时适配层（不改动上游仓库）+ PlayCover 进程内手柄与窗口对齐插件** 方案。

> ⚠️ 插件会向 PlayCover 运行的《绝区零》进程加载自定义 `.dylib`（提供虚拟 `GCController` 手柄输入与动态分辨率窗口精确对齐）。如介意注入带来的账号风险，请勿使用本项目。

## 架构概览

1. **纯净上游 + 外置适配层 (`src/zzz_mac/`)**
   - 上游 `ZenlessZoneZero-OneDragon` 完整存放在 `upstream/` 中，不修改其任何磁盘文件，保留原版 PySide6 界面与自带的 Git 一键更新能力。
   - 启动时在内存中挂载 Windows 模块桩（`win32_shims.py`）与控制器替换（`patches.py`），将控制层切换为 `ZPlayCoverController`。
2. **PlayCover 进程内插件 (`plugin/src/` → `build/libZZZPlayCoverBridge.dylib`)**
   - **虚拟手柄注入**：基于 Apple `GameController.framework`（`GCController` / `GCExtendedGamepad`）在进程内注册虚拟 Xbox / DS4 控制器并启用后台事件，通过本机 Token 鉴权 TCP 协议接收 Python 端发送的按键、扳机与双摇杆指令，断连自动释放全部按键。
   - **动态分辨率窗口精确对齐**：针对《绝区零》新版适配动态窗口（`SceneDelegate` / `UIRequiresFullScreen=false`）导致 PlayCover 固定分辨率画面与窗口大小不一致的问题——在 PlayCover 中保持**可调整大小（16:9）**，由插件直接调用宿主 `NSWindow` 的 `setContentSize:` 与 `setContentAspectRatio:`，按当前显示器 `backingScaleFactor` 精确把内容区对齐到 `1920×1080` 物理像素（并支持锁定/解锁尺寸防止误拖）。
3. **画面读取与后台触控 (`src/zzz_mac/maatools.py`)**
   - 接入带 `MaaTools` 的社区版 [PlayCover](https://github.com/hguandl/PlayCover/releases)：通过 `SCRN` 获取 RGBA 帧并转为上游所需的 RGB 1920×1080 图像，同时用 `TUCH` 发送后台精确坐标点击与拖拽，用 `TERM` 关闭游戏。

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
2. 启动游戏，进入游戏内 **设置 → 输入**，将 UI 布局切换为 **手柄**（插件就绪后会向游戏注册虚拟手柄）。

### 3. 诊断、窗口对齐与启动

```bash
# 检查 PlayCover、插件、MaaTools 与上游仓库状态
uv run zzz-mac doctor

# 一键将可调整大小的绝区零窗口内容区精确对齐到 1920×1080 物理像素并锁定 16:9
uv run zzz-mac align-window --width 1920 --height 1080 --lock-size

# 抓取一帧并测试 MaaTools 延迟与分辨率
uv run zzz-mac poc-capture

# 测试虚拟手柄插件状态与测试按键
uv run zzz-mac probe-gamepad

# 启动完整绝区零一条龙 PySide6 界面（接入 PlayCover 控制器）
uv run zzz-mac launch
```

## 运行测试

```bash
# 原生插件 C++ / Catalyst 单元测试
ctest --test-dir build --output-on-failure

# Python 单元测试
uv run pytest
```

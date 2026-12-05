from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from zzz_mac.bridge_client import BridgeClient
from zzz_mac.config import (
    PLAYCOVER_CONTAINER,
    MacBridgeConfig,
    playcover_app_path,
    read_playcover_settings,
)
from zzz_mac.maatools import MaaToolsClient
from zzz_mac.patches import apply_runtime_patches
from zzz_mac.upstream import ensure_upstream_cloned, inspect_upstream


def _cmd_sync_upstream(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    target = Path(args.dir).resolve() if args.dir else cfg.upstream_path
    path = ensure_upstream_cloned(target)
    st = inspect_upstream(path)
    print(f"上游仓库已就绪: {path} (HEAD={st.head_short}, clean={st.is_clean})")
    return 0


def _find_vtool() -> str | None:
    candidates = [
        "/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/vtool",
        "/Library/Developer/CommandLineTools/usr/bin/vtool",
        shutil.which("vtool") or "",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    try:
        res = subprocess.run(
            ["/usr/bin/xcrun", "--find", "vtool"],
            capture_output=True,
            text=True,
            check=True,
        )
        found = res.stdout.strip()
        if found and Path(found).is_file():
            return found
    except Exception:
        pass
    return None


def _parse_vtool_platform(vtool_output: str) -> str | None:
    for line in vtool_output.splitlines():
        stripped = line.strip()
        if stripped.startswith("platform "):
            return stripped.split(None, 1)[1].strip().upper()
    return None


def _inspect_macho_platform(dylib_path: Path) -> str | None:
    vtool = _find_vtool()
    if not vtool or not dylib_path.is_file():
        return None
    try:
        res = subprocess.run(
            [vtool, "-show-build", str(dylib_path)],
            capture_output=True,
            text=True,
            check=True,
        )
    except Exception:
        return None
    return _parse_vtool_platform(res.stdout)


def _ensure_maccatalyst_platform(dylib_path: Path) -> str | None:
    """确保插件 Mach-O 的 LC_BUILD_VERSION 平台为 MACCATALYST，避免 PlayCover dyld 拒载。"""
    platform = _inspect_macho_platform(dylib_path)
    if platform == "MACCATALYST":
        return platform

    vtool = _find_vtool()
    if not vtool:
        return platform

    subprocess.run(
        [
            vtool,
            "-set-build-version",
            "maccatalyst",
            "15.0",
            "18.0",
            "-replace",
            "-output",
            str(dylib_path),
            str(dylib_path),
        ],
        check=True,
    )
    return _inspect_macho_platform(dylib_path)


def _path_status(path: Path, *, expect_dir: bool = False) -> str:
    try:
        exists = path.is_dir() if expect_dir else path.is_file()
        return "OK" if exists else "MISSING"
    except PermissionError:
        return "NO_ACCESS"
    except OSError:
        return "ERROR"


def _cmd_doctor(_args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    print("=== ZZZOneDragonMac 环境自检 ===")
    print(
        f"配置文件: bundle_id={cfg.bundle_id}, input_mode={cfg.input_mode}, "
        f"maatools={cfg.maatools_address}, profile={cfg.gamepad_profile}"
    )

    app_path = playcover_app_path(cfg.bundle_id)
    app_status = _path_status(app_path, expect_dir=True)
    print(f"[{app_status}] PlayCover 绝区零: {app_path}")

    pc_settings = read_playcover_settings(cfg.bundle_id)
    if pc_settings:
        res = pc_settings.get("resolution")
        maa_on = pc_settings.get("maaTools")
        maa_port = pc_settings.get("maaToolsPort")
        keymap = pc_settings.get("keymapping")
        aspect = (
            pc_settings.get("resizableAspectRatioType"),
            pc_settings.get("resizableAspectRatioWidth"),
            pc_settings.get("resizableAspectRatioHeight"),
        )
        print(f"[INFO] PlayCover 设置: resolution={res} (6=可调整大小), aspect={aspect}, maaTools={maa_on} (port={maa_port}), keymapping={keymap}")
        if not maa_on:
            print("  -> 提示: 请在社区版 PlayCover 绝区零设置 → 杂项中开启 MaaTools")
        if res != 6:
            print("  -> 提示: 建议将 PlayCover 分辨率设为“可调整大小 (16:9)”，再用 `zzz-mac align-window` 精准对齐 1920×1080")
        if keymap:
            print("  -> 提示: 建议关闭 PlayCover 键盘映射，避免与插件/触控冲突")
    else:
        print("[WARN] 未读取到 PlayCover 应用设置 plist")

    dylib_status = _path_status(cfg.dylib_build_path, expect_dir=False)
    print(f"[{dylib_status}] 本地插件产物: {cfg.dylib_build_path}")

    from zzz_mac.macos_audio_capture import (
        get_audio_tap_dylib_path,
        is_process_audio_capture_supported,
    )

    audio_dylib = get_audio_tap_dylib_path()
    audio_status = _path_status(audio_dylib, expect_dir=False)
    audio_note = " (CoreAudio Process Tap 就绪)" if is_process_audio_capture_supported() else ""
    print(f"[{audio_status}] 进程音频捕获库: {audio_dylib}{audio_note}")

    user_plugin = (
        PLAYCOVER_CONTAINER
        / "PlayTools"
        / "UserPlugins"
        / cfg.bundle_id
        / "libZZZPlayCoverBridge.dylib"
    )
    plugin_status = _path_status(user_plugin, expect_dir=False)
    if plugin_status == "MISSING":
        plugin_status = "WARN"
    plugin_platform = _inspect_macho_platform(user_plugin) if plugin_status == "OK" else None
    platform_note = f" (platform={plugin_platform})" if plugin_platform else ""
    if plugin_platform and plugin_platform != "MACCATALYST":
        plugin_status = "WARN"
    print(f"[{plugin_status}] PlayCover 已安装插件: {user_plugin}{platform_note}")
    if plugin_platform and plugin_platform != "MACCATALYST":
        print("  -> 警告: 插件 Mach-O 平台不是 MACCATALYST，PlayCover 会拒绝加载，请重新运行 `zzz-mac install-plugin`")

    st = inspect_upstream(cfg.upstream_path)
    print(
        f"[{'OK' if st.exists and st.is_clean else 'WARN'}] 上游仓库: {cfg.upstream_path} "
        f"(git={st.is_git_repo}, head={st.head_short or 'N/A'}, clean={st.is_clean})"
    )

    try:
        bridge = BridgeClient(cfg.endpoint_path)
        info = bridge.connect()
        bridge.close()
        win = info.get("window", {})
        pad = info.get("gamepad", {})
        desk = info.get("desktop", {})
        pad_text = (
            f"{pad.get('profile')}({pad.get('vendor_name')})"
            if pad.get("attached")
            else "standby(on-demand)"
        )
        print(
            f"[OK] 插件在线: pid={info.get('pid')} v{info.get('version')} "
            f"desktop_ready={desk.get('ready')}({desk.get('state')}, "
            f"render={desk.get('render_width')}x{desk.get('render_height')}, "
            f"cursor_lock={desk.get('cursor_lock_state')}) "
            f"gamepad={pad_text} "
            f"window={win.get('ns_content_width')}x{win.get('ns_content_height')}pt "
            f"scale={win.get('backing_scale_factor')} -> {win.get('pixel_width')}x{win.get('pixel_height')}px"
        )
    except Exception as exc:
        print(f"[INFO] 插件未连接（游戏未运行或尚未加载插件）: {exc}")

    try:
        mt = MaaToolsClient(cfg.maatools_address, allowed_bundle_ids=(cfg.bundle_id,))
        mt.connect()
        print(f"[OK] MaaTools 在线: v{mt.protocol_version} bundle={mt.bundle_id} size={mt.width}x{mt.height}")
        mt.close()
    except Exception as exc:
        print(f"[INFO] MaaTools 未连接（游戏未运行或未开启 MaaTools）: {exc}")

    return 0


def _cmd_install_plugin(_args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    src = cfg.dylib_build_path
    if not src.is_file():
        print(f"未找到编译产物 {src}，请先执行 cmake 构建", file=sys.stderr)
        return 1

    store_dir = PLAYCOVER_CONTAINER / "PlayTools" / "UserPlugins" / cfg.bundle_id
    app_plugins_dir = playcover_app_path(cfg.bundle_id) / "Frameworks" / "UserPlugins"
    if not playcover_app_path(cfg.bundle_id).is_dir():
        print(f"未找到 PlayCover 绝区零应用目录: {playcover_app_path(cfg.bundle_id)}", file=sys.stderr)
        return 1

    for target_dir in (store_dir, app_plugins_dir):
        target_dir.mkdir(parents=True, exist_ok=True)
        dst = target_dir / src.name
        shutil.copy2(src, dst)
        platform = _ensure_maccatalyst_platform(dst)
        if platform and platform != "MACCATALYST":
            print(
                f"警告: {dst} 转换后 Mach-O 平台仍为 {platform}，PlayCover 可能无法加载",
                file=sys.stderr,
            )
        subprocess.run(
            ["/usr/bin/xattr", "-d", "com.apple.quarantine", str(dst)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(dst)], check=True)
        plat_text = f" [{platform}]" if platform else ""
        print(f"已安装并签名{plat_text}: {dst}")

    print("安装完成，请完全退出并重新启动 PlayCover 中的《绝区零》。")
    return 0


def _cmd_align_window(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    bridge = BridgeClient(cfg.endpoint_path)
    try:
        bridge.connect()
        resp = bridge.align_window(
            width=args.width,
            height=args.height,
            mode=args.mode,
            lock_aspect=not args.free_aspect,
            lock_size=args.lock_size,
        )
        print(json.dumps(resp, ensure_ascii=False, indent=2))
        return 0
    finally:
        bridge.close()


def _cmd_probe_gamepad(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    bridge = BridgeClient(cfg.endpoint_path)
    try:
        status = bridge.connect()
        if args.profile:
            bridge.set_profile(args.profile)
        if args.reconnect:
            bridge.reconnect_gamepad()
        if args.key:
            bridge.begin()
            bridge.set_key(args.key, True)
            time.sleep(args.duration)
            bridge.set_key(args.key, False)
            bridge.end()
        status = bridge.status()
        print(json.dumps(status, ensure_ascii=False, indent=2))
        return 0
    finally:
        bridge.close()


def _cmd_probe_desktop(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    bridge = BridgeClient(cfg.endpoint_path)
    try:
        status = bridge.connect()
        desk = status.get("desktop", {})
        print("PC 键鼠模式状态:", json.dumps(desk, ensure_ascii=False))
        if not desk.get("ready"):
            print("提示: PC 键鼠运行时尚未就绪，请等待游戏加载完成后重试。", file=sys.stderr)
            return 1
        bridge.begin()
        try:
            if args.click:
                x, y = args.click
                nx = x / 1920.0
                ny = y / 1080.0
                print(f"后台点击标准坐标 ({x}, {y}) -> norm=({nx:.4f}, {ny:.4f})")
                if args.alt:
                    bridge.set_desktop_key("left_alt", True)
                    time.sleep(0.15)
                bridge.mouse_move(nx, ny)
                time.sleep(0.02)
                bridge.mouse_button(0, True, nx=nx, ny=ny)
                time.sleep(max(0.03, args.duration))
                bridge.mouse_button(0, False, nx=nx, ny=ny)
                if args.alt:
                    bridge.set_desktop_key("left_alt", False)
            if args.key:
                print(f"后台发送按键: {args.key} (duration={args.duration}s)")
                bridge.set_desktop_key(args.key, True)
                time.sleep(max(0.03, args.duration))
                bridge.set_desktop_key(args.key, False)
            if args.scroll:
                print(f"后台发送滚轮: dy={args.scroll}")
                bridge.mouse_scroll(0.0, float(args.scroll))
        finally:
            bridge.end()
        return 0
    finally:
        bridge.close()


def _cmd_probe_audio(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    import numpy as np

    from zzz_mac.macos_audio_capture import (
        ProcessAudioCapture,
        ProcessAudioCaptureError,
        find_game_process_pid,
        is_process_audio_capture_supported,
    )

    if not is_process_audio_capture_supported():
        print("当前环境不支持 macOS CoreAudio Process Tap（需 macOS 14.2+ 并编译 libZZZAudioTap.dylib）", file=sys.stderr)
        return 1

    pid = args.pid if args.pid > 0 else None
    if pid is None:
        try:
            ep = BridgeClient(cfg.endpoint_path).read_endpoint()
            pid = int(ep.get("pid", 0)) or None
        except Exception:
            pid = None
    if pid is None:
        pid = find_game_process_pid()
    if pid is None:
        print("未找到运行中的绝区零进程，请先启动游戏或通过 --pid 指定目标 PID", file=sys.stderr)
        return 1

    print(f"尝试按进程捕获音频: pid={pid}, target={args.sample_rate}Hz/2ch, 时长={args.duration:.1f}s")
    try:
        with ProcessAudioCapture(pid, args.sample_rate, 2) as cap:
            print(f"CoreAudio Tap 已连接: source={cap.source_sample_rate}Hz/{cap.source_channels}ch")
            deadline = time.monotonic() + max(0.5, float(args.duration))
            total_frames = 0
            sum_sq = 0.0
            peak = 0.0
            while time.monotonic() < deadline:
                chunk = cap.read(timeout_ms=100)
                if chunk.shape[0] > 0:
                    mono = chunk.mean(axis=1, dtype=np.float64)
                    total_frames += int(mono.shape[0])
                    sum_sq += float(np.dot(mono, mono))
                    peak = max(peak, float(np.max(np.abs(mono))))
            rms = float(np.sqrt(sum_sq / total_frames)) if total_frames > 0 else 0.0
            print(f"采集完成: frames={total_frames}, rms={rms:.5f}, peak={peak:.5f}")
            if total_frames == 0 or peak < 1e-6:
                print(
                    "提示: 当前采集为静音。若游戏正有声音，请在 系统设置 → 隐私与安全性 → 录屏与系统录音 中为当前终端开启「仅系统音频录制」后重试。"
                )
            return 0
    except ProcessAudioCaptureError as exc:
        print(f"进程音频捕获失败: {exc}", file=sys.stderr)
        return 1


def _cmd_poc_capture(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    import cv2

    addr = args.address or cfg.maatools_address
    mt = MaaToolsClient(addr, allowed_bundle_ids=(cfg.bundle_id,))
    try:
        mt.connect()
        print(f"MaaTools 已连接: v{mt.protocol_version}, bundle={mt.bundle_id}, size={mt.width}x{mt.height}")
        latencies: list[float] = []
        last_img = None
        for _ in range(max(1, args.frames)):
            t0 = time.perf_counter()
            last_img = mt.screencap_rgb()
            latencies.append((time.perf_counter() - t0) * 1000.0)
        avg_ms = sum(latencies) / len(latencies)
        fps = 1000.0 / avg_ms if avg_ms > 0 else 0.0
        ratio = mt.width / mt.height if mt.height else 0.0
        print(
            f"抓图 {len(latencies)} 帧: 平均 {avg_ms:.1f} ms ({fps:.1f} FPS), "
            f"宽高比={ratio:.4f} (16:9={16/9:.4f})"
        )
        if args.save and last_img is not None:
            out_path = Path(args.save)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            cv2.imwrite(str(out_path), cv2.cvtColor(last_img, cv2.COLOR_RGB2BGR))
            print(f"已保存截图到: {out_path}")
        return 0
    finally:
        mt.close()


def _cmd_launch(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    if args.address:
        cfg.maatools_address = args.address
    apply_runtime_patches(cfg, include_gui=True)

    import traceback

    from one_dragon.base.config.custom_config import UILanguageEnum
    from one_dragon.utils import i18_utils
    from PySide6.QtCore import QLocale, Qt
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import FluentTranslator, Theme, setTheme
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.gui.app import AppWindow, CtxInitRunner, _init_error

    if _init_error is not None:
        print(_init_error, file=sys.stderr)
        return 1

    try:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication(sys.argv)
        app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)

        ctx = ZContext()
        if ctx.custom_config.ui_language == UILanguageEnum.AUTO.value.value:
            i18_utils.detect_and_set_default_language()
        else:
            i18_utils.update_default_lang(ctx.custom_config.ui_language)

        translator = None
        if i18_utils.get_default_lang() == "zh":
            translator = FluentTranslator(
                QLocale(QLocale.Language.Chinese, QLocale.Country.China)
            )
            app.installTranslator(translator)

        setTheme(Theme[ctx.custom_config.theme.upper()])

        window = AppWindow(ctx)
        window.show()
        window.activateWindow()

        init_runner = CtxInitRunner(ctx, window)
        init_runner.start()

        quit_code = app.exec()
        ctx.after_app_shutdown()
        return int(quit_code)
    except Exception:
        traceback.print_exc()
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zzz-mac",
        description="ZenlessZoneZero-OneDragon macOS (PlayCover) 启动与调试工具",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync-upstream", help="拉取或检查纯净上游仓库 upstream/")
    p_sync.add_argument("--dir", default="", help="指定上游仓库目录")

    sub.add_parser("doctor", help="检查 PlayCover、插件、MaaTools 与上游状态")
    sub.add_parser("install-plugin", help="将编译好的插件安装到 PlayCover 绝区零 UserPlugins 目录")

    p_align = sub.add_parser("align-window", help="在 PlayCover 可调整大小模式下精确对齐窗口分辨率")
    p_align.add_argument("--width", type=int, default=1920, help="目标宽度（默认 1920）")
    p_align.add_argument("--height", type=int, default=1080, help="目标高度（默认 1080）")
    p_align.add_argument("--mode", choices=["physical", "logical"], default="physical", help="physical=物理像素, logical=逻辑点")
    p_align.add_argument("--free-aspect", action="store_true", help="不锁定 16:9 宽高比")
    p_align.add_argument("--lock-size", action="store_true", help="对齐后锁定窗口尺寸防止误拖")

    p_pad = sub.add_parser("probe-gamepad", help="探测插件虚拟手柄并发送可选测试按键")
    p_pad.add_argument("--profile", choices=["xbox", "ds4"], default="", help="切换手柄类型")
    p_pad.add_argument("--reconnect", action="store_true", help="重新派发控制器连接通知")
    p_pad.add_argument("--key", default="", help="测试点按的键名，如 xbox_a")
    p_pad.add_argument("--duration", type=float, default=0.1, help="测试按键按住时长（秒）")

    p_desk = sub.add_parser("probe-desktop", help="探测插件 PC 键鼠模式并测试后台点击/按键/滚轮")
    p_desk.add_argument("--click", nargs=2, type=float, metavar=("X", "Y"), help="在 1920×1080 坐标后台点击左键")
    p_desk.add_argument("--alt", action="store_true", help="点击时按住 LeftAlt（大世界解锁光标）")
    p_desk.add_argument("--key", default="", help="后台测试点按的键名，如 esc / f / m")
    p_desk.add_argument("--scroll", type=float, default=0.0, help="后台测试滚轮 Y 增量（负值向下）")
    p_desk.add_argument("--duration", type=float, default=0.08, help="按键/点击按住时长（秒）")

    p_audio = sub.add_parser("probe-audio", help="探测 macOS CoreAudio 单进程音频捕获（声音闪避用）")
    p_audio.add_argument("--pid", type=int, default=0, help="指定进程 PID（默认自动定位绝区零）")
    p_audio.add_argument("--duration", type=float, default=2.0, help="采样测试时长（秒，默认 2.0）")
    p_audio.add_argument("--sample-rate", type=int, default=32000, help="目标采样率（默认 32000）")

    p_cap = sub.add_parser("poc-capture", help="测试 MaaTools 截图帧率、分辨率与可选保存")
    p_cap.add_argument("--address", default="", help="覆盖 MaaTools 地址，如 127.0.0.1:1717")
    p_cap.add_argument("--frames", type=int, default=5, help="连续抓图帧数")
    p_cap.add_argument("--save", default="", help="保存最后一帧截图路径")

    p_launch = sub.add_parser("launch", help="挂载 1A 运行时补丁并启动原版 PySide6 界面")
    p_launch.add_argument("--address", default="", help="覆盖 MaaTools 地址")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = MacBridgeConfig.load()

    dispatch = {
        "sync-upstream": _cmd_sync_upstream,
        "doctor": _cmd_doctor,
        "install-plugin": _cmd_install_plugin,
        "align-window": _cmd_align_window,
        "probe-gamepad": _cmd_probe_gamepad,
        "probe-desktop": _cmd_probe_desktop,
        "probe-audio": _cmd_probe_audio,
        "poc-capture": _cmd_poc_capture,
        "launch": _cmd_launch,
    }
    return dispatch[args.command](args, cfg)


if __name__ == "__main__":
    raise SystemExit(main())

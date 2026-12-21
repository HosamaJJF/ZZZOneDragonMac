from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
import time
from pathlib import Path

from zzz_mac import __version__
from zzz_mac.bridge_client import BridgeClient
from zzz_mac.config import (
    MacBridgeConfig,
    playcover_app_path,
    playcover_user_plugin_path,
    read_playcover_settings,
)
from zzz_mac.game_lifecycle import (
    close_playcover_game,
    launch_playcover_game,
    wait_game_ready,
)
from zzz_mac.headless import HeadlessRunOptions, run_onedragon_headless
from zzz_mac.headless_monitor import (
    get_latest_log_path,
    inspect_active_headless_run,
    launch_terminal_log_viewer,
    stop_active_headless_run,
)
from zzz_mac.maatools import MaaToolsClient
from zzz_mac.patches import apply_runtime_patches
from zzz_mac.paths import describe_runtime_layout, is_plugin_sync_needed
from zzz_mac.plugin_sync import (
    inspect_macho_platform as _inspect_macho_platform,
)
from zzz_mac.plugin_sync import (
    install_playcover_plugin,
)
from zzz_mac.plugin_sync import (
    parse_vtool_platform as _parse_vtool_platform,  # noqa: F401
)
from zzz_mac.scheduler import (
    SchedulerError,
    ScheduleSpec,
    build_launchd_plist,
    format_schedule_summary,
    get_launch_agent_status,
    install_launch_agent,
    kickstart_launch_agent,
    remove_launch_agent,
)
from zzz_mac.upstream import (
    ensure_upstream_cloned,
    inspect_upstream,
)


def _cmd_sync_upstream(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    target = Path(args.dir).resolve() if args.dir else cfg.upstream_path
    path = ensure_upstream_cloned(target)
    st = inspect_upstream(path)
    print(f"上游仓库已就绪: {path} (HEAD={st.head_short}, clean={st.is_clean})")
    return 0


def _cmd_check_upstream(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    from zzz_mac.paths import APP_NAME
    from zzz_mac.upstream_compat import run_upstream_compatibility_check

    if args.upstream_dir:
        upstream_dir = Path(args.upstream_dir).expanduser().resolve()
    elif (cfg.upstream_path / "pyproject.toml").is_file():
        upstream_dir = cfg.upstream_path
    else:
        fallback = Path.home() / "Library" / "Application Support" / APP_NAME / "upstream"
        upstream_dir = fallback if (fallback / "pyproject.toml").is_file() else cfg.upstream_path

    report = run_upstream_compatibility_check(
        upstream_dir,
        skip_contracts=bool(args.skip_contracts),
        allow_network=bool(args.allow_network),
    )
    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.format_text(verbose=bool(args.verbose)))
    return report.exit_code(strict=bool(args.strict))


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
    layout = describe_runtime_layout()
    print(
        f"运行模式: mode={layout['mode']}, version=mac-{__version__}, "
        f"data_dir={layout['data_dir']}, logs_dir={layout['logs_dir']}"
    )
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

    user_plugin = playcover_user_plugin_path(cfg.bundle_id)
    plugin_status = _path_status(user_plugin, expect_dir=False)
    if plugin_status == "MISSING":
        plugin_status = "WARN"
    plugin_platform = _inspect_macho_platform(user_plugin) if plugin_status == "OK" else None
    platform_note = f" (platform={plugin_platform})" if plugin_platform else ""
    if plugin_platform and plugin_platform != "MACCATALYST":
        plugin_status = "WARN"
    needs_sync = (
        plugin_status == "OK"
        and dylib_status == "OK"
        and is_plugin_sync_needed(cfg.dylib_build_path, user_plugin)
    )
    if needs_sync:
        plugin_status = "WARN"
    print(f"[{plugin_status}] PlayCover 已安装插件: {user_plugin}{platform_note}")
    if plugin_platform and plugin_platform != "MACCATALYST":
        print("  -> 警告: 插件 Mach-O 平台不是 MACCATALYST，PlayCover 会拒绝加载，请重新运行 `zzz-mac install-plugin`")
    if needs_sync:
        print("  -> 提示: 本地插件产物已更新，与 PlayCover 已安装副本不一致，请运行 `zzz-mac install-plugin` 同步")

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

    sched = get_launch_agent_status()
    if sched.installed and sched.spec is not None:
        state_note = f"loaded={sched.loaded}"
        if sched.state:
            state_note += f", state={sched.state}"
        print(f"[OK] 定时每日运行: {format_schedule_summary(sched.spec)} ({state_note})")
    else:
        print("[INFO] 定时每日运行: 未启用（可用 `zzz-mac schedule set --time 05:00` 开启）")

    return 0


def _cmd_install_plugin(_args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    res = install_playcover_plugin(cfg)
    if res.status != "synced":
        print(res.message, file=sys.stderr)
        return 1
    for dst in res.installed_paths:
        plat = _inspect_macho_platform(dst)
        plat_text = f" [{plat}]" if plat else ""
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


def _cmd_start_game(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    if args.address:
        cfg.maatools_address = args.address
    res = launch_playcover_game(cfg, background=bool(args.background))
    if not res.ok:
        print(res.message, file=sys.stderr)
        return 1
    print(res.message)
    if args.wait:
        ok, msg = wait_game_ready(
            cfg,
            timeout=float(args.timeout),
            align_window=None if not args.no_align else False,
        )
        print(msg)
        return 0 if ok else 1
    return 0


def _cmd_close_game(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    if args.address:
        cfg.maatools_address = args.address
    res = close_playcover_game(cfg, timeout=float(args.timeout))
    print(res.message)
    return 0 if res.closed else 1


def _cmd_run_onedragon(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    if args.show_terminal is None:
        # 兼容未显式写参数的历史 launchd plist：非交互后台启动时默认开启默认终端日志窗
        show_terminal = not sys.stderr.isatty()
    else:
        show_terminal = bool(args.show_terminal)
    options = HeadlessRunOptions(
        instance=args.instance or "",
        close_game=bool(args.close_game),
        shutdown=args.shutdown,
        hibernate=bool(args.hibernate),
        sleep=bool(args.sleep),
        address=args.address or "",
        use_lock=not bool(args.no_lock),
        keep_awake=not bool(args.no_keep_awake),
        auto_update=not bool(args.no_auto_update),
        init_timeout=int(args.init_timeout),
        show_terminal=show_terminal,
        terminal_background=not bool(args.foreground_terminal),
        heartbeat_seconds=float(args.heartbeat),
    )
    return run_onedragon_headless(options, cfg=cfg)


def _cmd_stop(args: argparse.Namespace, _cfg: MacBridgeConfig) -> int:
    res = stop_active_headless_run(
        force=bool(args.force),
        timeout=float(args.timeout),
    )
    print(res.message)
    if not res.was_running:
        return 0
    return 0 if res.stopped else 1


def _cmd_logs(args: argparse.Namespace, _cfg: MacBridgeConfig) -> int:
    active = inspect_active_headless_run()
    log_path = active.log_path if active.log_path.is_file() else get_latest_log_path()

    if args.terminal:
        opened = launch_terminal_log_viewer(
            target_pid=active.pid if active.running else None,
            background=bool(args.background),
            log_path=log_path,
        )
        if opened is None:
            print("未能打开默认终端日志窗口。", file=sys.stderr)
            return 1
        print(f"已通过系统默认终端打开实时日志: {opened}")
        return 0

    if not log_path.is_file():
        print(f"尚未生成无头运行日志: {log_path}")
        return 0

    lines_count = max(1, int(args.lines))
    content_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    for line in content_lines[-lines_count:]:
        print(line)

    if not args.follow:
        return 0

    try:
        with log_path.open("r", encoding="utf-8", errors="replace") as fp:
            fp.seek(0, os.SEEK_END)
            while True:
                chunk = fp.readline()
                if chunk:
                    print(chunk, end="", flush=True)
                else:
                    time.sleep(0.25)
    except KeyboardInterrupt:
        return 0


def _cmd_schedule(args: argparse.Namespace, _cfg: MacBridgeConfig) -> int:
    action = args.schedule_action
    try:
        if action == "set":
            times = args.time or ["05:00"]
            spec = ScheduleSpec(
                times=times,
                weekdays=args.weekday or [],
                instance=args.instance or "",
                close_game=bool(args.close_game),
                sleep=bool(args.sleep),
                hibernate=bool(args.hibernate),
                shutdown=args.shutdown,
                address=args.address or "",
                show_terminal=bool(args.show_terminal),
            ).normalized()
            if args.dry_run:
                plist_data = build_launchd_plist(spec)
                print(json.dumps(plist_data, ensure_ascii=False, indent=2))
                return 0
            plist_path = install_launch_agent(spec)
            print(f"已启用 macOS 定时任务: {format_schedule_summary(spec)}")
            print(f"LaunchAgent 配置: {plist_path}")
            print("提示: 若 Mac 在计划时间处于睡眠，launchd 会在唤醒后自动补跑；如需定时唤醒可配置 `sudo pmset repeat wakeorpoweron MTWRFSU HH:MM:00`。")
            return 0

        if action == "status":
            st = get_launch_agent_status()
            active = inspect_active_headless_run()
            if not st.installed:
                print(f"未启用定时任务（未找到 {st.plist_path}）")
                if active.running:
                    print(f"当前后台任务: 运行中 (PID={active.pid}, 状态={active.status}, 日志={active.log_path})")
                return 0
            summary = format_schedule_summary(st.spec) if st.spec is not None else "配置解析失败"
            print(f"计划时间: {summary}")
            print(f"配置文件: {st.plist_path}")
            print(f"launchd 状态: loaded={st.loaded}, state={st.state or 'N/A'}, runs={st.runs}, last_exit={st.last_exit_code}")
            if active.running:
                print(f"当前后台任务: 运行中 (PID={active.pid}, 状态={active.status}, 启动={active.started_at or 'N/A'})")
            else:
                print(f"当前后台任务: 空闲（最近状态={active.status}）")
            if st.program_arguments:
                print(f"启动命令: {' '.join(st.program_arguments)}")
            print(f"实时日志: {get_latest_log_path()}")
            if st.stdout_log:
                print(f"标准日志: {st.stdout_log}")
            if st.stderr_log:
                print(f"错误日志: {st.stderr_log}")
            return 0

        if action == "run-now":
            kickstart_launch_agent()
            print("已向 macOS launchd 发送立即执行请求，请查看定时日志确认运行进度。")
            return 0

        if action == "remove":
            existed = remove_launch_agent()
            if existed:
                print("已停用并删除 macOS 定时任务。")
            else:
                print("定时任务当前未启用，无需移除。")
            return 0
    except (ValueError, SchedulerError) as exc:
        print(f"定时任务操作失败: {exc}", file=sys.stderr)
        return 1
    return 1


def _cmd_launch(args: argparse.Namespace, cfg: MacBridgeConfig) -> int:
    if args.address:
        cfg.maatools_address = args.address

    import traceback

    from PySide6.QtCore import QLocale, Qt, QThread
    from PySide6.QtWidgets import QApplication
    from qfluentwidgets import FluentTranslator, Theme, setTheme

    from zzz_mac.bootstrap_ui import run_gui_startup_bootstrap

    try:
        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication(sys.argv)
        app.setAttribute(Qt.ApplicationAttribute.AA_DontCreateNativeWidgetSiblings)

        translator = FluentTranslator(
            QLocale(QLocale.Language.Chinese, QLocale.Country.China)
        )
        app.installTranslator(translator)

        outcome = run_gui_startup_bootstrap(
            cfg,
            skip_auto_update=bool(args.no_auto_update),
        )
        if not outcome.proceed:
            return 1
        if outcome.sync_result.status != "skipped":
            print(f"[代码自动更新] {outcome.sync_result.message}")
        if outcome.plugin_result.updated:
            print(f"[桥接插件同步] {outcome.plugin_result.message}")

        apply_runtime_patches(cfg, include_gui=True)

        from one_dragon.base.config.custom_config import UILanguageEnum
        from one_dragon.utils import i18_utils
        from zzz_od.context.zzz_context import ZContext
        from zzz_od.gui.app import AppWindow, CtxInitRunner, _init_error

        if _init_error is not None:
            print(_init_error, file=sys.stderr)
            return 1

        ctx = ZContext()
        if ctx.custom_config.ui_language == UILanguageEnum.AUTO.value.value:
            i18_utils.detect_and_set_default_language()
        else:
            i18_utils.update_default_lang(ctx.custom_config.ui_language)

        if i18_utils.get_default_lang() != "zh":
            app.removeTranslator(translator)

        setTheme(Theme[ctx.custom_config.theme.upper()])

        window = AppWindow(ctx)
        window.show()
        window.activateWindow()

        def _shutdown_window_threads() -> None:
            launch_timer = getattr(window, "_launch_timer", None)
            if launch_timer is not None:
                with contextlib.suppress(Exception):
                    launch_timer.stop()
            threads = list(window.findChildren(QThread))
            ver_runner = getattr(window, "_check_version_runner", None)
            if isinstance(ver_runner, QThread) and ver_runner not in threads:
                threads.append(ver_runner)
            for thread in threads:
                if hasattr(thread, "stop"):
                    with contextlib.suppress(Exception):
                        thread.stop()
                thread.requestInterruption()
                thread.quit()
                thread.wait(5000)

        if os.environ.get("ZZZ_MAC_GUI_SMOKE_EXIT") == "1":
            from zzz_mac.paths import is_frozen_app

            if is_frozen_app():
                from one_dragon.envs import git_service as od_git_service
                from one_dragon.envs.runtime_compatibility import load_runtime_manifest
                from one_dragon.mys import mys_signing

                local_manifest = load_runtime_manifest()
                if not local_manifest:
                    raise RuntimeError("冻结 .app 未加载到 _MEIPASS/module_manifest.py")
                up_manifest = cfg.upstream_path / "deploy" / "module_manifest.py"
                if up_manifest.is_file() and not od_git_service.check_manifest_compatible(
                    local_manifest,
                    up_manifest.read_bytes(),
                ):
                    raise RuntimeError("冻结 .app 与当前上游 deploy/module_manifest.py 不兼容")
                if not od_git_service.check_manifest_compatible(
                    local_manifest,
                    b"import win32api\nimport vgamepad\nfrom ctypes import wintypes\n",
                ):
                    raise RuntimeError("冻结 .app 误拦截了 Windows 专属导入")
                if od_git_service.check_manifest_compatible(
                    local_manifest,
                    b"import _zzz_mac_nonexistent_pkg_smoke_test\n",
                ):
                    raise RuntimeError("冻结 .app 未拦截缺失的新增依赖")
                if not mys_signing.rsa_encrypt("smoke"):
                    raise RuntimeError("冻结 .app 中 cryptography RSA 加密冒烟失败")

            ctx.init_controller()
            app.processEvents()
            window.close()
            _shutdown_window_threads()
            window.deleteLater()
            ctx.after_app_shutdown()
            app.processEvents()
            return 0

        init_runner = CtxInitRunner(ctx, window)
        init_runner.start()

        quit_code = app.exec()
        if init_runner.isRunning():
            init_runner.quit()
            init_runner.wait(5000)
        _shutdown_window_threads()
        if ctx.controller is None:
            ctx.init_controller()
        ctx.after_app_shutdown()
        return int(quit_code)
    except Exception:
        traceback.print_exc()
        return 1


def _add_onedragon_run_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("-i", "--instance", default="", help="指定运行的账号实例，多个用英文逗号分隔，如 1,2")
    parser.add_argument("-c", "--close-game", action="store_true", help="运行结束后关闭游戏")
    power_group = parser.add_mutually_exclusive_group()
    power_group.add_argument(
        "-s",
        "--shutdown",
        type=int,
        nargs="?",
        const=60,
        default=None,
        help="运行结束后关机（macOS 需授权，默认 60 秒）",
    )
    power_group.add_argument("--hibernate", action="store_true", help="运行结束后休眠（macOS 等同睡眠）")
    power_group.add_argument("--sleep", action="store_true", help="运行结束后让 Mac 进入睡眠")
    parser.add_argument("--address", default="", help="覆盖 MaaTools 地址，如 127.0.0.1:1717")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zzz-mac",
        description="ZenlessZoneZero-OneDragon macOS (PlayCover) 启动与调试工具",
    )
    parser.add_argument("-v", "--version", action="store_true", help="显示当前 macOS 启动器版本")
    sub = parser.add_subparsers(dest="command")

    p_sync = sub.add_parser("sync-upstream", help="拉取或检查纯净上游仓库 upstream/")
    p_sync.add_argument("--dir", default="", help="指定上游仓库目录")

    p_check = sub.add_parser(
        "check-upstream",
        help="检查上游依赖策略、module_manifest 导入与 1A 补丁契约兼容性",
    )
    p_check.add_argument("--upstream-dir", default="", help="指定上游仓库目录（默认自动定位）")
    p_check.add_argument("--json", action="store_true", help="以 JSON 格式输出检查报告")
    p_check.add_argument("--verbose", action="store_true", help="输出包含通过项的详细报告")
    p_check.add_argument("--strict", action="store_true", help="存在告警（warn）时也返回非零退出码")
    p_check.add_argument("--skip-contracts", action="store_true", help="仅检查依赖与模块清单，跳过上游源码契约导入")
    p_check.add_argument("--allow-network", action="store_true", help="浅克隆缺少基线提交时允许调用 GitHub Compare API 检查敏感文件变更")

    sub.add_parser("doctor", help="检查 PlayCover、插件、MaaTools、定时任务与上游状态")
    sub.add_parser("install-plugin", help="将编译好的插件安装到 PlayCover 绝区零 UserPlugins 目录")

    p_start = sub.add_parser("start-game", help="通过 PlayCover 启动绝区零（可选等待窗口与插件就绪）")
    p_start.add_argument("--background", action="store_true", help="使用 `open -g` 后台启动，不抢前台焦点")
    p_start.add_argument("--wait", action="store_true", help="等待 MaaTools 与 PC 键鼠插件就绪")
    p_start.add_argument("--timeout", type=float, default=90.0, help="等待就绪超时时间（秒，默认 90）")
    p_start.add_argument("--no-align", action="store_true", help="等待就绪时跳过自动对齐 1920×1080")
    p_start.add_argument("--address", default="", help="覆盖 MaaTools 地址")

    p_close = sub.add_parser("close-game", help="优雅关闭 PlayCover 绝区零进程（MaaTools TERM -> SIGTERM -> SIGKILL）")
    p_close.add_argument("--timeout", type=float, default=15.0, help="等待进程退出超时时间（秒，默认 15）")
    p_close.add_argument("--address", default="", help="覆盖 MaaTools 地址")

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

    p_od = sub.add_parser("run-onedragon", help="无头执行一条龙日常任务（兼容原版启动器参数，适合脚本/定时调用）")
    _add_onedragon_run_args(p_od)
    p_od.add_argument("--no-lock", action="store_true", help="跳过单实例互斥锁检查")
    p_od.add_argument("--no-keep-awake", action="store_true", help="运行期间不启用 caffeinate 防睡眠")
    p_od.add_argument("--no-auto-update", action="store_true", help="本次启动跳过上游代码自动更新")
    p_od.add_argument("--init-timeout", type=int, default=60, help="等待上下文初始化超时秒数（默认 60）")
    p_od.add_argument(
        "--show-terminal",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="通过系统默认终端（如 iTerm2/Terminal）打开实时日志与控制窗口（后台运行默认开启）",
    )
    p_od.add_argument(
        "--foreground-terminal",
        action="store_true",
        help="弹出终端日志窗口时切到前台（默认后台打开，不抢占焦点）",
    )
    p_od.add_argument(
        "--heartbeat",
        type=float,
        default=25.0,
        help="无日志静默期自动输出心跳摘要的间隔秒数（默认 25）",
    )

    p_stop = sub.add_parser("stop", help="优雅停止正在后台运行的无头一条龙任务（自动松开按键，不关游戏/不睡眠）")
    p_stop.add_argument("-f", "--force", action="store_true", help="直接发送 SIGKILL 强制结束")
    p_stop.add_argument("--timeout", type=float, default=15.0, help="等待优雅退出超时秒数（默认 15）")

    p_logs = sub.add_parser("logs", help="查看最近一次无头一条龙实时日志或通过默认终端打开监控窗口")
    p_logs.add_argument("-n", "--lines", type=int, default=80, help="显示最近日志行数（默认 80）")
    p_logs.add_argument("-f", "--follow", action="store_true", help="在当前终端持续跟踪实时日志")
    p_logs.add_argument("--terminal", action="store_true", help="用系统默认终端（如 iTerm2）打开实时日志与按键控制窗口")
    p_logs.add_argument("--background", action="store_true", help="配合 --terminal 使用，后台打开不抢焦点")

    p_sched = sub.add_parser("schedule", help="管理 macOS launchd 每日定时执行任务")
    sched_sub = p_sched.add_subparsers(dest="schedule_action", required=True)

    p_sched_set = sched_sub.add_parser("set", help="设置或更新定时每日执行")
    p_sched_set.add_argument(
        "--time",
        action="append",
        help="执行时间 HH:MM（可重复传入或逗号分隔，如 --time 05:00 --time 20:00；默认 05:00）",
    )
    p_sched_set.add_argument(
        "--weekday",
        action="append",
        help="限定星期执行（默认每天；支持 1-7/0 或 mon..sun/周一..周日，可逗号分隔）",
    )
    p_sched_set.add_argument("-i", "--instance", default="", help="指定账号实例，如 1,2")
    p_sched_set.add_argument(
        "-c",
        "--close-game",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="运行结束后关闭游戏（默认开启，可用 --no-close-game 关闭）",
    )
    p_sched_set.add_argument(
        "--show-terminal",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="定时运行时后台打开系统默认终端查看实时日志（默认开启，可用 --no-show-terminal 关闭）",
    )
    sched_power = p_sched_set.add_mutually_exclusive_group()
    sched_power.add_argument("--sleep", action="store_true", help="运行结束后让 Mac 睡眠")
    sched_power.add_argument("--hibernate", action="store_true", help="运行结束后休眠（macOS 等同睡眠）")
    sched_power.add_argument("-s", "--shutdown", type=int, nargs="?", const=60, default=None, help="运行结束后关机")
    p_sched_set.add_argument("--address", default="", help="固定 MaaTools 地址")
    p_sched_set.add_argument("--dry-run", action="store_true", help="仅打印将生成的 launchd plist，不实际写入")

    sched_sub.add_parser("status", help="查看当前 macOS 定时任务状态与日志路径")
    sched_sub.add_parser("run-now", help="立即通过 launchd 试跑一次定时任务")
    sched_sub.add_parser("remove", help="停用并移除 macOS 定时任务")

    p_launch = sub.add_parser("launch", help="挂载 1A 运行时补丁并启动原版 PySide6 界面")
    p_launch.add_argument("--address", default="", help="覆盖 MaaTools 地址")
    p_launch.add_argument("--no-auto-update", action="store_true", help="本次启动跳过上游代码自动更新")

    return parser


def normalize_cli_argv(argv: list[str] | None) -> list[str]:
    """规范化 CLI 参数，兼顾 macOS .app 双击启动与原版 Windows 启动器 `-o/--onedragon` 习惯。"""
    raw = list(sys.argv[1:] if argv is None else argv)
    # macOS LaunchServices 启动 .app 时会自动附加 -psn_0_xxxx 参数
    cleaned = [tok for tok in raw if not tok.startswith("-psn_")]
    if not cleaned:
        return ["launch"]

    # 兼容原版 OneDragon-Launcher.exe 风格：`zzz-mac -o -c -i 1,2 --sleep`
    if cleaned[0] in ("-o", "--onedragon") or (
        cleaned[0].startswith("-")
        and cleaned[0] not in ("-h", "--help", "-v", "--version")
        and any(tok in ("-o", "--onedragon") for tok in cleaned)
    ):
        forwarded = [tok for tok in cleaned if tok not in ("-o", "--onedragon")]
        return ["run-onedragon", *forwarded]

    return cleaned


def main(argv: list[str] | None = None) -> int:
    normalized = normalize_cli_argv(argv)
    parser = build_parser()
    args = parser.parse_args(normalized)

    if args.version:
        print(f"ZZZOneDragonMac mac-{__version__}")
        return 0
    if not args.command:
        args = parser.parse_args(["launch"])

    cfg = MacBridgeConfig.load()

    dispatch = {
        "sync-upstream": _cmd_sync_upstream,
        "check-upstream": _cmd_check_upstream,
        "doctor": _cmd_doctor,
        "install-plugin": _cmd_install_plugin,
        "start-game": _cmd_start_game,
        "close-game": _cmd_close_game,
        "align-window": _cmd_align_window,
        "probe-gamepad": _cmd_probe_gamepad,
        "probe-desktop": _cmd_probe_desktop,
        "probe-audio": _cmd_probe_audio,
        "poc-capture": _cmd_poc_capture,
        "run-onedragon": _cmd_run_onedragon,
        "stop": _cmd_stop,
        "logs": _cmd_logs,
        "schedule": _cmd_schedule,
        "launch": _cmd_launch,
    }
    return dispatch[args.command](args, cfg)


if __name__ == "__main__":
    raise SystemExit(main())

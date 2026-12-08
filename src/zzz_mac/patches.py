from __future__ import annotations

import contextlib
import ctypes
import locale
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from zzz_mac import __version__
from zzz_mac.config import MacBridgeConfig
from zzz_mac.game_lifecycle import (
    close_playcover_game,
    is_bridge_plugin_installed,
    launch_playcover_game,
)
from zzz_mac.paths import get_logs_dir, get_self_launch_command
from zzz_mac.upstream import ENV_SKIP_AUTO_UPDATE, ensure_upstream_git_exclude
from zzz_mac.win32_shims import install_win32_shims

logger = logging.getLogger("zzz_mac.patches")

_PATCHED = False
_ACTIVE_CONFIG: MacBridgeConfig | None = None
_CACHED_QT_STYLES: dict[str, object] = {}
_CACHED_CUSTOM_MENU_STYLES: dict[int, object] = {}


def attach_upstream_path(upstream_dir: Path) -> Path:
    """将纯净上游仓库的 src/ 加入 sys.path，并配置 os_utils 工作目录。"""
    upstream_dir = Path(upstream_dir).resolve()
    src_dir = upstream_dir / "src"
    if not src_dir.is_dir():
        raise FileNotFoundError(
            f"未找到上游源码目录: {src_dir}，请先运行 `uv run zzz-mac sync-upstream`"
        )
    src_str = str(src_dir)
    if src_str not in sys.path:
        sys.path.insert(0, src_str)
    return upstream_dir


def _detect_macos_preferred_languages() -> list[str]:
    """通过 CoreFoundation 读取 macOS 系统首选语言列表（不受终端 LANG=en_US 影响）。"""
    if platform.system() != "Darwin":
        return []
    try:
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cf.CFLocaleCopyPreferredLanguages.restype = ctypes.c_void_p
        cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
        cf.CFArrayGetCount.restype = ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
        cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_long,
            ctypes.c_uint32,
        ]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        arr = cf.CFLocaleCopyPreferredLanguages()
        if not arr:
            return []
        try:
            count = cf.CFArrayGetCount(arr)
            langs: list[str] = []
            buf = ctypes.create_string_buffer(128)
            k_cf_string_encoding_utf8 = 0x08000100
            for idx in range(count):
                item = cf.CFArrayGetValueAtIndex(arr, idx)
                if item and cf.CFStringGetCString(item, buf, 128, k_cf_string_encoding_utf8):
                    langs.append(buf.value.decode("utf-8", errors="ignore"))
            return langs
        finally:
            cf.CFRelease(arr)
    except Exception:
        return []


def _patch_i18n() -> None:
    """修复 macOS 下 locale.getdefaultlocale() 常返回 en_US/None 导致界面误切英文的问题。"""
    from one_dragon.utils import i18_utils

    def mac_detect_language() -> str:
        preferred = _detect_macos_preferred_languages()
        if preferred:
            primary = preferred[0].lower()
            return "zh" if primary.startswith("zh") else "en"
        try:
            sys_locale = locale.getlocale()[0]
            if sys_locale and sys_locale.lower().startswith("zh"):
                return "zh"
            if sys_locale:
                return "en"
        except Exception:
            pass
        return "zh"

    i18_utils.detect_language = mac_detect_language


def _patch_cmd_utils() -> None:
    from one_dragon.utils import cmd_utils, os_utils
    from one_dragon.utils.log_utils import log

    def mac_run_command(commands: list[str], cwd: str | None = None, message_callback=None) -> str | None:
        command_str = " ".join(commands)
        log.info(command_str)
        if message_callback is not None:
            message_callback(command_str)
        if cwd is None:
            cwd = os_utils.get_work_dir()
        try:
            process = subprocess.Popen(
                commands,
                cwd=cwd,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=1,
                text=True,
                encoding="utf-8",
                errors="ignore",
            )
            lines: list[str] = []

            def read_pipe(pipe, log_func) -> None:
                for line in iter(pipe.readline, ""):
                    stripped = line.strip().strip('"')
                    if not stripped:
                        continue
                    log_func(stripped)
                    if message_callback is not None:
                        message_callback(stripped)
                    lines.append(stripped)

            t_out = threading.Thread(target=read_pipe, args=(process.stdout, log.info))
            t_err = threading.Thread(target=read_pipe, args=(process.stderr, log.error))
            t_out.start()
            t_err.start()
            t_out.join()
            t_err.join()
            process.wait()
            return "\n".join(lines).strip() if process.returncode == 0 else None
        except Exception:
            log.error("执行命令失败", exc_info=True)
            return None

    def mac_sleep_sys() -> None:
        if platform.system() == "Darwin":
            subprocess.run(["pmset", "sleepnow"], check=False)
        else:
            raise OSError(f"当前系统不支持睡眠: {platform.system()}")

    def mac_shutdown_sys(seconds: int) -> None:
        log.warning("macOS 不支持免授权关机，已跳过 shutdown(%ds)", seconds)

    cmd_utils.run_command = mac_run_command
    cmd_utils.sleep_sys = mac_sleep_sys
    cmd_utils.shutdown_sys = mac_shutdown_sys
    cmd_utils.cancel_shutdown_sys = lambda: None
    cmd_utils.hibernate_sys = mac_sleep_sys


def _mac_launcher_version() -> str:
    return f"mac-{__version__}"


def _patch_app_utils() -> None:
    from one_dragon.utils import app_utils

    def mac_start_one_dragon(restart: bool) -> None:
        env = os.environ.copy()
        # 重启冻结应用时必须重新初始化 PyInstaller 运行时，避免复用即将退出的父进程环境（对齐上游 #2908）
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        # 刚完成界面内代码同步并点击「立即重启」时，跳过新进程的重复启动拉取
        env[ENV_SKIP_AUTO_UPDATE] = "1"
        subprocess.Popen(get_self_launch_command("launch"), env=env)
        if restart:
            sys.exit(0)

    app_utils.start_one_dragon = mac_start_one_dragon
    app_utils.get_exe_version = lambda _exe_path: _mac_launcher_version()
    app_utils.get_launcher_version = _mac_launcher_version


def _patch_update_service() -> None:
    """macOS 端不使用 Windows .exe 启动器：展示当前 mac 版本并屏蔽启动器更新检查与下载。"""
    from one_dragon.envs.update_service import UpdateService

    def mac_get_launcher_version_info(self, launcher_type):  # type: ignore[no-untyped-def]
        ver = _mac_launcher_version()
        result = (ver, ver, ver)
        self._launcher_version_cache[launcher_type] = result
        return result

    def mac_apply_staged_launcher_update(self, launcher_type, staging_dir: Path) -> None:  # type: ignore[no-untyped-def]
        self._launcher_version_cache.pop(launcher_type, None)
        shutil.rmtree(staging_dir, ignore_errors=True)

    UpdateService.get_launcher_version_info = mac_get_launcher_version_info
    UpdateService.is_launcher_update_available = lambda self: False
    UpdateService.detect_installed_launcher_type = staticmethod(lambda: "launcher")
    UpdateService.is_launcher_installed = staticmethod(lambda launcher_type: launcher_type == "launcher")
    UpdateService.apply_staged_launcher_update = mac_apply_staged_launcher_update


def patch_runtime_compatibility() -> None:
    """将上游 module_manifest 兼容性检查适配为 macOS 口径（过滤 Windows/dev 导入，拦截真实缺失依赖）。"""
    from one_dragon.envs import git_service as od_git_service
    from one_dragon.envs import runtime_compatibility as od_rc

    from zzz_mac.upstream_compat import check_mac_manifest_compatible

    if not getattr(od_rc.check_manifest_compatible, "__zzz_mac_patched__", False):

        def mac_check_manifest_compatible(
            local_manifest: bytes,
            target_manifest: bytes,
        ) -> bool:
            return check_mac_manifest_compatible(local_manifest, target_manifest)

        mac_check_manifest_compatible.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        od_rc.check_manifest_compatible = mac_check_manifest_compatible

    # git_service.py 通过 `from ... import check_manifest_compatible` 按值绑定，需同步替换
    od_git_service.check_manifest_compatible = od_rc.check_manifest_compatible


def _patch_clipboard() -> None:
    from one_dragon.base.controller.pc_clipboard import PcClipboard

    @staticmethod
    def copy_string(text: str) -> None:
        subprocess.run(["pbcopy"], input=text.encode("utf-8"), check=False)

    @staticmethod
    def empty_clipboard() -> None:
        subprocess.run(["pbcopy"], input=b"", check=False)

    @staticmethod
    def paste_text() -> str:
        res = subprocess.run(["pbpaste"], capture_output=True, check=False)
        return res.stdout.decode("utf-8", errors="ignore")

    PcClipboard.copy_string = copy_string
    PcClipboard.empty_clipboard = empty_clipboard
    PcClipboard.paste_text = paste_text


def _patch_overlay() -> None:
    from one_dragon_qt.overlay.utils import win32_utils

    win32_utils.is_windows_build_supported = lambda _min_build=19041: False
    win32_utils.is_key_pressed = lambda _vk: False
    win32_utils.is_ctrl_pressed = lambda: False


def _patch_button_listener(mac_config: MacBridgeConfig) -> None:
    from one_dragon.base.controller.pc_button.pc_button_listener import PcButtonListener

    if getattr(PcButtonListener.start, "__zzz_mac_patched__", False):
        return
    orig_start = PcButtonListener.start

    def safe_start(self) -> None:
        if not mac_config.enable_global_hotkeys:
            logger.info("macOS 默认关闭全局热键监听（可在 config/mac_bridge.yml 开启 enable_global_hotkeys）")
            return
        try:
            orig_start(self)
        except Exception as exc:
            logger.warning("启动全局热键监听失败（可能需要系统辅助功能权限）: %s", exc)

    safe_start.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
    PcButtonListener.start = safe_start


def _patch_vgamepad_flag() -> None:
    from one_dragon.base.controller.pc_button import pc_button_utils

    pc_button_utils._VGAMEPAD_INSTALLED = True
    if hasattr(pc_button_utils.is_vgamepad_installed, "cache_clear"):
        pc_button_utils.is_vgamepad_installed.cache_clear()
    pc_button_utils.is_vgamepad_installed = lambda: True


def _patch_onnx_providers(mac_config: MacBridgeConfig) -> None:
    import onnxruntime as ort
    from one_dragon.utils import gpu_executor
    from one_dragon.yolo.onnx_model_loader import OnnxModelLoader
    from onnxocr import inference_engine

    if not getattr(OnnxModelLoader.load_model, "__zzz_mac_patched__", False):
        orig_load_model = OnnxModelLoader.load_model

        def mac_load_model(self) -> None:
            if not mac_config.use_coreml_onnx:
                self.gpu = False
                orig_load_model(self)
                return

            availables = ort.get_available_providers()
            providers = (
                ["CoreMLExecutionProvider", "CPUExecutionProvider"]
                if self.gpu and "CoreMLExecutionProvider" in availables
                else ["CPUExecutionProvider"]
            )
            onnx_path = os.path.join(self.model_dir_path, "model.onnx")
            opts = ort.SessionOptions()
            opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
            opts.add_session_config_entry("session.inter_op.allow_spinning", "0")
            self.session = gpu_executor.create_onnx_session(
                lambda: ort.InferenceSession(onnx_path, sess_options=opts, providers=providers),
                providers=providers,
            )
            self.get_input_details()
            self.get_output_details()

        mac_load_model.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        OnnxModelLoader.load_model = mac_load_model

    if not getattr(inference_engine.build_providers, "__zzz_mac_patched__", False):
        orig_build_providers = inference_engine.build_providers

        def mac_build_providers(use_gpu: bool = False, gpu_id: int = 0, providers=None):
            if providers is not None:
                return list(providers)
            if use_gpu and mac_config.use_coreml_onnx:
                avail = inference_engine.get_available_providers()
                if "CoreMLExecutionProvider" in avail:
                    return ["CoreMLExecutionProvider", "CPUExecutionProvider"]
            return orig_build_providers(use_gpu=False, gpu_id=gpu_id, providers=None)

        mac_build_providers.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        inference_engine.build_providers = mac_build_providers


def _patch_process_audio_capture() -> None:
    """将上游 Windows WASAPI 进程录音替换为 macOS CoreAudio Process Tap 实现。"""
    import one_dragon.utils as od_utils
    from zzz_od.auto_battle.auto_battle_dodge_context import AudioRecorder

    from zzz_mac import macos_audio_capture

    sys.modules["one_dragon.utils.process_audio_capture"] = macos_audio_capture
    od_utils.process_audio_capture = macos_audio_capture  # type: ignore[attr-defined]

    def mac_record_device_loop(self) -> None:
        detail = macos_audio_capture.get_last_audio_error()
        suffix = f"（{detail}）" if detail else ""
        raise RuntimeError(
            "macOS 按进程音频捕获不可用，请确认已构建 libZZZAudioTap.dylib、游戏已开启声音，"
            f"并在 系统设置 → 隐私与安全性 → 录屏与系统录音 中允许「仅系统音频录制」{suffix}"
        )

    AudioRecorder._record_device_loop = mac_record_device_loop  # type: ignore[method-assign]


def _replace_operation_node(
    cls: type,
    method_name: str,
    new_func,
    *,
    node_max_retry_times: int | None = None,
) -> None:
    """安全替换上游 @operation_node 节点实现，完整保留节点元信息与 @node_from 边。"""
    from one_dragon.base.operation.operation_node import OperationNode

    orig = getattr(cls, method_name)
    orig_node = getattr(orig, "operation_node_annotation", None)
    if orig_node is not None:
        new_node = OperationNode(
            cn=orig_node.cn,
            op_method=new_func,
            op=orig_node.op,
            retry_on_op_fail=orig_node.retry_on_op_fail,
            wait_after_op=orig_node.wait_after_op,
            timeout_seconds=orig_node.timeout_seconds,
            is_start_node=orig_node.is_start_node,
            node_max_retry_times=(
                orig_node.node_max_retry_times
                if node_max_retry_times is None
                else node_max_retry_times
            ),
            mute=orig_node.mute,
            screenshot_before_round=orig_node.screenshot_before_round,
            save_status=orig_node.save_status,
        )
        new_func.operation_node_annotation = new_node
    orig_edges = getattr(orig, "operation_edge_annotation", None)
    if orig_edges is not None:
        new_func.operation_edge_annotation = list(orig_edges)
    setattr(cls, method_name, new_func)


def _patch_operation_event_bus_cleanup() -> None:
    """修复上游 Operation 结束后未解除 ctx.run_context.event_bus 监听导致实例与截图永久泄漏。

    上游 Operation._init_before_execute() 在 self.ctx.run_context.event_bus 注册了
    PAUSE/RESUME 回调，但 after_operation_done() 仅调用了 self.ctx.unlisten_all_event(self)
    （OneDragonContext 自身的总线），导致每个执行过的 Operation 及其 last_screenshot
    （约 6.2 MB/张）永久滞留无法 GC。
    """
    from one_dragon.base.operation.operation import Operation

    def _unlisten_run_context(op: Operation) -> None:
        ctx = getattr(op, "ctx", None)
        run_context = getattr(ctx, "run_context", None)
        event_bus = getattr(run_context, "event_bus", None)
        if event_bus is not None:
            event_bus.unlisten_all_event(op)

    if not getattr(Operation.after_operation_done, "__zzz_mac_patched__", False):
        orig_after_done = Operation.after_operation_done

        def mac_after_operation_done(self, result):  # type: ignore[no-untyped-def]
            try:
                return orig_after_done(self, result)
            finally:
                _unlisten_run_context(self)

        mac_after_operation_done.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        Operation.after_operation_done = mac_after_operation_done

    if not getattr(Operation.execute, "__zzz_mac_patched__", False):
        orig_execute = Operation.execute

        def mac_execute(self):  # type: ignore[no-untyped-def]
            try:
                return orig_execute(self)
            finally:
                _unlisten_run_context(self)

        mac_execute.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        Operation.execute = mac_execute


def _patch_enter_game(mac_config: MacBridgeConfig) -> None:
    from zzz_od.operation.enter_game import auto_hdr, open_game

    def mac_disable_auto_hdr(self):
        return self.round_success("macOS 无需调整 HDR")

    def mac_enable_auto_hdr(self):
        return self.round_success("macOS 无需调整 HDR")

    def mac_open_game(self):
        cfg = _ACTIVE_CONFIG or mac_config
        self._mac_window_ready_at = None
        self._mac_window_aligned = False
        result = launch_playcover_game(cfg)
        if not result.ok:
            return self.round_fail(result.message)
        if result.already_running:
            return self.round_success(result.message)
        return self.round_success(result.message, wait=3)

    def mac_wait_game(self):
        cfg = _ACTIVE_CONFIG or mac_config
        ctrl = self.ctx.controller
        ctrl.init_game_win()
        if not ctrl.is_game_window_ready:
            return self.round_retry("等待 PlayCover 绝区零窗口就绪", wait=1.5)

        now = time.monotonic()
        ready_at = getattr(self, "_mac_window_ready_at", None)
        if ready_at is None:
            ready_at = now
            self._mac_window_ready_at = ready_at

        bridge = getattr(ctrl, "bridge", None)
        if cfg.input_mode != "touch" and bridge is not None:
            expect_plugin = bridge.connected or is_bridge_plugin_installed(cfg.bundle_id)
            if bridge.connected:
                if cfg.auto_align_window and not getattr(self, "_mac_window_aligned", False):
                    with contextlib.suppress(Exception):
                        ctrl.align_game_window()
                        self._mac_window_aligned = True
                if not bridge.desktop_ready:
                    with contextlib.suppress(Exception):
                        bridge.status()

            if expect_plugin and not bridge.desktop_ready and (now - ready_at) < 25.0:
                return self.round_retry("等待 PlayCover PC 键鼠插件就绪", wait=1.0)

        if (
            bridge is not None
            and bridge.connected
            and cfg.auto_align_window
            and not getattr(self, "_mac_window_aligned", False)
        ):
            with contextlib.suppress(Exception):
                ctrl.align_game_window()
                self._mac_window_aligned = True

        if self.ctx.run_context.is_context_running and hasattr(ctrl, "ensure_session_active"):
            ctrl.ensure_session_active()

        ctrl.active_window()
        return self.round_success("PlayCover 绝区零窗口已就绪")

    _replace_operation_node(auto_hdr.DisableAutoHDR, "disable_auto_hdr", mac_disable_auto_hdr)
    _replace_operation_node(auto_hdr.EnableAutoHDR, "enable_auto_hdr", mac_enable_auto_hdr)
    _replace_operation_node(open_game.OpenGame, "open_game", mac_open_game)
    _replace_operation_node(
        open_game.OpenGame,
        "wait_game",
        mac_wait_game,
        node_max_retry_times=90,
    )


def _patch_context_controller(mac_config: MacBridgeConfig) -> None:
    from one_dragon.base.operation.application.application_run_context import (
        ApplicationRunContextStateEventEnum,
    )
    from zzz_od.context.zzz_context import ZContext

    from zzz_mac.playcover_controller import create_playcover_controller_class

    ZPlayCoverController = create_playcover_controller_class()

    class _RunLifecycleListener:
        """以绑定方法注册到上游 ContextEventBus，兼容 unlisten_all_event 的 __self__ 检查。"""

        def __init__(self, ctx: ZContext) -> None:
            self._ctx = ctx

        def on_pause(self, _event) -> None:
            ctrl = getattr(self._ctx, "controller", None)
            if ctrl is not None and hasattr(ctrl, "on_run_pause"):
                ctrl.on_run_pause()

        def on_resume(self, _event) -> None:
            ctrl = getattr(self._ctx, "controller", None)
            if ctrl is not None and hasattr(ctrl, "on_run_resume"):
                ctrl.on_run_resume()

        def on_stop(self, _event) -> None:
            ctrl = getattr(self._ctx, "controller", None)
            if ctrl is not None and hasattr(ctrl, "on_run_stop"):
                ctrl.on_run_stop()

    def _bind_run_lifecycle(ctx: ZContext) -> None:
        if getattr(ctx, "_zzz_mac_lifecycle_listener", None) is not None:
            return
        listener = _RunLifecycleListener(ctx)
        bus = ctx.run_context.event_bus
        bus.listen_event(ApplicationRunContextStateEventEnum.PAUSE, listener.on_pause)
        bus.listen_event(ApplicationRunContextStateEventEnum.RESUME, listener.on_resume)
        bus.listen_event(ApplicationRunContextStateEventEnum.STOP, listener.on_stop)
        bus.listen_event(ApplicationRunContextStateEventEnum.FINISHED, listener.on_stop)
        ctx._zzz_mac_lifecycle_listener = listener  # type: ignore[attr-defined]

    def mac_init_controller(self) -> None:
        if self.controller is not None:
            self.controller.cleanup_after_app_shutdown()
        self.controller = ZPlayCoverController(
            game_config=self.game_config,
            mac_config=mac_config,
            standard_width=self.project_config.screen_standard_width,
            standard_height=self.project_config.screen_standard_height,
        )
        self.controller.set_window_title(self._get_win_title())
        _bind_run_lifecycle(self)

    ZContext.init_controller = mac_init_controller


def _patch_gui_interfaces(mac_config: MacBridgeConfig) -> None:
    from one_dragon.utils import os_utils
    from one_dragon.utils.i18_utils import gt
    from one_dragon_qt.view.one_dragon.one_dragon_run_interface import OneDragonRunInterface
    from one_dragon_qt.view.resource_management_interface import ResourceManagementInterface
    from one_dragon_qt.view.setting.setting_custom_interface import SettingCustomInterface
    from one_dragon_qt.widgets.setting_card.expand_setting_card_group import (
        ExpandSettingCardGroup,
    )
    from one_dragon_qt.widgets.setting_card.multi_push_setting_card import MultiPushSettingCard
    from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
    from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
    from PySide6.QtCore import QThread, Signal
    from PySide6.QtWidgets import QFileDialog
    from qfluentwidgets import FluentIcon, InfoBar, PushButton, SettingCardGroup
    from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface

    from zzz_mac.scheduler import (
        ScheduleSpec,
        format_schedule_summary,
        get_launch_agent_status,
        install_launch_agent,
        kickstart_launch_agent,
        remove_launch_agent,
    )

    class _MacActionWorker(QThread):
        finished_result = Signal(bool, str)

        def __init__(self, fn, parent=None) -> None:
            super().__init__(parent)
            self._fn = fn

        def run(self) -> None:
            try:
                ok, msg = self._fn()
                self.finished_result.emit(bool(ok), str(msg))
            except Exception as exc:
                self.finished_result.emit(False, str(exc))

    def mac_on_banner_select(self) -> None:
        pictures_dir = str(Path.home() / "Pictures")
        fp, _ = QFileDialog.getOpenFileName(
            self,
            f"{gt('选择你的')}{gt('背景图片')}",
            pictures_dir,
            filter="Images and Videos (*.png *.jpg *.jpeg *.webp *.bmp *.webm *.mp4 *.avi *.mov *.mkv)",
        )
        if fp:
            bp = os.path.join(os_utils.get_path_under_work_dir("custom", "assets", "ui"), "banner")
            shutil.copyfile(fp, bp)
            self.reload_banner()

    SettingCustomInterface._on_banner_select_clicked = mac_on_banner_select

    if not getattr(SettingGameInterface.get_content_widget, "__zzz_mac_patched__", False):
        orig_get_content = SettingGameInterface.get_content_widget

        def mac_get_content(self):
            cfg = _ACTIVE_CONFIG or mac_config
            content_widget = orig_get_content(self)
            # 隐藏仅适用于 Windows 的 HDR 按钮
            if hasattr(self, "hdr_btn"):
                self.hdr_btn.setVisible(False)

            pc_group = SettingCardGroup("PlayCover（macOS）")

            addr_card = TextSettingCard(
                icon=FluentIcon.GLOBE,
                title="MaaTools 地址",
                content="PlayCover 中绝区零窗口标题栏显示的本机端口，如 127.0.0.1:1717",
                input_placeholder="127.0.0.1:1717",
            )
            addr_card.setValue(cfg.maatools_address)

            def on_addr_changed(val: str) -> None:
                cleaned = val.strip()
                if not cleaned:
                    return
                cfg.maatools_address = cleaned
                cfg.save()
                ctrl = getattr(self.ctx, "controller", None)
                if ctrl is not None and hasattr(ctrl, "maatools"):
                    try:
                        from zzz_mac.maatools import MaaToolsClient

                        ctrl.maatools.close()
                        ctrl.maatools = MaaToolsClient(cleaned, allowed_bundle_ids=(cfg.bundle_id,))
                        ctrl.game_win.maatools = ctrl.maatools
                    except Exception as exc:
                        InfoBar.warning(title="地址格式无效", content=str(exc), parent=self, duration=4000)

            addr_card.value_changed.connect(on_addr_changed)
            pc_group.addSettingCard(addr_card)

            auto_align_card = SwitchSettingCard(
                icon=FluentIcon.FIT_PAGE,
                title="连接时自动对齐 1920×1080",
                content="PlayCover 使用“可调整大小 (16:9)”模式时自动将内容区设为 1920×1080 物理像素",
            )
            auto_align_card.setValue(cfg.auto_align_window, emit_signal=False)

            def on_auto_align(val: bool) -> None:
                cfg.auto_align_window = bool(val)
                cfg.save()

            auto_align_card.value_changed.connect(on_auto_align)
            pc_group.addSettingCard(auto_align_card)

            lock_size_card = SwitchSettingCard(
                icon=FluentIcon.PIN,
                title="对齐后锁定窗口尺寸",
                content="防止鼠标误拖改变窗口大小，仍可随时取消勾选恢复拖拽",
            )
            lock_size_card.setValue(cfg.lock_size, emit_signal=False)

            def on_lock_size(val: bool) -> None:
                cfg.lock_size = bool(val)
                cfg.save()

            lock_size_card.value_changed.connect(on_lock_size)
            pc_group.addSettingCard(lock_size_card)

            start_game_btn = PushButton(text="启动游戏", icon=FluentIcon.PLAY, parent=self)
            close_game_btn = PushButton(text="关闭游戏", icon=FluentIcon.CLOSE, parent=self)
            align_btn = PushButton(text="对齐 1920×1080", icon=FluentIcon.FIT_PAGE, parent=self)
            reconnect_btn = PushButton(text="重连虚拟手柄", icon=FluentIcon.GAME, parent=self)

            def on_start_game_clicked() -> None:
                res = launch_playcover_game(cfg)
                if res.ok:
                    InfoBar.success(title="启动游戏", content=res.message, parent=self, duration=3500)
                else:
                    InfoBar.error(title="启动游戏失败", content=res.message, parent=self, duration=5000)

            def on_close_game_clicked() -> None:
                close_game_btn.setEnabled(False)
                ctrl = getattr(self.ctx, "controller", None)

                def _do_close() -> tuple[bool, str]:
                    mt = getattr(ctrl, "maatools", None) if ctrl is not None else None
                    br = getattr(ctrl, "bridge", None) if ctrl is not None else None
                    res = close_playcover_game(cfg, maatools=mt, bridge=br)
                    return res.closed, res.message

                worker = _MacActionWorker(_do_close, parent=self)
                self._mac_close_worker = worker

                def _on_done(ok: bool, msg: str) -> None:
                    close_game_btn.setEnabled(True)
                    if ok:
                        InfoBar.success(title="关闭游戏", content=msg, parent=self, duration=3500)
                    else:
                        InfoBar.warning(title="关闭游戏", content=msg, parent=self, duration=5000)

                worker.finished_result.connect(_on_done)
                worker.start()

            def on_align_clicked() -> None:
                ctrl = getattr(self.ctx, "controller", None)
                if ctrl is None or not hasattr(ctrl, "align_game_window"):
                    InfoBar.warning(title="控制器未就绪", content="请等待初始化完成后重试", parent=self)
                    return
                try:
                    is_idle = self.ctx.run_context.is_context_stop
                    resp = ctrl.align_game_window(close_if_newly_connected=is_idle) or {}
                    px_w = resp.get("expected_pixel_width")
                    px_h = resp.get("expected_pixel_height")
                    InfoBar.success(
                        title="窗口已对齐",
                        content=f"内容区已调整为约 {px_w}×{px_h} px",
                        parent=self,
                        duration=3500,
                    )
                except Exception as exc:
                    InfoBar.error(title="窗口对齐失败", content=str(exc), parent=self, duration=5000)

            def on_reconnect_clicked() -> None:
                ctrl = getattr(self.ctx, "controller", None)
                if ctrl is None or not hasattr(ctrl, "bridge"):
                    return
                was_connected = ctrl.bridge.connected
                try:
                    if not was_connected:
                        ctrl.bridge.connect()
                    ctrl.bridge.reconnect_gamepad()
                    InfoBar.success(
                        title="已重新注册虚拟手柄",
                        content="如需切换手柄模式，可在绝区零设置 → 输入中选择手柄",
                        parent=self,
                        duration=4000,
                    )
                except Exception as exc:
                    InfoBar.error(title="连接插件失败", content=str(exc), parent=self, duration=5000)
                finally:
                    if not was_connected and self.ctx.run_context.is_context_stop:
                        ctrl.bridge.close()

            start_game_btn.clicked.connect(on_start_game_clicked)
            close_game_btn.clicked.connect(on_close_game_clicked)
            align_btn.clicked.connect(on_align_clicked)
            reconnect_btn.clicked.connect(on_reconnect_clicked)
            action_card = MultiPushSettingCard(
                icon=FluentIcon.SETTING,
                title="PlayCover 插件快捷操作",
                content="需在 PlayCover 中加载 libZZZPlayCoverBridge.dylib 并在绝区零设置 → 输入切至「键鼠」PC UI",
                btn_list=[start_game_btn, close_game_btn, align_btn, reconnect_btn],
            )
            pc_group.addSettingCard(action_card)

            # 插到内容区最上方（HelpCard 之后）
            content_widget.v_layout.insertWidget(1, pc_group)
            return content_widget

        mac_get_content.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        SettingGameInterface.get_content_widget = mac_get_content

    if not getattr(OneDragonRunInterface.get_widget_at_top, "__zzz_mac_patched__", False):
        orig_get_top = OneDragonRunInterface.get_widget_at_top

        def mac_get_widget_at_top(self):
            top = orig_get_top(self)
            status = get_launch_agent_status(query_launchctl=False)
            initial_spec = status.spec or ScheduleSpec(times=["05:00"], close_game=True)

            schedule_group = ExpandSettingCardGroup(
                icon=FluentIcon.CALENDAR,
                title="定时每日运行（macOS）",
                content=(
                    f"已启用：{format_schedule_summary(initial_spec)}"
                    if status.installed
                    else "未启用（通过 macOS launchd 在后台无头定时启动一条龙）"
                ),
                content_wrap=True,
            )

            enable_switch = SwitchSettingCard(
                icon=FluentIcon.CALENDAR,
                title="启用定时每日运行",
            )
            enable_switch.setValue(status.installed, emit_signal=False)
            schedule_group.addHeaderWidget(enable_switch.btn)

            time_card = TextSettingCard(
                icon=FluentIcon.HISTORY,
                title="每日执行时间",
                content="24 小时制 HH:MM，支持逗号分隔多个时间（如 05:00,20:00）",
                input_placeholder="05:00",
            )
            time_card.setValue(",".join(initial_spec.times))
            schedule_group.addSettingCard(time_card)

            instance_card = TextSettingCard(
                icon=FluentIcon.PEOPLE,
                title="指定运行实例",
                content="留空按当前一条龙设置运行；指定多实例请用逗号分隔（如 1,2）",
                input_placeholder="留空默认",
            )
            instance_card.setValue(initial_spec.instance)
            schedule_group.addSettingCard(instance_card)

            close_game_card = SwitchSettingCard(
                icon=FluentIcon.CLOSE,
                title="定时结束后关闭游戏",
                content="日常任务结束后自动关闭 PlayCover 中的绝区零",
            )
            close_game_card.setValue(initial_spec.close_game, emit_signal=False)
            schedule_group.addSettingCard(close_game_card)

            sleep_card = SwitchSettingCard(
                icon=FluentIcon.POWER_BUTTON,
                title="定时结束后系统睡眠",
                content="日常任务结束（并关闭游戏）后让 Mac 进入睡眠",
            )
            sleep_card.setValue(initial_spec.sleep, emit_signal=False)
            schedule_group.addSettingCard(sleep_card)

            def _collect_spec() -> ScheduleSpec:
                return ScheduleSpec(
                    times=[time_card.line_edit.text().strip() or "05:00"],
                    instance=instance_card.line_edit.text().strip(),
                    close_game=bool(close_game_card.btn.isChecked()),
                    sleep=bool(sleep_card.btn.isChecked()),
                ).normalized()

            def _refresh_subtitle(enabled: bool, spec: ScheduleSpec | None) -> None:
                if enabled and spec is not None:
                    schedule_group.card.setContent(f"已启用：{format_schedule_summary(spec)}")
                else:
                    schedule_group.card.setContent("未启用（通过 macOS launchd 在后台无头定时启动一条龙）")

            def _apply_schedule(*, show_toast: bool = True) -> bool:
                try:
                    spec = _collect_spec()
                    install_launch_agent(spec)
                    enable_switch.setValue(True, emit_signal=False)
                    _refresh_subtitle(True, spec)
                    if show_toast:
                        InfoBar.success(
                            title="定时任务已更新",
                            content=format_schedule_summary(spec),
                            parent=self,
                            duration=3500,
                        )
                    return True
                except Exception as exc:
                    InfoBar.error(
                        title="设置定时任务失败",
                        content=str(exc),
                        parent=self,
                        duration=5000,
                    )
                    return False

            def _on_enable_changed(checked: bool) -> None:
                if checked:
                    if not _apply_schedule(show_toast=True):
                        enable_switch.setValue(False, emit_signal=False)
                else:
                    try:
                        remove_launch_agent()
                        _refresh_subtitle(False, None)
                        InfoBar.info(
                            title="已停用定时任务",
                            content="已从 macOS launchd 移除定时调度",
                            parent=self,
                            duration=3000,
                        )
                    except Exception as exc:
                        InfoBar.error(title="停用失败", content=str(exc), parent=self, duration=5000)

            enable_switch.value_changed.connect(_on_enable_changed)

            save_btn = PushButton(text="保存并应用", icon=FluentIcon.SAVE, parent=self)
            run_now_btn = PushButton(text="立即试跑", icon=FluentIcon.PLAY, parent=self)
            open_log_btn = PushButton(text="打开日志目录", icon=FluentIcon.FOLDER, parent=self)

            def _on_save_clicked() -> None:
                _apply_schedule(show_toast=True)

            def _on_run_now_clicked() -> None:
                if not enable_switch.btn.isChecked() and not _apply_schedule(show_toast=False):
                    return
                try:
                    kickstart_launch_agent()
                    InfoBar.success(
                        title="已触发后台试跑",
                        content=f"日志位置：{get_logs_dir()}",
                        parent=self,
                        duration=4000,
                    )
                except Exception as exc:
                    InfoBar.error(title="触发失败", content=str(exc), parent=self, duration=5000)

            def _on_open_log_clicked() -> None:
                log_dir = get_logs_dir()
                log_dir.mkdir(parents=True, exist_ok=True)
                subprocess.Popen(["open", str(log_dir)])

            save_btn.clicked.connect(_on_save_clicked)
            run_now_btn.clicked.connect(_on_run_now_clicked)
            open_log_btn.clicked.connect(_on_open_log_clicked)

            op_card = MultiPushSettingCard(
                icon=FluentIcon.SETTING,
                title="定时任务操作",
                content="定时任务在锁屏睡眠时会在唤醒后自动补跑；如需定时自动唤醒可配合 pmset repeat wakeorpoweron",
                btn_list=[save_btn, run_now_btn, open_log_btn],
            )
            schedule_group.addSettingCard(op_card)

            top.add_widget(schedule_group)
            return top

        mac_get_widget_at_top.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        OneDragonRunInterface.get_widget_at_top = mac_get_widget_at_top

    if not getattr(ResourceManagementInterface.get_content_widget, "__zzz_mac_patched__", False):
        orig_rm_get_content = ResourceManagementInterface.get_content_widget

        def mac_rm_get_content(self):
            widget = orig_rm_get_content(self)
            if hasattr(self, "auto_update_code_opt"):
                self.auto_update_code_opt.setContent(
                    "启动应用或定时运行一条龙时，自动检测并更新上游代码"
                )
            return widget

        mac_rm_get_content.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        ResourceManagementInterface.get_content_widget = mac_rm_get_content


def _patch_qfluentwidgets_style_lifetime() -> None:
    """修复 pyside6-fluent-widgets 菜单临时 QStyle 悬空指针崩溃（PySide6 6.11 + macOS SIGSEGV）。

    RoundMenu.__initWidgets 执行 `self.setStyle(QStyleFactory.create("fusion"))`，
    但 QWidget.setStyle 不接管 QStyle 所有权，Shiboken6 会在语句结束后立刻析构临时
    QFusionStyle，导致 QStyleSheetStyle::base 变成悬空指针，在子菜单/下拉菜单关闭销毁
    触发 clearFocus -> QStyleSheetStyle::event 时直接段错误崩溃。
    """
    try:
        from PySide6.QtWidgets import QStyleFactory as QtStyleFactory
        from qfluentwidgets.common import style_sheet as qfw_style_sheet
        from qfluentwidgets.components.widgets import menu as qfw_menu
        from shiboken6 import isValid
    except Exception:
        return

    if getattr(qfw_menu.QStyleFactory, "__zzz_mac_patched__", False):
        return

    orig_style_factory = QtStyleFactory

    class _CachedStyleFactory:
        __zzz_mac_patched__ = True

        @staticmethod
        def create(key: str):
            norm = str(key).lower()
            cached = _CACHED_QT_STYLES.get(norm)
            if cached is not None and isValid(cached):
                return cached
            style = orig_style_factory.create(key)
            if style is not None:
                _CACHED_QT_STYLES[norm] = style
            return style

        @staticmethod
        def keys():
            return orig_style_factory.keys()

    qfw_menu.QStyleFactory = _CachedStyleFactory  # type: ignore[assignment]
    qfw_style_sheet.QStyleFactory = _CachedStyleFactory  # type: ignore[assignment]

    orig_custom_menu_style = qfw_menu.CustomMenuStyle
    if not getattr(orig_custom_menu_style, "__zzz_mac_patched__", False):

        def _cached_custom_menu_style(iconSize: int = 14):  # noqa: N803
            cached = _CACHED_CUSTOM_MENU_STYLES.get(iconSize)
            if cached is not None and isValid(cached):
                return cached
            style = orig_custom_menu_style(iconSize=iconSize)
            _CACHED_CUSTOM_MENU_STYLES[iconSize] = style
            return style

        _cached_custom_menu_style.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        qfw_menu.CustomMenuStyle = _cached_custom_menu_style  # type: ignore[assignment]


def _patch_frameless_offscreen_guard() -> None:
    """在非 cocoa QPA 平台（如 offscreen 冒烟测试）跳过 qframelesswindow 的 NSView 强转，避免 SIGSEGV。"""
    try:
        from PySide6.QtWidgets import QApplication
        from qframelesswindow.mac import MacFramelessWindowBase
    except Exception:
        return

    if getattr(MacFramelessWindowBase.updateFrameless, "__zzz_mac_patched__", False):
        return

    orig_update = MacFramelessWindowBase.updateFrameless
    orig_update_bar = MacFramelessWindowBase._updateSystemTitleBar
    orig_set_visible = MacFramelessWindowBase.setSystemTitleBarButtonVisible
    orig_update_rect = MacFramelessWindowBase._updateSystemButtonRect

    def _is_cocoa() -> bool:
        app = QApplication.instance()
        return app is not None and app.platformName() == "cocoa"

    def safe_update(self):  # type: ignore[no-untyped-def]
        if not _is_cocoa():
            return None
        return orig_update(self)

    def safe_update_bar(self):  # type: ignore[no-untyped-def]
        if not _is_cocoa():
            return None
        return orig_update_bar(self)

    def safe_set_visible(self, is_visible):  # type: ignore[no-untyped-def]
        if not _is_cocoa():
            self._isSystemButtonVisible = is_visible
            return None
        return orig_set_visible(self, is_visible)

    def safe_update_rect(self):  # type: ignore[no-untyped-def]
        if not _is_cocoa():
            return None
        return orig_update_rect(self)

    safe_update.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
    MacFramelessWindowBase.updateFrameless = safe_update
    MacFramelessWindowBase._updateSystemTitleBar = safe_update_bar
    MacFramelessWindowBase.setSystemTitleBarButtonVisible = safe_set_visible
    MacFramelessWindowBase._updateSystemButtonRect = safe_update_rect


def apply_runtime_patches(
    mac_config: MacBridgeConfig | None = None,
    *,
    include_gui: bool = True,
) -> MacBridgeConfig:
    """应用全套 1A 运行时内存补丁，不修改 upstream/ 内任何磁盘文件。"""
    global _PATCHED, _ACTIVE_CONFIG

    cfg = (mac_config or MacBridgeConfig.load()).resolve_defaults()
    install_win32_shims()
    upstream_dir = attach_upstream_path(cfg.upstream_path)
    ensure_upstream_git_exclude(upstream_dir)

    from one_dragon.utils import os_utils

    os_utils.set_work_dir(upstream_dir)

    _patch_i18n()
    _patch_cmd_utils()
    _patch_app_utils()
    _patch_update_service()
    patch_runtime_compatibility()
    _patch_clipboard()
    _patch_vgamepad_flag()
    _patch_button_listener(cfg)
    _patch_onnx_providers(cfg)
    _patch_process_audio_capture()
    _patch_operation_event_bus_cleanup()
    _patch_enter_game(cfg)
    _patch_context_controller(cfg)

    if include_gui:
        _patch_overlay()
        _patch_qfluentwidgets_style_lifetime()
        _patch_frameless_offscreen_guard()
        _patch_gui_interfaces(cfg)

    _PATCHED = True
    _ACTIVE_CONFIG = cfg
    return cfg


def get_active_config() -> MacBridgeConfig | None:
    return _ACTIVE_CONFIG


def is_patched() -> bool:
    return _PATCHED

from __future__ import annotations

import contextlib
import logging
import os
import platform
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from zzz_mac.config import MacBridgeConfig, playcover_app_path
from zzz_mac.upstream import find_git_executable
from zzz_mac.win32_shims import install_win32_shims

logger = logging.getLogger("zzz_mac.patches")

_PATCHED = False
_ACTIVE_CONFIG: MacBridgeConfig | None = None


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


def _read_local_upstream_tag(upstream_dir: Path) -> str:
    """读取上游仓库本地最近 tag（若有），失败返回空字符串。"""
    if not (upstream_dir / ".git").exists():
        return ""
    try:
        res = subprocess.run(
            [find_git_executable(), "-C", str(upstream_dir), "describe", "--tags", "--abbrev=0"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            return res.stdout.strip()
    except Exception:
        pass
    return ""


def _get_official_launcher_version(mac_config: MacBridgeConfig) -> str:
    """返回跟随官方正式发布版同步的启动器版本号。"""
    if mac_config.launcher_version:
        return mac_config.launcher_version
    return _read_local_upstream_tag(mac_config.upstream_path)


def _patch_app_utils(mac_config: MacBridgeConfig) -> None:
    from one_dragon.utils import app_utils

    def mac_start_one_dragon(restart: bool) -> None:
        env = os.environ.copy()
        subprocess.Popen([sys.executable, "-m", "zzz_mac", "launch"], env=env)
        if restart:
            sys.exit(0)

    app_utils.start_one_dragon = mac_start_one_dragon
    app_utils.get_exe_version = lambda _exe_path: _get_official_launcher_version(mac_config)
    app_utils.get_launcher_version = lambda: _get_official_launcher_version(mac_config)


def _patch_update_service(mac_config: MacBridgeConfig) -> None:
    """让启动器版本直接跟随官方正式发布版本，避免 macOS 弹窗要求下载 Windows .exe。"""
    from one_dragon.envs.update_service import UpdateService
    from one_dragon.utils.log_utils import log

    version_lock = threading.Lock()

    def mac_get_launcher_version_info(self, launcher_type):  # type: ignore[no-untyped-def]
        with version_lock:
            cached = self._launcher_version_cache.get(launcher_type)
            if cached is not None:
                return cached
            try:
                latest_stable, latest_beta = self.git_service.get_latest_tag()
            except Exception:
                log.error("获取最新启动器版本失败", exc_info=True)
                latest_stable, latest_beta = "", ""

            current_version = _get_official_launcher_version(mac_config)
            # macOS 端通过源码启动器直接运行上游代码，默认在无破坏性改动前提下直接跟随官方正式发布版。
            if latest_stable:
                if mac_config.launcher_version != latest_stable:
                    mac_config.launcher_version = latest_stable
                    with contextlib.suppress(Exception):
                        mac_config.save()
                current_version = latest_stable

            result = (current_version, latest_stable, latest_beta)
            self._launcher_version_cache[launcher_type] = result
            return result

    def mac_apply_staged_launcher_update(self, launcher_type, staging_dir: Path) -> None:  # type: ignore[no-untyped-def]
        # 避免将 Windows .exe 写入 upstream/；仅同步目标版本号并清理临时下载目录。
        target_tag = staging_dir.name
        if target_tag and target_tag != "latest":
            mac_config.launcher_version = target_tag
            with contextlib.suppress(Exception):
                mac_config.save()
        self._launcher_version_cache.pop(launcher_type, None)
        shutil.rmtree(staging_dir, ignore_errors=True)

    UpdateService.get_launcher_version_info = mac_get_launcher_version_info
    UpdateService.detect_installed_launcher_type = staticmethod(lambda: "launcher")
    UpdateService.is_launcher_installed = staticmethod(lambda launcher_type: launcher_type == "launcher")
    UpdateService.apply_staged_launcher_update = mac_apply_staged_launcher_update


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


def _patch_enter_game(mac_config: MacBridgeConfig) -> None:
    from zzz_od.operation.enter_game import auto_hdr, open_game

    auto_hdr.DisableAutoHDR.disable_auto_hdr = lambda self: self.round_success("macOS 无需调整 HDR")
    auto_hdr.EnableAutoHDR.enable_auto_hdr = lambda self: self.round_success("macOS 无需调整 HDR")

    def mac_open_game(self):
        app_path = playcover_app_path(mac_config.bundle_id)
        if app_path.is_dir():
            subprocess.Popen(["open", "-a", str(app_path)])
        else:
            subprocess.Popen(["open", "-b", mac_config.bundle_id])
        return self.round_success("已通过 PlayCover 启动绝区零", wait=5)

    open_game.OpenGame.open_game = mac_open_game


def _patch_context_controller(mac_config: MacBridgeConfig) -> None:
    from one_dragon.base.operation.application.application_run_context import (
        ApplicationRunContextStateEventEnum,
    )
    from zzz_od.context.zzz_context import ZContext

    from zzz_mac.playcover_controller import create_playcover_controller_class

    ZPlayCoverController = create_playcover_controller_class()

    def _bind_run_lifecycle(ctx: ZContext) -> None:
        if getattr(ctx, "_zzz_mac_lifecycle_bound", False):
            return
        bus = ctx.run_context.event_bus

        def _on_pause(_event) -> None:
            ctrl = getattr(ctx, "controller", None)
            if ctrl is not None and hasattr(ctrl, "on_run_pause"):
                ctrl.on_run_pause()

        def _on_resume(_event) -> None:
            ctrl = getattr(ctx, "controller", None)
            if ctrl is not None and hasattr(ctrl, "on_run_resume"):
                ctrl.on_run_resume()

        def _on_stop(_event) -> None:
            ctrl = getattr(ctx, "controller", None)
            if ctrl is not None and hasattr(ctrl, "on_run_stop"):
                ctrl.on_run_stop()

        bus.listen_event(ApplicationRunContextStateEventEnum.PAUSE, _on_pause)
        bus.listen_event(ApplicationRunContextStateEventEnum.RESUME, _on_resume)
        bus.listen_event(ApplicationRunContextStateEventEnum.STOP, _on_stop)
        bus.listen_event(ApplicationRunContextStateEventEnum.FINISHED, _on_stop)
        ctx._zzz_mac_lifecycle_bound = True  # type: ignore[attr-defined]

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
    from one_dragon_qt.view.setting.setting_custom_interface import SettingCustomInterface
    from one_dragon_qt.widgets.setting_card.multi_push_setting_card import MultiPushSettingCard
    from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
    from one_dragon_qt.widgets.setting_card.text_setting_card import TextSettingCard
    from PySide6.QtWidgets import QFileDialog
    from qfluentwidgets import FluentIcon, InfoBar, PushButton, SettingCardGroup
    from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface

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

    if getattr(SettingGameInterface.get_content_widget, "__zzz_mac_patched__", False):
        return
    orig_get_content = SettingGameInterface.get_content_widget

    def mac_get_content(self):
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
        addr_card.setValue(mac_config.maatools_address)

        def on_addr_changed(val: str) -> None:
            cleaned = val.strip()
            if not cleaned:
                return
            mac_config.maatools_address = cleaned
            mac_config.save()
            ctrl = getattr(self.ctx, "controller", None)
            if ctrl is not None and hasattr(ctrl, "maatools"):
                try:
                    from zzz_mac.maatools import MaaToolsClient

                    ctrl.maatools.close()
                    ctrl.maatools = MaaToolsClient(cleaned, allowed_bundle_ids=(mac_config.bundle_id,))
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
        auto_align_card.setValue(mac_config.auto_align_window, emit_signal=False)

        def on_auto_align(val: bool) -> None:
            mac_config.auto_align_window = bool(val)
            mac_config.save()

        auto_align_card.value_changed.connect(on_auto_align)
        pc_group.addSettingCard(auto_align_card)

        lock_size_card = SwitchSettingCard(
            icon=FluentIcon.PIN,
            title="对齐后锁定窗口尺寸",
            content="防止鼠标误拖改变窗口大小，仍可随时取消勾选恢复拖拽",
        )
        lock_size_card.setValue(mac_config.lock_size, emit_signal=False)

        def on_lock_size(val: bool) -> None:
            mac_config.lock_size = bool(val)
            mac_config.save()

        lock_size_card.value_changed.connect(on_lock_size)
        pc_group.addSettingCard(lock_size_card)

        align_btn = PushButton(text="一键对齐 1920×1080", icon=FluentIcon.FIT_PAGE, parent=self)
        reconnect_btn = PushButton(text="重连虚拟手柄", icon=FluentIcon.GAME, parent=self)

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

        align_btn.clicked.connect(on_align_clicked)
        reconnect_btn.clicked.connect(on_reconnect_clicked)
        action_card = MultiPushSettingCard(
            icon=FluentIcon.SETTING,
            title="PlayCover 插件快捷操作",
            content="需在 PlayCover 中加载 libZZZPlayCoverBridge.dylib 并在绝区零设置 → 输入切至「键鼠」PC UI",
            btn_list=[align_btn, reconnect_btn],
        )
        pc_group.addSettingCard(action_card)

        # 插到内容区最上方（HelpCard 之后）
        content_widget.v_layout.insertWidget(1, pc_group)
        return content_widget

    mac_get_content.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
    SettingGameInterface.get_content_widget = mac_get_content

    from zzz_od.gui import app as zzz_gui_app

    runner_cls = getattr(zzz_gui_app, "CheckVersionRunner", None)
    if runner_cls is not None and not getattr(runner_cls.run, "__zzz_mac_patched__", False):
        orig_runner_run = runner_cls.run

        def mac_check_version_run(self) -> None:
            with contextlib.suppress(Exception):
                self.ctx.update_service.get_launcher_version_info("launcher")
            orig_runner_run(self)

        mac_check_version_run.__zzz_mac_patched__ = True  # type: ignore[attr-defined]
        runner_cls.run = mac_check_version_run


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

    from one_dragon.utils import os_utils

    os_utils.set_work_dir(upstream_dir)

    _patch_cmd_utils()
    _patch_app_utils(cfg)
    _patch_update_service(cfg)
    _patch_clipboard()
    _patch_vgamepad_flag()
    _patch_button_listener(cfg)
    _patch_onnx_providers(cfg)
    _patch_enter_game(cfg)
    _patch_context_controller(cfg)

    if include_gui:
        _patch_overlay()
        _patch_frameless_offscreen_guard()
        _patch_gui_interfaces(cfg)

    _PATCHED = True
    _ACTIVE_CONFIG = cfg
    return cfg


def get_active_config() -> MacBridgeConfig | None:
    return _ACTIVE_CONFIG


def is_patched() -> bool:
    return _PATCHED

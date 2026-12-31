from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from test_bridge_client import FakeBridgeServer
from test_maatools import FakeMaaToolsServer

from zzz_mac.bridge_client import BridgeClient
from zzz_mac.config import MacBridgeConfig, get_project_root
from zzz_mac.maatools import TOUCH_PHASE_BEGAN, TOUCH_PHASE_ENDED, MaaToolsClient
from zzz_mac.patches import apply_runtime_patches
from zzz_mac.upstream import inspect_upstream


def _upstream_dir() -> Path:
    return get_project_root() / "upstream"


@pytest.mark.skipif(not (_upstream_dir() / "src").is_dir(), reason="upstream/ 尚未拉取")
def test_runtime_patches_keep_upstream_clean_and_wire_playcover_controller(tmp_path: Path) -> None:
    endpoint = tmp_path / "endpoint.json"
    bridge_srv = FakeBridgeServer(endpoint, desktop_ready=True)
    maatools_srv = FakeMaaToolsServer(width=1280, height=720)

    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address=maatools_srv.address,
        input_mode="pc",
        gamepad_profile="xbox",
        auto_align_window=True,
        upstream_dir=str(_upstream_dir()),
        config_path=tmp_path / "mac_bridge.yml",
    )
    apply_runtime_patches(cfg, include_gui=False)

    from one_dragon.base.geometry.point import Point
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.controller.zzz_pc_controller import ZPcController

    ctx = ZContext()
    ctx.init_controller()
    ctrl = ctx.controller
    assert isinstance(ctrl, ZPcController)

    # 注入指向测试服务器的 client
    ctrl.maatools = MaaToolsClient(maatools_srv.address, allowed_bundle_ids=("com.miHoYo.Nap",))
    ctrl.bridge = BridgeClient(endpoint)
    ctrl.game_win.maatools = ctrl.maatools
    ctrl.game_win.bridge = ctrl.bridge
    ctrl.desktop_controller.bridge = ctrl.bridge
    ctrl.xbox_controller.bridge = ctrl.bridge
    ctrl.xbox_controller.pad._bridge = ctrl.bridge
    ctrl.ds4_controller.bridge = ctrl.bridge
    ctrl.ds4_controller.pad._bridge = ctrl.bridge

    try:
        assert ctrl.init_before_context_run() is True
        assert ctrl.is_game_window_ready is True

        # 1. 抓图应自动从 1280x720 缩放到上游标准的 1920x1080 RGB
        frame = ctrl.get_screenshot()
        assert frame is not None
        assert frame.shape == (1080, 1920, 3)
        assert tuple(int(v) for v in frame[0, 0]) == (10, 20, 30)

        # 2. PC 模式下点击走插件原生 Unity 鼠标注入（归一化坐标 (0.5, 0.5)），可选 LeftAlt 解锁光标
        assert ctrl.click(Point(960, 540), press_time=0.01, pc_alt=True) is True
        assert any(
            c.get("op") == "mouse_button"
            and c.get("button") == 0
            and c.get("down") is True
            and abs(c.get("nx", 0) - 0.5) < 1e-3
            and abs(c.get("ny", 0) - 0.5) < 1e-3
            for c in bridge_srv.commands
        )
        assert any(c.get("op") == "key" and c.get("key") == "left_alt" and c.get("down") is True for c in bridge_srv.commands)
        assert any(c.get("op") == "key" and c.get("key") == "left_alt" and c.get("down") is False for c in bridge_srv.commands)

        # 3. PC 模式下战斗按键、滚轮与视角转动走插件原生键鼠 RPC
        ctrl.dodge()
        ctrl.scroll(2, Point(960, 540))
        ctrl.move_mouse_relative(50, 0)
        assert any(c.get("op") == "key" and c.get("key") == "shift" for c in bridge_srv.commands)
        assert any(c.get("op") == "mouse_scroll" and c.get("dy", 0) < 0 for c in bridge_srv.commands)
        assert any(c.get("op") == "mouse_delta" and c.get("dx", 0) > 0 for c in bridge_srv.commands)

        # 4. 切至 hybrid 模式后，带 gamepad_key 的点击与视角转向走插件虚拟手柄，普通 UI 点击仍走插件鼠标
        ctrl.mac_config.input_mode = "hybrid"
        ctrl._apply_input_mode()
        assert ctrl.click(Point(120, 60), gamepad_key="menu") is True
        ctrl.move_mouse_relative(50, 0)
        assert any(c.get("op") == "gamepad_key" and c.get("key") == "xbox_start" for c in bridge_srv.commands)
        assert any(c.get("op") == "gamepad_stick" and c.get("side") == "right" for c in bridge_srv.commands)

        # 5. 切至 touch 回退模式时，应使用 UIWindow * ui_native_scale 坐标映射到 MaaTools TUCH
        ctrl.mac_config.input_mode = "touch"
        assert ctrl.click(Point(960, 540), press_time=0.01) is True
        expected_tx = round(0.5 * 1247 * 1.54)
        expected_ty = round(0.5 * 702 * 1.54)
        assert maatools_srv.wait_until(
            lambda: (TOUCH_PHASE_ENDED, expected_tx, expected_ty) in maatools_srv.touches
        )
        assert (TOUCH_PHASE_BEGAN, expected_tx, expected_ty) in maatools_srv.touches

        # 6. 验证 unlisten_all_event 不会因监听回调缺少 __self__ 报错，且停止事件正常释放连接
        from one_dragon.base.operation.application.application_run_context import (
            ApplicationRunContextStateEventEnum,
        )

        ctx.run_context.event_bus.unlisten_all_event(object())
        ctx.run_context.event_bus.dispatch_event(ApplicationRunContextStateEventEnum.STOP, None)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and (
            ctrl.bridge.connected or not any(c.get("op") == "end" for c in bridge_srv.commands)
        ):
            time.sleep(0.01)
        assert any(c.get("op") == "end" for c in bridge_srv.commands)
        assert ctrl.bridge.connected is False

        # 7. 启动器版本应显示当前 mac 版本，并彻底屏蔽 Windows .exe 启动器更新提示
        from one_dragon.utils import app_utils

        from zzz_mac import __version__ as mac_ver

        expected_ver = f"mac-{mac_ver}"
        ctx.update_service._launcher_version_cache.clear()
        info = ctx.update_service.get_launcher_version_info("launcher")
        assert info == (expected_ver, expected_ver, expected_ver)
        assert app_utils.get_launcher_version() == expected_ver
        assert ctx.update_service.is_launcher_update_available() is False

        # 8. macOS 系统语言检测应读取 CoreFoundation 首选语言，而非被 LANG=en_US 误判为英文
        from one_dragon.utils import i18_utils

        i18_utils.detect_and_set_default_language()
        assert i18_utils.get_default_lang() in ("zh", "en")
        if i18_utils.get_default_lang() == "zh":
            assert i18_utils.gt("游戏设置") == "游戏设置"

        # 9. 进程音频捕获模块应替换为 macOS CoreAudio Process Tap（不触发 Win32 _GUID 报错）
        from one_dragon.utils.process_audio_capture import (
            ProcessAudioCapture,
            ProcessAudioCaptureError,
            get_pid_by_hwnd,
            is_process_audio_capture_supported,
        )

        assert issubclass(ProcessAudioCaptureError, RuntimeError)
        assert ProcessAudioCapture is not None
        assert is_process_audio_capture_supported() is True
        hwnd = ctrl.game_win.get_hwnd()
        assert isinstance(hwnd, int) and hwnd > 0
        assert get_pid_by_hwnd(hwnd) == hwnd

        # 10. 上游仓库在整套导入与运行期间保持一字节未改
        st = inspect_upstream(_upstream_dir())
        assert st.is_clean is True, f"upstream 工作区被意外修改: {st.dirty_files}"
    finally:
        ctrl.cleanup_after_app_shutdown()
        ctx.after_app_shutdown()
        bridge_srv.close()
        maatools_srv.close()


@pytest.mark.skipif(not (_upstream_dir() / "src").is_dir(), reason="upstream/ 尚未拉取")
def test_gui_patch_and_overlay_disabled_offscreen(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(_upstream_dir()),
        config_path=tmp_path / "mac_bridge.yml",
    )
    apply_runtime_patches(cfg, include_gui=True)

    from one_dragon_qt.overlay.utils import win32_utils
    from one_dragon_qt.widgets.notice_card import BannerImageLoader, DataFetcher
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QApplication
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.gui.app import AppWindow, _init_error
    from zzz_od.gui.view.one_dragon.zzz_one_dragon_run_interface import ZOneDragonRunInterface
    from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface

    # 离屏单测禁止公告卡片发起真实公网下载线程，避免 QThread 析构竞态
    monkeypatch.setattr(DataFetcher, "start", lambda _self, *_args, **_kwargs: None)
    monkeypatch.setattr(BannerImageLoader, "start", lambda _self, *_args, **_kwargs: None)

    assert _init_error is None
    assert win32_utils.is_windows_build_supported(19041) is False

    app = QApplication.instance() or QApplication([])
    ctx = ZContext()
    ctx.init_controller()
    win = AppWindow(ctx)
    # 立即停止无 parent 的 2s 延迟启动定时器，防止后续测试处理事件时触发 WelcomeDialog 崩溃
    if hasattr(win, "_launch_timer"):
        win._launch_timer.stop()
    sgi = SettingGameInterface(ctx)
    content = sgi.get_content_widget()
    assert content is not None
    od_run = ZOneDragonRunInterface(ctx)
    assert od_run.get_widget_at_top() is not None
    assert "绝区零" in win.windowTitle() or "Zenless Zone Zero" in win.windowTitle()
    win.close()
    extra_threads = [
        t
        for t in (getattr(win, "_check_version_runner", None),)
        if isinstance(t, QThread)
    ]
    for thread in extra_threads:
        thread.requestInterruption()
        thread.quit()
        thread.wait(5000)
    for widget in (win, sgi, od_run):
        for thread in widget.findChildren(QThread):
            if hasattr(thread, "stop"):
                thread.stop()
            thread.requestInterruption()
            thread.quit()
            thread.wait(5000)
        widget.deleteLater()
    ctx.after_app_shutdown()
    app.processEvents()

    st = inspect_upstream(_upstream_dir())
    assert st.is_clean is True, f"upstream 工作区被意外修改: {st.dirty_files}"


@pytest.mark.skipif(not (_upstream_dir() / "src").is_dir(), reason="upstream/ 尚未拉取")
def test_roundmenu_and_flyout_combobox_close_does_not_segfault(tmp_path: Path) -> None:
    """回归测试：修复前 ComboBox/RoundMenu 关闭销毁时因临时 QFusionStyle 悬空指针直接 SIGSEGV。"""
    import gc

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(_upstream_dir()),
        config_path=tmp_path / "mac_bridge.yml",
    )
    apply_runtime_patches(cfg, include_gui=True)

    from one_dragon_qt.widgets.app_setting.app_notify_setting_flyout import (
        AppNotifySettingFlyout,
    )
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QWidget
    from qfluentwidgets import ComboBox, RoundMenu
    from zzz_od.context.zzz_context import ZContext

    app = QApplication.instance() or QApplication([])
    host = QWidget()
    host.show()

    # 1. ComboBox 下拉菜单聚焦后选择并关闭（原 100% 复现 SIGSEGV 路径）
    cb = ComboBox(host)
    cb.addItems(["选项 A", "选项 B", "选项 C"])
    cb._showComboMenu()
    gc.collect()
    assert cb.dropMenu is not None
    cb.dropMenu.view.setFocus()
    cb.dropMenu._onItemClicked(cb.dropMenu.view.item(1))
    app.processEvents()
    gc.collect()
    app.processEvents()

    # 2. 多级 RoundMenu 子菜单选择并关闭（WA_DeleteOnClose）
    root_menu = RoundMenu(parent=host)
    root_menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    sub_menu = RoundMenu("子菜单", parent=root_menu)
    triggered: list[str] = []
    act = QAction("子项 1", sub_menu)
    act.triggered.connect(lambda _checked=False: triggered.append("ok"))
    sub_menu.addAction(act)
    root_menu.addMenu(sub_menu)
    root_menu.exec(QPoint(20, 20), ani=False)
    sub_menu.exec(QPoint(80, 20), ani=False)
    gc.collect()
    sub_menu.view.setFocus()
    sub_menu._onItemClicked(sub_menu.view.item(0))
    app.processEvents()
    gc.collect()
    app.processEvents()
    assert triggered == ["ok"]

    # 3. 任务通知设置弹出框（TeachingTip -> AppNotifySettingFlyout -> ComboBox）
    ctx = ZContext()
    ctx.init_controller()
    tip = AppNotifySettingFlyout.show_flyout(ctx, "mail", "邮件", host, parent=host)
    flyout = tip.view
    flyout.lifecycle_opt.combo_box._showComboMenu()
    gc.collect()
    drop = flyout.lifecycle_opt.combo_box.dropMenu
    assert drop is not None
    drop.view.setFocus()
    drop._onItemClicked(drop.view.item(0))
    app.processEvents()
    tip.close()
    app.processEvents()
    gc.collect()
    app.processEvents()

    host.close()
    host.deleteLater()
    ctx.after_app_shutdown()
    app.processEvents()


def test_operation_event_bus_cleanup_releases_completed_and_failed_ops(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回归测试：Operation 执行结束或初始化异常后应解除 run_context.event_bus 监听，防止实例与截图泄漏。"""
    import gc
    import weakref

    from zzz_mac.paths import APP_NAME

    upstream_dir = _upstream_dir()
    if not (upstream_dir / "src").is_dir():
        upstream_dir = Path.home() / "Library" / "Application Support" / APP_NAME / "upstream"
    if not (upstream_dir / "src").is_dir():
        pytest.skip("本地与用户数据目录均未找到 upstream/src")

    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(upstream_dir),
        config_path=tmp_path / "mac_bridge.yml",
    )
    apply_runtime_patches(cfg, include_gui=False)

    import numpy as np
    from one_dragon.base.operation import operation as od_operation
    from one_dragon.base.operation.application.application_run_context import (
        ApplicationRunContextStateEnum,
        ApplicationRunContextStateEventEnum,
    )
    from one_dragon.base.operation.operation import Operation
    from one_dragon.base.operation.operation_node import operation_node
    from zzz_od.context.zzz_context import ZContext

    # 避免 pytest 的 LogCaptureHandler 缓存 exc_info 异常栈帧（含 frame.f_locals['self']）干扰 GC 断言
    monkeypatch.setattr(od_operation.log, "error", lambda *_args, **_kwargs: None)

    class _DummyOp(Operation):
        def __init__(self, ctx: ZContext, *, fail_init: bool = False) -> None:
            super().__init__(ctx, op_name="dummy_cleanup_op", need_check_game_win=False)
            self._fail_init = fail_init

        def handle_init(self) -> None:
            self.last_screenshot = np.zeros((1080, 1920, 3), dtype=np.uint8)
            if self._fail_init:
                raise RuntimeError("boom in handle_init")

        @operation_node(name="done", is_start_node=True, screenshot_before_round=False)
        def done_node(self):
            return self.round_success()

    ctx = ZContext()
    ctx.init_controller()
    bus = ctx.run_context.event_bus
    base_pause = len(bus.callbacks.get(ApplicationRunContextStateEventEnum.PAUSE, []))
    base_resume = len(bus.callbacks.get(ApplicationRunContextStateEventEnum.RESUME, []))

    refs: list[weakref.ReferenceType[Operation]] = []
    ctx.run_context._run_state = ApplicationRunContextStateEnum.RUNNING
    try:
        for i in range(10):
            op = _DummyOp(ctx, fail_init=(i % 3 == 0))
            refs.append(weakref.ref(op))
            res = op.execute()
            assert res.success is (i % 3 != 0)
            del op

        gc.collect()
        assert len(bus.callbacks.get(ApplicationRunContextStateEventEnum.PAUSE, [])) == base_pause
        assert len(bus.callbacks.get(ApplicationRunContextStateEventEnum.RESUME, [])) == base_resume
        assert all(r() is None for r in refs)
    finally:
        ctx.run_context._run_state = ApplicationRunContextStateEnum.STOP
        ctx.after_app_shutdown()


def test_fault_interface_patch_reveals_archive_in_finder_with_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import sys
    import types
    from types import SimpleNamespace

    from PySide6.QtCore import QProcess, QUrl
    from PySide6.QtGui import QDesktopServices

    from zzz_mac import patches

    class _FakeFaultCard:
        def __init__(self, archive_path: str) -> None:
            self._view = SimpleNamespace(archive_path=archive_path)

        def window(self):
            return None

        def _open_archive_dir(self) -> None:
            raise AssertionError("应已被 macOS Finder 补丁替换")

    mod_i18 = types.ModuleType("one_dragon.utils.i18_utils")
    mod_i18.gt = lambda text: text  # type: ignore[attr-defined]
    mod_fault = types.ModuleType("zzz_od.gui.view.fault.fault_interface")
    mod_fault.FaultCard = _FakeFaultCard  # type: ignore[attr-defined]

    for name, mod in (
        ("one_dragon", types.ModuleType("one_dragon")),
        ("one_dragon.utils", types.ModuleType("one_dragon.utils")),
        ("one_dragon.utils.i18_utils", mod_i18),
        ("zzz_od", types.ModuleType("zzz_od")),
        ("zzz_od.gui", types.ModuleType("zzz_od.gui")),
        ("zzz_od.gui.view", types.ModuleType("zzz_od.gui.view")),
        ("zzz_od.gui.view.fault", types.ModuleType("zzz_od.gui.view.fault")),
        ("zzz_od.gui.view.fault.fault_interface", mod_fault),
    ):
        monkeypatch.setitem(sys.modules, name, mod)

    patches._patch_fault_interface()
    assert getattr(_FakeFaultCard._open_archive_dir, "__zzz_mac_patched__", False) is True

    archive = tmp_path / "fault.zip"
    archive.write_bytes(b"zip")
    card = _FakeFaultCard(str(archive))

    detached_calls: list[tuple[str, list[str]]] = []
    open_urls: list[QUrl] = []

    monkeypatch.setattr(
        QProcess,
        "startDetached",
        staticmethod(lambda prog, args: (detached_calls.append((prog, list(args))) or True, 123)),
    )
    monkeypatch.setattr(
        QDesktopServices,
        "openUrl",
        staticmethod(lambda url: open_urls.append(url) or True),
    )

    card._open_archive_dir()
    assert detached_calls == [("/usr/bin/open", ["-R", str(archive.absolute())])]
    assert open_urls == []

    # open -R 启动失败时回退到打开归档所在目录
    monkeypatch.setattr(QProcess, "startDetached", staticmethod(lambda _prog, _args: (False, 0)))
    card._open_archive_dir()
    assert len(open_urls) == 1
    assert open_urls[0].toLocalFile() == str(archive.parent.absolute())

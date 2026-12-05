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

        # 6. 任务停止事件应自动调用 bridge.end() 释放按键并断开独占连接
        from one_dragon.base.operation.application.application_run_context import (
            ApplicationRunContextStateEventEnum,
        )

        ctx.run_context.event_bus.dispatch_event(ApplicationRunContextStateEventEnum.STOP, None)
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and (
            ctrl.bridge.connected or not any(c.get("op") == "end" for c in bridge_srv.commands)
        ):
            time.sleep(0.01)
        assert any(c.get("op") == "end" for c in bridge_srv.commands)
        assert ctrl.bridge.connected is False

        # 7. 启动器版本应自动跟随官方正式发布版 tag，不再提示下载 Windows .exe 启动器
        from one_dragon.utils import app_utils

        ctx.git_service.get_latest_tag = lambda: ("v9.8.7", "v9.9.0-beta.1")
        ctx.update_service._launcher_version_cache.clear()
        info = ctx.update_service.get_launcher_version_info("launcher")
        assert info == ("v9.8.7", "v9.8.7", "v9.9.0-beta.1")
        assert app_utils.get_launcher_version() == "v9.8.7"
        assert ctx.update_service.is_launcher_update_available() is False
        reloaded_cfg = MacBridgeConfig.load(tmp_path / "mac_bridge.yml")
        assert reloaded_cfg.launcher_version == "v9.8.7"

        # 8. 上游仓库在整套导入与运行期间保持一字节未改
        st = inspect_upstream(_upstream_dir())
        assert st.is_clean is True, f"upstream 工作区被意外修改: {st.dirty_files}"
    finally:
        ctrl.cleanup_after_app_shutdown()
        ctx.after_app_shutdown()
        bridge_srv.close()
        maatools_srv.close()


@pytest.mark.skipif(not (_upstream_dir() / "src").is_dir(), reason="upstream/ 尚未拉取")
def test_gui_patch_and_overlay_disabled_offscreen(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(_upstream_dir()),
        config_path=tmp_path / "mac_bridge.yml",
    )
    apply_runtime_patches(cfg, include_gui=True)

    from one_dragon_qt.overlay.utils import win32_utils
    from PySide6.QtCore import QThread
    from PySide6.QtWidgets import QApplication
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.gui.app import AppWindow, _init_error
    from zzz_od.gui.view.setting.setting_game_interface import SettingGameInterface

    assert _init_error is None
    assert win32_utils.is_windows_build_supported(19041) is False

    app = QApplication.instance() or QApplication([])
    ctx = ZContext()
    ctx.init_controller()
    win = AppWindow(ctx)
    sgi = SettingGameInterface(ctx)
    content = sgi.get_content_widget()
    assert content is not None
    assert "绝区零" in win.windowTitle()
    win.close()
    for thread in win.findChildren(QThread):
        if hasattr(thread, "stop"):
            thread.stop()
        thread.quit()
        thread.wait(5000)
    win.deleteLater()
    ctx.after_app_shutdown()
    app.processEvents()

    st = inspect_upstream(_upstream_dir())
    assert st.is_clean is True, f"upstream 工作区被意外修改: {st.dirty_files}"

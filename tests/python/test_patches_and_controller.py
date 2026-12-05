from __future__ import annotations

import os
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
    bridge_srv = FakeBridgeServer(endpoint)
    maatools_srv = FakeMaaToolsServer(width=1280, height=720)

    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address=maatools_srv.address,
        gamepad_profile="xbox",
        auto_align_window=True,
        upstream_dir=str(_upstream_dir()),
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

        # 2. 坐标点击应从 1920x1080 等比映射到 1280x720 的 MaaTools 坐标 (960,540)->(640,360)
        assert ctrl.click(Point(960, 540), press_time=0.01) is True
        assert maatools_srv.wait_until(lambda: (TOUCH_PHASE_ENDED, 640, 360) in maatools_srv.touches)
        assert (TOUCH_PHASE_BEGAN, 640, 360) in maatools_srv.touches
        assert (TOUCH_PHASE_ENDED, 640, 360) in maatools_srv.touches

        # 3. 带 gamepad_key 的点击走插件虚拟手柄而非触控
        touch_count_before = len(maatools_srv.touches)
        assert ctrl.click(Point(120, 60), gamepad_key="menu") is True
        assert len(maatools_srv.touches) == touch_count_before
        assert any(c.get("op") == "gamepad_key" and c.get("key") == "xbox_start" for c in bridge_srv.commands)

        # 4. 战斗按键与右摇杆转向走插件虚拟手柄
        ctrl.dodge()
        ctrl.move_mouse_relative(50, 0)
        assert any(c.get("op") == "gamepad_stick" and c.get("side") == "right" for c in bridge_srv.commands)

        # 5. 上游仓库在整套导入与运行期间保持一字节未改
        st = inspect_upstream(_upstream_dir())
        assert st.is_clean is True, f"upstream 工作区被意外修改: {st.dirty_files}"
    finally:
        ctrl.cleanup_after_app_shutdown()
        ctx.after_app_shutdown()
        bridge_srv.close()
        maatools_srv.close()


@pytest.mark.skipif(not (_upstream_dir() / "src").is_dir(), reason="upstream/ 尚未拉取")
def test_gui_patch_and_overlay_disabled_offscreen() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(_upstream_dir()),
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

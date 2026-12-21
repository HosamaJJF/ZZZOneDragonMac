from __future__ import annotations

import contextlib
import logging
import math
import time
from typing import TYPE_CHECKING

import cv2
from cv2.typing import MatLike

from zzz_mac.bridge_client import BridgeClient, BridgeError
from zzz_mac.config import MacBridgeConfig
from zzz_mac.game_lifecycle import close_playcover_game
from zzz_mac.maatools import MaaToolsClient, MaaToolsError
from zzz_mac.playcover_gamepad import PlayCoverGamepadController
from zzz_mac.playcover_keyboard import PlayCoverDesktopKeyboardController
from zzz_mac.playcover_window import PlayCoverGameWindow

if TYPE_CHECKING:
    from one_dragon.base.controller.drag_timing import DragTiming
    from one_dragon.base.geometry.point import Point
    from zzz_od.config.game_config import GameConfig

logger = logging.getLogger("zzz_mac.controller")


class _NoopScreenshotController:
    """兼容上游 B 服登录流程对 screenshot_controller.init_screenshot 的调用。"""

    def init_screenshot(self, _method: str) -> None:
        return None

    def cleanup(self) -> None:
        return None


def create_playcover_controller_class():
    """延迟构造继承自上游 ZPcController 的类（确保 isinstance(ctrl, ZPcController) 成立）。"""
    from one_dragon.base.controller.controller_base import ControllerBase
    from zzz_od.controller.zzz_pc_controller import ZPcController

    class ZPlayCoverController(ZPcController):
        """面向 macOS PlayCover（MaaTools 截图 + Unidesk PC 键鼠/虚拟手柄插件）的绝区零控制器。"""

        def __init__(
            self,
            game_config: GameConfig,
            mac_config: MacBridgeConfig,
            standard_width: int = 1920,
            standard_height: int = 1080,
            maatools: MaaToolsClient | None = None,
            bridge: BridgeClient | None = None,
        ) -> None:
            ControllerBase.__init__(self)
            self.standard_width: int = standard_width
            self.standard_height: int = standard_height
            self.game_config: GameConfig = game_config
            self.mac_config: MacBridgeConfig = mac_config

            self.maatools: MaaToolsClient = maatools or MaaToolsClient(
                mac_config.maatools_address,
                allowed_bundle_ids=(mac_config.bundle_id,),
            )
            self.bridge: BridgeClient = bridge or BridgeClient(mac_config.endpoint_path)
            self.game_win: PlayCoverGameWindow = PlayCoverGameWindow(
                self.maatools,
                self.bridge,
                standard_width=standard_width,
                standard_height=standard_height,
            )

            self.desktop_controller = PlayCoverDesktopKeyboardController(self.bridge)
            self.xbox_controller = PlayCoverGamepadController(self.bridge, profile="xbox")
            self.ds4_controller = PlayCoverGamepadController(self.bridge, profile="ds4")
            self.btn_controller = self.desktop_controller
            self.keyboard_controller = self.desktop_controller
            self.screenshot_controller = _NoopScreenshotController()
            self.screenshot_method = "maatools"

            self.background_mode: bool = False
            self.mouse_flash_duration: float = 0.0
            self._game_input_mode: str = "keyboard"
            self.is_moving: bool = False
            self._screenshot_count: int = 0
            self._input_action_count: int = 0

            self._apply_input_mode()

        def get_activity_snapshot(self) -> dict[str, int]:
            """返回控制器累计截屏与输入次数（供无头静默期心跳诊断使用）。"""
            return {
                "screenshots": self._screenshot_count,
                "inputs": self._input_action_count,
            }

        def _selected_profile(self) -> str:
            cfg_type = getattr(self.game_config, "background_gamepad_type", None)
            if cfg_type in ("xbox", "ds4"):
                return cfg_type
            return self.mac_config.gamepad_profile

        def _apply_gamepad_profile(self, profile: str) -> None:
            if profile == "ds4":
                self.btn_controller = self.ds4_controller
                self.btn_controller.set_key_press_time(self.game_config.ds4_key_press_time)
            else:
                profile = "xbox"
                self.btn_controller = self.xbox_controller
                self.btn_controller.set_key_press_time(self.game_config.xbox_key_press_time)
            self.background_mode = True
            self._game_input_mode = "gamepad"
            self.action_keys = self.game_config.get_action_keys(profile)
            self.gamepad_action_keys = self.game_config.get_gamepad_action_keys(profile)
            if self.bridge.connected:
                with contextlib.suppress(BridgeError):
                    self.bridge.set_profile(profile)

        def _apply_desktop_kbm_mode(self) -> None:
            self.btn_controller = self.desktop_controller
            self.keyboard_controller = self.desktop_controller
            self.background_mode = False
            self._game_input_mode = "keyboard"
            self.action_keys = self.game_config.get_action_keys("keyboard")
            self.gamepad_action_keys = self.game_config.get_gamepad_action_keys(
                self._selected_profile()
            )

        def _apply_input_mode(self) -> None:
            if self.mac_config.input_mode == "hybrid":
                self._apply_gamepad_profile(self._selected_profile())
            else:
                self._apply_desktop_kbm_mode()

        def _ensure_desktop_ready(self) -> bool:
            if self.mac_config.input_mode == "touch":
                return False
            if not self.bridge.connected:
                return False
            if self.bridge.desktop_ready:
                return True
            with contextlib.suppress(Exception):
                self.bridge.status()
            return self.bridge.desktop_ready

        def sync_game_config(self, game_config: GameConfig) -> None:
            self.game_config = game_config
            self._apply_input_mode()

        def enable_xbox(self) -> None:
            if self.mac_config.input_mode == "hybrid":
                self._apply_gamepad_profile("xbox")
            else:
                self._apply_desktop_kbm_mode()

        def enable_ds4(self) -> None:
            if self.mac_config.input_mode == "hybrid":
                self._apply_gamepad_profile("ds4")
            else:
                self._apply_desktop_kbm_mode()

        def enable_keyboard(self) -> None:
            self._apply_desktop_kbm_mode()

        def enable_foreground_mode(self) -> None:
            # PlayCover 插件在 PC 键鼠模式下同样支持纯后台注入，不抢焦点。
            self._apply_desktop_kbm_mode()

        def enable_background_mode(self, gamepad_type: str = "xbox") -> None:
            if self.mac_config.input_mode == "hybrid":
                self._apply_gamepad_profile(gamepad_type)
            else:
                # 在 PlayCover 上即使上游勾选了“后台模式”，默认仍走 Unidesk PC 键鼠后台注入，
                # 避免切入 iOS 屏蔽点击的手柄模式。
                self._apply_desktop_kbm_mode()

        def init_game_win(self) -> bool:
            try:
                if not self.maatools.connected:
                    self.maatools.connect()
            except (MaaToolsError, OSError, TimeoutError) as exc:
                logger.warning("连接 MaaTools(%s) 失败: %s", self.maatools.address, exc)
                return False

            try:
                if not self.bridge.connected:
                    self.bridge.connect()
                if self.mac_config.input_mode == "hybrid":
                    self.bridge.set_profile(self._selected_profile())
                if self.mac_config.auto_align_window:
                    self.align_game_window()
                self.bridge.status()
            except (BridgeError, OSError, TimeoutError) as exc:
                logger.warning("连接 PlayCover 插件失败（仅 MaaTools 截图/触控可用）: %s", exc)

            return self.maatools.connected

        def align_game_window(self, *, close_if_newly_connected: bool = False) -> dict | None:
            """在 PlayCover 可调整大小模式下将窗口精确对齐到目标 16:9 分辨率。"""
            was_connected = self.bridge.connected
            if not was_connected:
                self.bridge.connect()
            try:
                resp = self.bridge.align_window(
                    width=self.mac_config.target_width,
                    height=self.mac_config.target_height,
                    mode=self.mac_config.resize_mode,
                    lock_aspect=self.mac_config.lock_aspect,
                    lock_size=self.mac_config.lock_size,
                )
                if self.maatools.connected:
                    time.sleep(0.15)
                    with contextlib.suppress(Exception):
                        self.maatools.refresh_size()
                return resp
            finally:
                if close_if_newly_connected and not was_connected:
                    self.bridge.close()

        def ensure_session_active(self) -> None:
            """在游戏刚启动并连上插件后确保自动化会话处于激活态。"""
            if self.bridge.connected:
                with contextlib.suppress(BridgeError):
                    self.bridge.begin()

        def init_before_context_run(self) -> bool:
            self._apply_input_mode()
            ready = self.init_game_win()
            if ready:
                self.ensure_session_active()
            else:
                logger.info("游戏窗口尚未就绪，后续将由自动启动流程打开并进入游戏")
            # 与上游 PcControllerBase 一致：即便游戏尚未打开也返回 True，
            # 让 Operation 的 check_game_window -> OpenAndEnterGame 正常触发自动启动。
            return True

        def on_run_pause(self) -> None:
            """任务暂停时释放自动化注入的按键，保持人工随时可介入。"""
            self.desktop_controller.reset()
            self.xbox_controller.reset()
            if self.bridge.connected:
                with contextlib.suppress(Exception):
                    self.bridge.end()

        def on_run_resume(self) -> None:
            """任务恢复时重新进入自动化会话（不锁定玩家物理键鼠）。"""
            if self.bridge.connected:
                with contextlib.suppress(Exception):
                    self.bridge.begin()

        def on_run_stop(self) -> None:
            """任务停止或结束时释放所有注入按键并断开插件独占连接。"""
            self.on_run_pause()
            self.bridge.close()

        def cleanup_after_app_shutdown(self) -> None:
            self.on_run_stop()
            self.maatools.close()

        def active_window(self) -> None:
            # 后台插件注入无需强抢前台焦点；保持窗口状态有效即可。
            return None

        def set_window_title(self, new_title: str) -> None:
            self.game_win.update_win_title(new_title)

        @property
        def is_game_window_ready(self) -> bool:
            return self.game_win.is_win_valid

        def get_screenshot(self, independent: bool = False) -> MatLike | None:
            if not self.maatools.connected:
                self.maatools.connect()
            img = self.maatools.screencap_rgb()
            if img is None or img.size == 0:
                return None
            h, w = img.shape[:2]
            if (w, h) != (self.standard_width, self.standard_height):
                interp = cv2.INTER_AREA if w > self.standard_width else cv2.INTER_LINEAR
                img = cv2.resize(img, (self.standard_width, self.standard_height), interpolation=interp)
            self._screenshot_count += 1
            return img

        def btn_tap(self, key: str) -> None:
            self._input_action_count += 1
            self.btn_controller.tap(key)

        def btn_press(self, key: str, press_time: float | None = None) -> None:
            self._input_action_count += 1
            self.btn_controller.press(key, press_time)

        def btn_release(self, key: str) -> None:
            self._input_action_count += 1
            self.btn_controller.release(key)

        def _ensure_gamepad_mode(self) -> None:
            self._game_input_mode = "gamepad"

        def _ensure_mouse_mode(self) -> bool:
            self._game_input_mode = "keyboard"
            return True

        def _send_activate(self) -> bool:
            return True

        def click(
            self,
            pos: Point | None = None,
            press_time: float = 0.05,
            pc_alt: bool = False,
            gamepad_key: str | None = None,
        ) -> bool:
            self._input_action_count += 1
            # 1. 混用模式下优先使用手柄快捷键（如打开菜单/地图/快捷手册）
            if self.mac_config.input_mode == "hybrid" and gamepad_key and self.bridge.connected:
                raw_keys = self.gamepad_action_keys.get(gamepad_key, [])
                if raw_keys:
                    if len(raw_keys) == 1:
                        self.btn_controller.tap(raw_keys[0])
                    else:
                        self.btn_controller.tap_combo(raw_keys)
                    return True

            # 2. Unidesk PC 模式：通过插件在后台向 Unity InputSystem/Legacy 注入原生鼠标点击
            if self._ensure_desktop_ready():
                norm: tuple[float, float] | None = None
                if pos is not None:
                    norm = self.game_win.get_normalized_pos(pos)
                    if norm is None:
                        logger.error("点击坐标超出标准窗口范围: %s", pos)
                        return False
                try:
                    if pc_alt:
                        self.bridge.set_desktop_key("left_alt", True)
                        time.sleep(0.15)
                    try:
                        if norm is not None:
                            nx, ny = norm
                            self.bridge.mouse_move(nx, ny)
                            time.sleep(0.015)
                            self.bridge.mouse_button(0, True, nx=nx, ny=ny)
                            time.sleep(max(0.03, press_time))
                            self.bridge.mouse_button(0, False, nx=nx, ny=ny)
                        else:
                            self.bridge.mouse_button(0, True)
                            time.sleep(max(0.03, press_time))
                            self.bridge.mouse_button(0, False)
                    finally:
                        if pc_alt and self.bridge.connected:
                            with contextlib.suppress(Exception):
                                self.bridge.set_desktop_key("left_alt", False)
                    return True
                except Exception as exc:
                    logger.error("插件 PC 鼠标点击失败: %s", exc)
                    return False

            # 3. 回退：触屏模式下通过 MaaTools TUCH 注入（使用修正后的 UIWindow 坐标映射）
            if pos is None:
                return False
            scaled = self.game_win.get_maatools_touch_pos(pos)
            if scaled is None:
                logger.error("点击坐标超出标准窗口范围: %s", pos)
                return False
            try:
                self.maatools.click(int(scaled.x), int(scaled.y), press_time=max(0.03, press_time))
                return True
            except Exception as exc:
                logger.error("MaaTools 点击失败: %s", exc)
                return False

        def drag_to(
            self,
            end: Point,
            start: Point | None = None,
            duration: float = 0.5,
            *,
            timing: DragTiming | None = None,
        ) -> None:
            self._input_action_count += 1
            if start is None:
                start = self.center_point

            press_wait = 0.02 if timing is None else timing.press_wait
            release_wait = self.SLEEP_BEFORE_DRAG_END if timing is None else timing.release_wait
            move_duration = (
                max(duration - release_wait, self.DRAG_MIN_DURATION)
                if timing is None
                else max(timing.move_duration, self.DRAG_MIN_DURATION)
            )

            if self._ensure_desktop_ready():
                norm_start = self.game_win.get_normalized_pos(start)
                norm_end = self.game_win.get_normalized_pos(end)
                if norm_start is None or norm_end is None:
                    logger.error("拖拽坐标超出范围: start=%s end=%s", start, end)
                    return
                sx, sy = norm_start
                ex, ey = norm_end
                self.bridge.mouse_move(sx, sy)
                time.sleep(0.015)
                self.bridge.mouse_button(0, True, nx=sx, ny=sy)
                try:
                    if press_wait > 0:
                        time.sleep(press_wait)
                    steps = max(int(move_duration / 0.016), 5)
                    step_dt = move_duration / steps
                    for idx in range(1, steps + 1):
                        t = idx / steps
                        self.bridge.mouse_move(sx + (ex - sx) * t, sy + (ey - sy) * t)
                        time.sleep(step_dt)
                    if release_wait > 0:
                        time.sleep(release_wait)
                finally:
                    if self.bridge.connected:
                        with contextlib.suppress(Exception):
                            self.bridge.mouse_button(0, False, nx=ex, ny=ey)
                return

            scaled_start = self.game_win.get_maatools_touch_pos(start)
            scaled_end = self.game_win.get_maatools_touch_pos(end)
            if scaled_start is None or scaled_end is None:
                logger.error("拖拽坐标超出范围: start=%s end=%s", start, end)
                return
            self.maatools.drag(
                int(scaled_start.x),
                int(scaled_start.y),
                int(scaled_end.x),
                int(scaled_end.y),
                press_wait=press_wait,
                move_duration=move_duration,
                release_wait=release_wait,
            )

        def scroll(self, down: int, pos: Point | None = None) -> None:
            if down == 0:
                return
            self._input_action_count += 1
            if self._ensure_desktop_ready():
                nx: float | None = None
                ny: float | None = None
                if pos is not None:
                    norm = self.game_win.get_normalized_pos(pos)
                    if norm is None:
                        logger.error("滚动坐标超出范围: %s", pos)
                        return
                    nx, ny = norm
                # 上游约定 down > 0 表示向下滚动（对应负的 Unity scroll Y 增量）
                step_sign = -1.0 if down > 0 else 1.0
                for _ in range(abs(int(down))):
                    self.bridge.mouse_scroll(0.0, step_sign * 3.0, nx=nx, ny=ny)
                    time.sleep(0.02)
                return

            from one_dragon.base.geometry.point import Point

            anchor = pos or self.center_point
            delta_y = max(-420, min(420, int(-down * 110)))
            end_y = max(40, min(self.standard_height - 40, int(anchor.y + delta_y)))
            self.drag_to(Point(int(anchor.x), end_y), start=anchor, duration=0.35)

        def move_mouse_relative(self, dx: float, dy: float) -> None:
            if dx == 0 and dy == 0:
                return
            self._input_action_count += 1
            if self.mac_config.input_mode == "hybrid" and self.background_mode:
                self._gamepad_turn(dx, dy)
                return
            if self._ensure_desktop_ready():
                dist = max(abs(dx), abs(dy))
                steps = max(1, int(math.ceil(dist / 40.0)))
                step_x = dx / steps
                step_y = dy / steps
                for idx in range(steps):
                    self.bridge.mouse_delta(step_x, step_y)
                    if idx + 1 < steps:
                        time.sleep(0.016)
                return
            self._gamepad_turn(dx, dy)

        def mouse_move(self, game_pos: Point) -> None:
            self._input_action_count += 1
            if self._ensure_desktop_ready():
                norm = self.game_win.get_normalized_pos(game_pos)
                if norm is not None:
                    self.bridge.mouse_move(norm[0], norm[1])
                    time.sleep(0.02)
            return None

        def input_str(self, to_input: str, interval: float = 0.1) -> None:
            self._input_action_count += 1
            self.keyboard_controller.type(to_input, interval=interval)

        def close_game(self, timeout: float = 15.0) -> None:
            self.desktop_controller.reset()
            self.xbox_controller.reset()
            result = close_playcover_game(
                self.mac_config,
                maatools=self.maatools,
                bridge=self.bridge,
                timeout=timeout,
            )
            if result.closed:
                logger.info("%s", result.message)
            else:
                logger.warning("%s", result.message)

    return ZPlayCoverController

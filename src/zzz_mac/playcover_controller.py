from __future__ import annotations

import contextlib
import logging
import subprocess
import time
from typing import TYPE_CHECKING

import cv2
from cv2.typing import MatLike

from zzz_mac.bridge_client import BridgeClient, BridgeError
from zzz_mac.config import MacBridgeConfig
from zzz_mac.maatools import MaaToolsClient, MaaToolsError
from zzz_mac.playcover_gamepad import PlayCoverGamepadController
from zzz_mac.playcover_window import PlayCoverGameWindow

if TYPE_CHECKING:
    from one_dragon.base.controller.drag_timing import DragTiming
    from one_dragon.base.geometry.point import Point
    from zzz_od.config.game_config import GameConfig

logger = logging.getLogger("zzz_mac.controller")


class _FallbackTextKeyboard:
    """当上游少数逻辑调用 controller.keyboard_controller.keyboard.type() 时的安全兜底。"""

    def __init__(self, gamepad: PlayCoverGamepadController) -> None:
        self._gamepad = gamepad
        self.keyboard = self

    def type(self, text: str) -> None:
        # PlayCover 绝区零多为移动端登录态；非关键文本输入给出清晰日志而不崩溃。
        logger.warning("PlayCover 模式暂不支持自动键入文本（长度=%d），请在游戏内手动输入", len(text))

    def press(self, key: str, press_time: float | None = None) -> None:
        mapping = {
            "w": "xbox_ls_up",
            "s": "xbox_ls_down",
            "a": "xbox_ls_left",
            "d": "xbox_ls_right",
            "esc": "xbox_start",
            "escape": "xbox_start",
        }
        mapped = mapping.get(str(key).lower())
        if mapped:
            self._gamepad.press(mapped, press_time=press_time)
        else:
            logger.debug("忽略 PlayCover 未映射键盘按键 press(%r)", key)

    def release(self, key: str) -> None:
        mapping = {
            "w": "xbox_ls_up",
            "s": "xbox_ls_down",
            "a": "xbox_ls_left",
            "d": "xbox_ls_right",
            "esc": "xbox_start",
            "escape": "xbox_start",
        }
        mapped = mapping.get(str(key).lower())
        if mapped:
            self._gamepad.release(mapped)

    def tap(self, key: str) -> None:
        self.press(key, press_time=0.05)

    def reset(self) -> None:
        self._gamepad.reset()


def create_playcover_controller_class():
    """延迟构造继承自上游 ZPcController 的类（确保 isinstance(ctrl, ZPcController) 成立）。"""
    from one_dragon.base.controller.controller_base import ControllerBase
    from zzz_od.controller.zzz_pc_controller import ZPcController

    class ZPlayCoverController(ZPcController):
        """面向 macOS PlayCover（MaaTools 截图/触控 + 插件虚拟手柄）的绝区零控制器。"""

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

            self.xbox_controller = PlayCoverGamepadController(self.bridge, profile="xbox")
            self.ds4_controller = PlayCoverGamepadController(self.bridge, profile="ds4")
            self.btn_controller = self.xbox_controller
            self.keyboard_controller = _FallbackTextKeyboard(self.btn_controller)
            self.screenshot_controller = None
            self.screenshot_method = "maatools"

            self.background_mode: bool = True
            self.mouse_flash_duration: float = 0.0
            self._game_input_mode: str = "gamepad"
            self.is_moving: bool = False

            self._apply_gamepad_profile(self._selected_profile())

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
            self.keyboard_controller = _FallbackTextKeyboard(self.btn_controller)
            self.action_keys = self.game_config.get_action_keys(profile)
            self.gamepad_action_keys = self.game_config.get_gamepad_action_keys(profile)
            if self.bridge.connected:
                with contextlib.suppress(BridgeError):
                    self.bridge.set_profile(profile)

        def sync_game_config(self, game_config: GameConfig) -> None:
            self.game_config = game_config
            self._apply_gamepad_profile(self._selected_profile())

        def enable_xbox(self) -> None:
            self._apply_gamepad_profile("xbox")

        def enable_ds4(self) -> None:
            self._apply_gamepad_profile("ds4")

        def enable_keyboard(self) -> None:
            # PlayCover 下始终保持虚拟手柄动作映射，避免落回 Win32 键盘模拟。
            self._apply_gamepad_profile(self._selected_profile())

        def enable_foreground_mode(self) -> None:
            self.background_mode = True
            self._apply_gamepad_profile(self._selected_profile())

        def enable_background_mode(self, gamepad_type: str = "xbox") -> None:
            self.background_mode = True
            self._apply_gamepad_profile(gamepad_type)

        def init_game_win(self) -> bool:
            try:
                if not self.maatools.connected:
                    self.maatools.connect()
            except (MaaToolsError, OSError, TimeoutError) as exc:
                logger.warning("连接 MaaTools(%s) 失败: %s", self.maatools.address, exc)
                return False

            # 插件连接可选但强烈推荐（用于虚拟手柄与动态分辨率对齐）
            try:
                if not self.bridge.connected:
                    self.bridge.connect()
                self.bridge.set_profile(self._selected_profile())
                if self.mac_config.auto_align_window:
                    self.align_game_window()
            except (BridgeError, OSError, TimeoutError) as exc:
                logger.warning("连接 PlayCover 手柄插件失败（仅 MaaTools 截图/触控可用）: %s", exc)

            return self.maatools.connected

        def align_game_window(self) -> dict | None:
            """在 PlayCover 可调整大小模式下将窗口精确对齐到目标 16:9 分辨率。"""
            if not self.bridge.connected:
                self.bridge.connect()
            resp = self.bridge.align_window(
                width=self.mac_config.target_width,
                height=self.mac_config.target_height,
                mode=self.mac_config.resize_mode,
                lock_aspect=self.mac_config.lock_aspect,
                lock_size=self.mac_config.lock_size,
            )
            if self.maatools.connected:
                # 给 Catalyst / Metal 少许时间完成动态分辨率切换再刷新 MaaTools SIZE
                time.sleep(0.15)
                with contextlib.suppress(Exception):
                    self.maatools.refresh_size()
            return resp

        def init_before_context_run(self) -> bool:
            self._apply_gamepad_profile(self._selected_profile())
            ready = self.init_game_win()
            if ready and self.bridge.connected:
                with contextlib.suppress(BridgeError):
                    self.bridge.begin()
            return ready

        def cleanup_after_app_shutdown(self) -> None:
            self.btn_controller.reset()
            if self.bridge.connected:
                with contextlib.suppress(Exception):
                    self.bridge.end()
            self.bridge.close()
            self.maatools.close()

        def active_window(self) -> None:
            self.game_win.active()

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
            return img

        def btn_tap(self, key: str) -> None:
            self.btn_controller.tap(key)

        def btn_press(self, key: str, press_time: float | None = None) -> None:
            self.btn_controller.press(key, press_time)

        def btn_release(self, key: str) -> None:
            self.btn_controller.release(key)

        def _ensure_gamepad_mode(self) -> None:
            self._game_input_mode = "gamepad"

        def _ensure_mouse_mode(self) -> bool:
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
            if gamepad_key and self.bridge.connected:
                raw_keys = self.gamepad_action_keys.get(gamepad_key, [])
                if raw_keys:
                    if len(raw_keys) == 1:
                        self.btn_controller.tap(raw_keys[0])
                    else:
                        self.btn_controller.tap_combo(raw_keys)
                    return True

            if pos is None:
                return False
            scaled = self.game_win.get_scaled_game_pos(pos)
            if scaled is None:
                logger.error("点击坐标超出标准窗口范围: %s", pos)
                return False
            try:
                self.maatools.click(int(scaled.x), int(scaled.y), press_time=max(0.02, press_time))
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
            if start is None:
                start = self.center_point
            scaled_start = self.game_win.get_scaled_game_pos(start)
            scaled_end = self.game_win.get_scaled_game_pos(end)
            if scaled_start is None or scaled_end is None:
                logger.error("拖拽坐标超出范围: start=%s end=%s", start, end)
                return

            press_wait = 0.02 if timing is None else timing.press_wait
            release_wait = self.SLEEP_BEFORE_DRAG_END if timing is None else timing.release_wait
            move_duration = (
                max(duration - release_wait, self.DRAG_MIN_DURATION)
                if timing is None
                else max(timing.move_duration, self.DRAG_MIN_DURATION)
            )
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
            # iOS/PlayCover 列表滚动使用垂直触控拖拽模拟：down > 0 表示内容向下滚（手指向上滑）。
            from one_dragon.base.geometry.point import Point

            anchor = pos or self.center_point
            delta_y = max(-420, min(420, int(-down * 110)))
            if delta_y == 0:
                return
            end_y = max(40, min(self.standard_height - 40, int(anchor.y + delta_y)))
            self.drag_to(Point(int(anchor.x), end_y), start=anchor, duration=0.35)

        def move_mouse_relative(self, dx: float, dy: float) -> None:
            if dx == 0 and dy == 0:
                return
            self._gamepad_turn(dx, dy)

        def mouse_move(self, game_pos: Point) -> None:
            # 触控模式下无需悬停移动光标
            return None

        def input_str(self, to_input: str, interval: float = 0.1) -> None:
            self.keyboard_controller.type(to_input)

        def close_game(self) -> None:
            pid = self.bridge.pid
            with contextlib.suppress(Exception):
                if self.bridge.connected:
                    self.bridge.end()
                    self.bridge.close()
            try:
                self.maatools.terminate()
            except Exception as exc:
                logger.warning("MaaTools TERM 失败，尝试通过 PID/进程名关闭: %s", exc)
                if pid > 0:
                    subprocess.run(["kill", "-TERM", str(pid)], check=False)
            finally:
                self.maatools.close()

    return ZPlayCoverController

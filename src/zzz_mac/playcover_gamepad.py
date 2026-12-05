from __future__ import annotations

import contextlib
import time

from zzz_mac.bridge_client import BridgeClient


class _BridgePadAdapter:
    """兼容上游 ZPcController._gamepad_turn 调用的 .pad.right_joystick_float / update 接口。"""

    def __init__(self, bridge: BridgeClient) -> None:
        self._bridge = bridge
        self._pending_left: tuple[float, float] | None = None
        self._pending_right: tuple[float, float] | None = None

    def left_joystick_float(self, x_value_float: float, y_value_float: float) -> None:
        self._pending_left = (float(x_value_float), float(y_value_float))

    def right_joystick_float(self, x_value_float: float, y_value_float: float) -> None:
        self._pending_right = (float(x_value_float), float(y_value_float))

    def update(self) -> None:
        if self._pending_left is not None:
            lx, ly = self._pending_left
            self._pending_left = None
            self._bridge.set_stick("left", lx, ly)
        if self._pending_right is not None:
            rx, ry = self._pending_right
            self._pending_right = None
            self._bridge.set_stick("right", rx, ry)

    def reset(self) -> None:
        self._pending_left = None
        self._pending_right = None
        if self._bridge.connected:
            with contextlib.suppress(Exception):
                self._bridge.reset_gamepad()


class PlayCoverGamepadController:
    """通过 PlayCover 游戏内插件驱动虚拟 GCController（兼容 PcButtonController 接口）。"""

    def __init__(self, bridge: BridgeClient, profile: str = "xbox") -> None:
        self.bridge = bridge
        self.profile = profile
        self.key_press_time: float = 0.02
        self.combo_press_time: float = 0.5
        self.pad = _BridgePadAdapter(bridge)
        self._pressed_keys: set[str] = set()

    def set_key_press_time(self, key_press_time: float) -> None:
        self.key_press_time = key_press_time

    def tap(self, key: str | None) -> None:
        if not key:
            return
        self.bridge.set_key(key, True)
        try:
            time.sleep(self.key_press_time)
        finally:
            if self.bridge.connected:
                with contextlib.suppress(Exception):
                    self.bridge.set_key(key, False)

    def press(self, key: str | None, press_time: float | None = None) -> None:
        if not key:
            return
        self.bridge.set_key(key, True)
        if press_time is None:
            self._pressed_keys.add(key)
            return
        try:
            time.sleep(max(self.key_press_time, press_time))
        finally:
            self._pressed_keys.discard(key)
            if self.bridge.connected:
                with contextlib.suppress(Exception):
                    self.bridge.set_key(key, False)

    def release(self, key: str | None) -> None:
        if not key:
            return
        self._pressed_keys.discard(key)
        if not self.bridge.connected:
            return
        with contextlib.suppress(Exception):
            self.bridge.set_key(key, False)

    def tap_combo(self, keys: list[str]) -> None:
        if not keys:
            return
        pressed: list[str] = []
        try:
            for idx, key in enumerate(keys):
                if key is not None:
                    self.press(key, press_time=None)
                    pressed.append(key)
                    if idx < len(keys) - 1:
                        time.sleep(self.combo_press_time)
            time.sleep(self.key_press_time)
        finally:
            for key in reversed(pressed):
                with contextlib.suppress(Exception):
                    self.release(key)

    def reset(self) -> None:
        self._pressed_keys.clear()
        if not self.bridge.connected:
            return
        with contextlib.suppress(Exception):
            self.bridge.reset_gamepad()

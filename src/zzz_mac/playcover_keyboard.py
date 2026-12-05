from __future__ import annotations

import contextlib
import logging
import time
from typing import Any

from zzz_mac.bridge_client import BridgeClient

logger = logging.getLogger("zzz_mac.keyboard")


def _normalize_key_arg(key: Any) -> str:
    """将上游传入的字符串或 pynput.keyboard.Key / KeyCode 统一转为插件键名。"""
    if key is None:
        return ""
    if isinstance(key, str):
        return key.strip().lower()
    name = getattr(key, "name", None)
    if isinstance(name, str) and name:
        return name.strip().lower()
    char = getattr(key, "char", None)
    if isinstance(char, str) and char:
        return char.strip().lower()
    return str(key).strip().lower()


class PlayCoverDesktopKeyboardController:
    """通过 UnideskInput 集成插件在后台直接向 Unity InputSystem / Legacy 注入 PC 键鼠按键。"""

    def __init__(self, bridge: BridgeClient) -> None:
        self.bridge = bridge
        self.key_press_time: float = 0.02
        self._pressed_keys: set[str] = set()
        # 兼容上游 controller.keyboard_controller.keyboard.press/release/type 调用
        self.keyboard = self

    def set_key_press_time(self, key_press_time: float) -> None:
        self.key_press_time = max(0.01, float(key_press_time))

    def tap(self, key: Any) -> None:
        norm = _normalize_key_arg(key)
        if not norm:
            return
        self.bridge.set_desktop_key(norm, True)
        try:
            time.sleep(self.key_press_time)
        finally:
            if self.bridge.connected:
                with contextlib.suppress(Exception):
                    self.bridge.set_desktop_key(norm, False)

    def press(self, key: Any, press_time: float | None = None) -> None:
        norm = _normalize_key_arg(key)
        if not norm:
            return
        self.bridge.set_desktop_key(norm, True)
        if press_time is None:
            self._pressed_keys.add(norm)
            return
        try:
            time.sleep(max(self.key_press_time, float(press_time)))
        finally:
            self._pressed_keys.discard(norm)
            if self.bridge.connected:
                with contextlib.suppress(Exception):
                    self.bridge.set_desktop_key(norm, False)

    def release(self, key: Any) -> None:
        norm = _normalize_key_arg(key)
        if not norm:
            return
        self._pressed_keys.discard(norm)
        if not self.bridge.connected:
            return
        with contextlib.suppress(Exception):
            self.bridge.set_desktop_key(norm, False)

    def tap_combo(self, keys: list[Any]) -> None:
        if not keys:
            return
        pressed: list[str] = []
        try:
            for key in keys:
                norm = _normalize_key_arg(key)
                if norm:
                    self.press(norm, press_time=None)
                    pressed.append(norm)
                    time.sleep(0.03)
            time.sleep(self.key_press_time)
        finally:
            for key in reversed(pressed):
                with contextlib.suppress(Exception):
                    self.release(key)

    def type(self, text: str, interval: float = 0.03) -> None:
        """逐字符注入 ASCII 文本（用于搜索框、兑换码等输入框）。"""
        for ch in text:
            norm = _normalize_key_arg(ch)
            if not norm:
                continue
            try:
                self.tap(norm)
            except Exception as exc:
                logger.debug("跳过未映射字符 %r: %s", ch, exc)
            if interval > 0:
                time.sleep(interval)

    def reset(self) -> None:
        self._pressed_keys.clear()
        if not self.bridge.connected:
            return
        with contextlib.suppress(Exception):
            self.bridge.reset_all_inputs()

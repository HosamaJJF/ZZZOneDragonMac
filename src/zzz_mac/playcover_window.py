from __future__ import annotations

from typing import TYPE_CHECKING

from zzz_mac.bridge_client import BridgeClient
from zzz_mac.maatools import MaaToolsClient

if TYPE_CHECKING:
    from one_dragon.base.geometry.point import Point
    from one_dragon.base.geometry.rectangle import Rect


class PlayCoverGameWindow:
    """兼容上游 PcGameWindow 接口的 PlayCover 窗口抽象。"""

    def __init__(
        self,
        maatools: MaaToolsClient,
        bridge: BridgeClient | None = None,
        standard_width: int = 1920,
        standard_height: int = 1080,
    ) -> None:
        self.maatools = maatools
        self.bridge = bridge
        self.win_title: str | None = "绝区零 (PlayCover)"
        self.standard_width: int = standard_width
        self.standard_height: int = standard_height
        self._rect_cls = None
        self._point_cls = None

    def _geometry_types(self):
        if self._rect_cls is None or self._point_cls is None:
            from one_dragon.base.geometry.point import Point
            from one_dragon.base.geometry.rectangle import Rect

            self._point_cls = Point
            self._rect_cls = Rect
        return self._point_cls, self._rect_cls

    @property
    def standard_game_rect(self) -> Rect:
        _, Rect = self._geometry_types()
        return Rect(0, 0, self.standard_width, self.standard_height)

    def init_win(self) -> None:
        if not self.maatools.connected:
            try:
                self.maatools.connect()
            except Exception:
                return

    def update_win_title(self, new_title: str) -> None:
        self.win_title = new_title

    def refresh_win(self) -> None:
        if self.maatools.connected:
            try:
                self.maatools.refresh_size()
                return
            except Exception:
                self.maatools.close()
        self.init_win()

    def get_win(self):
        return self if self.is_win_valid else None

    def get_hwnd(self) -> int | None:
        """返回 PlayCover 游戏进程 PID（供 macOS 进程音频捕获定位目标进程）。"""
        if self.bridge is not None:
            if self.bridge.pid > 0:
                return self.bridge.pid
            try:
                ep = self.bridge.read_endpoint()
                pid = ep.get("pid")
                if isinstance(pid, int) and pid > 0:
                    return pid
            except Exception:
                pass
        from zzz_mac.macos_audio_capture import find_game_process_pid

        return find_game_process_pid()

    @property
    def is_win_valid(self) -> bool:
        if not self.maatools.connected:
            self.init_win()
        return self.maatools.connected

    @property
    def is_win_active(self) -> bool:
        if self.bridge is None or not self.bridge.connected:
            return self.is_win_valid
        try:
            st = self.bridge.status()
            return bool(st.get("window", {}).get("native_app_active", True))
        except Exception:
            return self.is_win_valid

    @property
    def is_win_scale(self) -> bool:
        if not self.maatools.connected:
            return False
        return (self.maatools.width, self.maatools.height) != (
            self.standard_width,
            self.standard_height,
        )

    @property
    def win_rect(self) -> Rect | None:
        if not self.is_win_valid:
            return None
        _, Rect = self._geometry_types()
        return Rect(0, 0, self.maatools.width, self.maatools.height)

    def active(self) -> bool:
        if self.bridge is not None:
            try:
                resp = self.bridge.activate_window()
                return bool(resp.get("ok"))
            except Exception:
                return False
        return self.is_win_valid

    def close(self) -> None:
        self.maatools.terminate()

    def is_valid_game_pos(self, s_pos: Point, rect: Rect | None = None) -> bool:
        target = rect or self.standard_game_rect
        return 0 <= s_pos.x < target.width and 0 <= s_pos.y < target.height

    def get_normalized_pos(self, game_pos: Point) -> tuple[float, float] | None:
        if not self.is_valid_game_pos(game_pos, self.standard_game_rect):
            return None
        return (
            float(game_pos.x) / float(self.standard_width),
            float(game_pos.y) / float(self.standard_height),
        )

    def get_maatools_touch_pos(self, game_pos: Point) -> Point | None:
        """将标准 1920×1080 坐标映射到 MaaTools TUCH 坐标系（兼容可调整大小模式）。"""
        norm = self.get_normalized_pos(game_pos)
        if norm is None:
            return None
        nx, ny = norm
        Point, _ = self._geometry_types()
        if self.bridge is not None and self.bridge.connected:
            win = self.bridge.last_status.get("window", {})
            ui_w = float(win.get("ui_width") or 0.0)
            ui_h = float(win.get("ui_height") or 0.0)
            native_scale = float(win.get("ui_native_scale") or win.get("ui_scale") or 0.0)
            if ui_w > 0 and ui_h > 0 and native_scale > 0:
                return Point(
                    int(round(nx * ui_w * native_scale)),
                    int(round(ny * ui_h * native_scale)),
                )
        return self.get_scaled_game_pos(game_pos)

    def get_scaled_game_pos(self, game_pos: Point) -> Point | None:
        rect = self.win_rect
        if rect is None or not self.is_valid_game_pos(game_pos, self.standard_game_rect):
            return None
        Point, _ = self._geometry_types()
        xs = 1.0 if rect.width == self.standard_width else rect.width / float(self.standard_width)
        ys = 1.0 if rect.height == self.standard_height else rect.height / float(self.standard_height)
        return Point(int(round(game_pos.x * xs)), int(round(game_pos.y * ys)))

    def game2win_pos(self, game_pos: Point) -> Point | None:
        return self.get_scaled_game_pos(game_pos)

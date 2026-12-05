from __future__ import annotations

import contextlib
import socket
import struct
import threading
import time
from collections.abc import Iterable

import numpy as np

from zzz_mac.config import SUPPORTED_BUNDLE_IDS

CAPTURE_TIMEOUT = 15.0
COMMAND_TIMEOUT = 3.0

TOUCH_PHASE_BEGAN = 0
TOUCH_PHASE_MOVED = 1
TOUCH_PHASE_ENDED = 3


class MaaToolsError(RuntimeError):
    """MaaTools 连接或协议交互异常。"""


def parse_local_address(address: str) -> tuple[str, int]:
    """校验并解析本机 MaaTools 地址（localhost:port 或 127.0.0.1:port）。"""
    host, sep, port_str = address.strip().rpartition(":")
    if not sep or host not in ("localhost", "127.0.0.1") or not port_str.isdigit():
        raise ValueError(f"无效的 MaaTools 地址（需要 127.0.0.1:端口 或 localhost:端口）: {address!r}")
    port = int(port_str)
    if not 1 <= port <= 65535:
        raise ValueError(f"MaaTools 端口超出范围: {port}")
    return "127.0.0.1", port


class MaaToolsClient:
    """hguandl/PlayCover MaaTools TCP 客户端（支持 RGB 抓图、后台触控与退出）。"""

    def __init__(
        self,
        address: str,
        allowed_bundle_ids: Iterable[str] = SUPPORTED_BUNDLE_IDS,
    ) -> None:
        self._host, self._port = parse_local_address(address)
        self._allowed_bundle_ids = tuple(allowed_bundle_ids)
        self._lock = threading.RLock()
        self._socket: socket.socket | None = None
        self._deadline: float = 0.0
        self.protocol_version: int = 0
        self.bundle_id: str = ""
        self.width: int = 0
        self.height: int = 0
        self.frame_rect: tuple[int, ...] = ()

    @property
    def address(self) -> str:
        return f"{self._host}:{self._port}"

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._socket is not None and self.width > 0 and self.height > 0

    def _receive(self, count: int) -> bytes:
        if self._socket is None:
            raise MaaToolsError("MaaTools 未连接")
        buf = bytearray()
        while len(buf) < count:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("MaaTools 响应超时")
            self._socket.settimeout(remaining)
            chunk = self._socket.recv(count - len(buf))
            if not chunk:
                raise MaaToolsError("MaaTools 连接已断开")
            buf.extend(chunk)
        return bytes(buf)

    def _send_command(self, payload: bytes, timeout: float = COMMAND_TIMEOUT) -> None:
        if self._socket is None:
            raise MaaToolsError("MaaTools 未连接")
        self._deadline = time.monotonic() + timeout
        self._socket.settimeout(timeout)
        self._socket.sendall(struct.pack("!H", len(payload)) + payload)

    def connect(self) -> None:
        """握手并读取协议版本、Bundle ID（如支持）与当前渲染尺寸。"""
        with self._lock:
            self.close()
            try:
                sock = socket.create_connection((self._host, self._port), timeout=COMMAND_TIMEOUT)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self._socket = sock
                self._deadline = time.monotonic() + COMMAND_TIMEOUT
                sock.sendall(b"MAA\0")
                if self._receive(4) != b"OKAY":
                    raise MaaToolsError("MaaTools 握手失败")

                self._send_command(b"VERN")
                self.protocol_version = struct.unpack("!I", self._receive(4))[0]
                if self.protocol_version < 2:
                    raise MaaToolsError(f"不支持的 MaaTools 协议版本: {self.protocol_version}")

                if self.protocol_version >= 4:
                    self._send_command(b"BNDL")
                    size = struct.unpack("!I", self._receive(4))[0]
                    if not 0 < size <= 4096:
                        raise MaaToolsError(f"无效的 Bundle ID 长度: {size}")
                    self.bundle_id = self._receive(size).decode("utf-8", errors="replace")
                    if self._allowed_bundle_ids and self.bundle_id not in self._allowed_bundle_ids:
                        raise MaaToolsError(
                            f"MaaTools 目标应用不匹配: {self.bundle_id}，期望 {self._allowed_bundle_ids}"
                        )

                if self.protocol_version >= 3:
                    self._send_command(b"RECT")
                    self.frame_rect = struct.unpack("!8h", self._receive(16))

                self.refresh_size()
            except Exception:
                self.close()
                raise

    def refresh_size(self) -> tuple[int, int]:
        """向 MaaTools 重新查询窗口内容分辨率（窗口调整大小后调用）。"""
        with self._lock:
            self._send_command(b"SIZE")
            width, height = struct.unpack("!HH", self._receive(4))
            if width <= 0 or height <= 0 or width * height * 4 > 256 * 1024 * 1024:
                raise MaaToolsError(f"MaaTools 返回了无效分辨率: {width}x{height}")
            self.width, self.height = width, height
            return width, height

    def screencap_rgb(self) -> np.ndarray:
        """抓取一帧并返回 RGB uint8 数组（匹配 ZenlessZoneZero-OneDragon 视觉管线）。"""
        with self._lock:
            if not self.connected:
                self.connect()
            try:
                self._send_command(b"SCRN", timeout=CAPTURE_TIMEOUT)
                size = struct.unpack("!I", self._receive(4))[0]
                if size == 0:
                    raise MaaToolsError("MaaTools 返回空截图（请确保游戏窗口未被最小化或隐藏）")
                expected = self.width * self.height * 4
                if size != expected:
                    # 窗口可能刚刚动态调整过大小：先把本帧剩余字节读完再同步 SIZE
                    raw = self._receive(size)
                    self.refresh_size()
                    if size == self.width * self.height * 4:
                        rgba = np.frombuffer(raw, dtype=np.uint8).reshape(self.height, self.width, 4)
                        return rgba[:, :, :3].copy()
                    raise MaaToolsError(
                        f"MaaTools 截图长度与分辨率不匹配: bytes={size}, size={self.width}x{self.height}"
                    )
                raw = self._receive(size)
                rgba = np.frombuffer(raw, dtype=np.uint8).reshape(self.height, self.width, 4)
                return rgba[:, :, :3].copy()
            except Exception:
                self.close()
                raise

    def _touch(self, phase: int, x: int, y: int) -> None:
        if not self.connected:
            self.connect()
        cx = max(0, min(int(round(x)), max(0, self.width - 1)))
        cy = max(0, min(int(round(y)), max(0, self.height - 1)))
        payload = b"TUCH" + struct.pack("!BHH", phase, cx, cy)
        self._send_command(payload)

    def touch_down(self, x: int, y: int) -> None:
        with self._lock:
            self._touch(TOUCH_PHASE_BEGAN, x, y)

    def touch_move(self, x: int, y: int) -> None:
        with self._lock:
            self._touch(TOUCH_PHASE_MOVED, x, y)

    def touch_up(self, x: int, y: int) -> None:
        with self._lock:
            self._touch(TOUCH_PHASE_ENDED, x, y)

    def click(self, x: int, y: int, press_time: float = 0.05) -> None:
        """在 MaaTools 坐标系中执行一次后台点击。"""
        with self._lock:
            self.touch_down(x, y)
            if press_time > 0:
                time.sleep(press_time)
            self.touch_up(x, y)

    def drag(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        *,
        press_wait: float = 0.02,
        move_duration: float = 0.3,
        release_wait: float = 0.2,
    ) -> None:
        """在 MaaTools 坐标系中执行三段时序后台滑动，消除惯性。"""
        with self._lock:
            self.touch_down(start_x, start_y)
            try:
                if press_wait > 0:
                    time.sleep(press_wait)
                duration = max(move_duration, 0.1)
                steps = max(int(duration / 0.016), 5)
                step_dt = duration / steps
                for idx in range(1, steps + 1):
                    t = idx / steps
                    cx = int(round(start_x + (end_x - start_x) * t))
                    cy = int(round(start_y + (end_y - start_y) * t))
                    self.touch_move(cx, cy)
                    time.sleep(step_dt)
                if release_wait > 0:
                    time.sleep(release_wait)
            finally:
                self.touch_up(end_x, end_y)

    def terminate(self) -> None:
        """向 MaaTools 发送 TERM 优雅退出游戏进程。"""
        with self._lock:
            if not self.connected:
                self.connect()
            self._send_command(b"TERM")

    def close(self) -> None:
        with self._lock:
            if self._socket is not None:
                with contextlib.suppress(OSError):
                    self._socket.close()
                self._socket = None
            self.width = 0
            self.height = 0

from __future__ import annotations

import socket
import struct
import threading
import time
from collections.abc import Callable

import numpy as np
import pytest

from zzz_mac.maatools import (
    TOUCH_PHASE_BEGAN,
    TOUCH_PHASE_ENDED,
    TOUCH_PHASE_MOVED,
    MaaToolsClient,
    MaaToolsError,
    parse_local_address,
)


class FakeMaaToolsServer:
    def __init__(self, bundle_id: str = "com.miHoYo.Nap", width: int = 16, height: int = 8) -> None:
        self.bundle_id = bundle_id
        self.width = width
        self.height = height
        self.touches: list[tuple[int, int, int]] = []
        self.terminated = False
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(2)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    def _recv_exact(self, conn: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            part = conn.recv(n - len(buf))
            if not part:
                raise EOFError
            buf.extend(part)
        return bytes(buf)

    def _serve(self) -> None:
        self._sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with conn:
                try:
                    if self._recv_exact(conn, 4) != b"MAA\0":
                        continue
                    conn.sendall(b"OKAY")
                    conn.settimeout(0.2)
                    while True:
                        try:
                            raw_len = self._recv_exact(conn, 2)
                        except TimeoutError:
                            if self._stop.is_set():
                                break
                            continue
                        length = struct.unpack("!H", raw_len)[0]
                        cmd = self._recv_exact(conn, length)
                        if cmd == b"VERN":
                            conn.sendall(struct.pack("!I", 4))
                        elif cmd == b"BNDL":
                            encoded = self.bundle_id.encode("utf-8")
                            conn.sendall(struct.pack("!I", len(encoded)) + encoded)
                        elif cmd == b"RECT":
                            conn.sendall(struct.pack("!8h", 0, 0, self.width, self.height + 28, 0, 28, self.width, self.height))
                        elif cmd == b"SIZE":
                            conn.sendall(struct.pack("!HH", self.width, self.height))
                        elif cmd == b"SCRN":
                            # 写入纯色 RGBA=(10, 20, 30, 255)，校验客户端输出为 RGB=(10, 20, 30)
                            frame = np.zeros((self.height, self.width, 4), dtype=np.uint8)
                            frame[:, :, 0] = 10
                            frame[:, :, 1] = 20
                            frame[:, :, 2] = 30
                            frame[:, :, 3] = 255
                            raw = frame.tobytes()
                            conn.sendall(struct.pack("!I", len(raw)) + raw)
                        elif cmd.startswith(b"TUCH"):
                            phase, x, y = struct.unpack("!BHH", cmd[4:9])
                            self.touches.append((phase, x, y))
                        elif cmd == b"TERM":
                            self.terminated = True
                            break
                except (EOFError, OSError):
                    continue

    def wait_until(self, predicate: Callable[[], bool], timeout: float = 1.5) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.01)
        return predicate()

    def close(self) -> None:
        self._stop.set()
        self._sock.close()
        self._thread.join(timeout=1.0)


def test_parse_local_address() -> None:
    assert parse_local_address("localhost:1717") == ("127.0.0.1", 1717)
    assert parse_local_address("127.0.0.1:8080") == ("127.0.0.1", 8080)
    with pytest.raises(ValueError):
        parse_local_address("192.168.1.2:1717")
    with pytest.raises(ValueError):
        parse_local_address("localhost:99999")


def test_maatools_connect_capture_touch_and_terminate() -> None:
    srv = FakeMaaToolsServer(width=20, height=10)
    client = MaaToolsClient(srv.address, allowed_bundle_ids=("com.miHoYo.Nap",))
    try:
        client.connect()
        assert client.protocol_version == 4
        assert client.bundle_id == "com.miHoYo.Nap"
        assert (client.width, client.height) == (20, 10)

        rgb = client.screencap_rgb()
        assert rgb.shape == (10, 20, 3)
        assert tuple(int(v) for v in rgb[0, 0]) == (10, 20, 30)

        client.click(5, 4, press_time=0.0)
        client.drag(2, 2, 12, 6, press_wait=0.0, move_duration=0.1, release_wait=0.0)
        client.terminate()
        assert srv.wait_until(lambda: srv.terminated)
    finally:
        client.close()
        srv.close()

    assert srv.touches[0] == (TOUCH_PHASE_BEGAN, 5, 4)
    assert srv.touches[1] == (TOUCH_PHASE_ENDED, 5, 4)
    assert srv.touches[2][0] == TOUCH_PHASE_BEGAN
    assert any(t[0] == TOUCH_PHASE_MOVED for t in srv.touches[3:-1])
    assert srv.touches[-1] == (TOUCH_PHASE_ENDED, 12, 6)
    assert srv.terminated is True


def test_maatools_rejects_mismatched_bundle() -> None:
    srv = FakeMaaToolsServer(bundle_id="com.hypergryph.arknights")
    client = MaaToolsClient(srv.address, allowed_bundle_ids=("com.miHoYo.Nap",))
    try:
        with pytest.raises(MaaToolsError, match="不匹配"):
            client.connect()
    finally:
        client.close()
        srv.close()

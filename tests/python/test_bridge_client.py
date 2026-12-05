from __future__ import annotations

import json
import os
import socket
import struct
import threading
from pathlib import Path
from typing import Any

import pytest

from zzz_mac.bridge_client import BridgeClient, BridgeError


class FakeBridgeServer:
    def __init__(self, endpoint_path: Path, token: str = "secret-token") -> None:
        self.token = token
        self.commands: list[dict[str, Any]] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(2)
        self.port = self._sock.getsockname()[1]
        endpoint_path.parent.mkdir(parents=True, exist_ok=True)
        endpoint_path.write_text(
            json.dumps(
                {
                    "protocol": 1,
                    "host": "127.0.0.1",
                    "port": self.port,
                    "pid": os.getpid(),
                    "bundle_id": "com.miHoYo.Nap",
                    "token": token,
                }
            ),
            encoding="utf-8",
        )
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _recv_exact(self, conn: socket.socket, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = conn.recv(n - len(buf))
            if not chunk:
                raise EOFError
            buf.extend(chunk)
        return bytes(buf)

    def _send(self, conn: socket.socket, obj: dict[str, Any]) -> None:
        raw = json.dumps(obj).encode("utf-8")
        conn.sendall(struct.pack("!I", len(raw)) + raw)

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
                    length = struct.unpack("!I", self._recv_exact(conn, 4))[0]
                    hello = json.loads(self._recv_exact(conn, length))
                    if hello.get("op") != "hello" or hello.get("token") != self.token:
                        self._send(conn, {"ok": False, "error": "auth failed"})
                        continue
                    self._send(
                        conn,
                        {
                            "ok": True,
                            "plugin": "ZZZPlayCoverBridge",
                            "pid": os.getpid(),
                            "gamepad": {"attached": True, "profile": "xbox"},
                            "window": {"pixel_width": 1920, "pixel_height": 1080, "native_app_active": True},
                        },
                    )
                    while not self._stop.is_set():
                        length = struct.unpack("!I", self._recv_exact(conn, 4))[0]
                        req = json.loads(self._recv_exact(conn, length))
                        self.commands.append(req)
                        op = req.get("op")
                        if op == "window_resize":
                            self._send(
                                conn,
                                {
                                    "ok": True,
                                    "expected_pixel_width": req["width"],
                                    "expected_pixel_height": req["height"],
                                    "clamped": False,
                                },
                            )
                        else:
                            self._send(conn, {"ok": True})
                except (EOFError, OSError):
                    continue

    def close(self) -> None:
        self._stop.set()
        self._sock.close()
        self._thread.join(timeout=1.0)


def test_bridge_client_rpc_and_window_align(tmp_path: Path) -> None:
    endpoint = tmp_path / "endpoint.json"
    srv = FakeBridgeServer(endpoint)
    client = BridgeClient(endpoint)
    try:
        st = client.connect()
        assert st["plugin"] == "ZZZPlayCoverBridge"
        client.begin()
        client.set_key("xbox_a", True)
        client.set_key("xbox_a", False)
        client.set_stick("right", 0.5, -0.25)
        res = client.align_window(1920, 1080, lock_aspect=True, lock_size=True)
        assert res["expected_pixel_width"] == 1920
        client.end()
    finally:
        client.close()
        srv.close()

    ops = [c["op"] for c in srv.commands if c["op"] != "ping"]
    assert ops == ["begin", "gamepad_key", "gamepad_key", "gamepad_stick", "window_resize", "end"]


def test_bridge_client_rejects_dead_pid(tmp_path: Path) -> None:
    endpoint = tmp_path / "endpoint.json"
    endpoint.write_text(
        json.dumps(
            {
                "protocol": 1,
                "host": "127.0.0.1",
                "port": 12345,
                "pid": 99999999,
                "bundle_id": "com.miHoYo.Nap",
                "token": "abc",
            }
        ),
        encoding="utf-8",
    )
    client = BridgeClient(endpoint)
    with pytest.raises(BridgeError, match="未在运行"):
        client.connect()

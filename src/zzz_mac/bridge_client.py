from __future__ import annotations

import contextlib
import json
import os
import socket
import struct
import threading
import time
from pathlib import Path
from typing import Any

MAX_MESSAGE_BYTES = 64 * 1024
RPC_TIMEOUT = 3.0
HEARTBEAT_INTERVAL = 2.0


class BridgeError(RuntimeError):
    """PlayCover 游戏内插件通信异常。"""


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class BridgeClient:
    """连接 libZZZPlayCoverBridge.dylib 本地 TCP 服务的线程安全客户端。"""

    def __init__(self, endpoint_path: Path) -> None:
        self.endpoint_path = Path(endpoint_path)
        self._lock = threading.RLock()
        self._socket: socket.socket | None = None
        self._stop_heartbeat = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self.pid: int = 0
        self.bundle_id: str = ""
        self.last_status: dict[str, Any] = {}

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._socket is not None

    @property
    def desktop_ready(self) -> bool:
        desktop = self.last_status.get("desktop")
        return isinstance(desktop, dict) and bool(desktop.get("ready", False))

    def read_endpoint(self) -> dict[str, Any]:
        if not self.endpoint_path.is_file():
            raise BridgeError(
                f"未找到插件连接描述符: {self.endpoint_path}（请确认已将 libZZZPlayCoverBridge.dylib 加入 PlayCover 自定义插件并重启游戏）"
            )
        try:
            data = json.loads(self.endpoint_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise BridgeError(f"读取插件连接描述符失败: {exc}") from exc
        if not isinstance(data, dict) or data.get("protocol") != 1:
            raise BridgeError("插件连接描述符协议版本不兼容")
        host = data.get("host")
        port = data.get("port")
        token = data.get("token")
        pid = data.get("pid")
        if host != "127.0.0.1" or not isinstance(port, int) or not isinstance(token, str) or not isinstance(pid, int):
            raise BridgeError("插件连接描述符字段无效")
        if not _pid_alive(pid):
            raise BridgeError(f"游戏进程（PID={pid}）未在运行，endpoint.json 为旧会话残留")
        return data

    def _recv_exact(self, sock: socket.socket, count: int) -> bytes:
        buf = bytearray()
        while len(buf) < count:
            chunk = sock.recv(count - len(buf))
            if not chunk:
                raise BridgeError("与插件服务的连接已断开")
            buf.extend(chunk)
        return bytes(buf)

    def _round_trip_locked(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._socket is None:
            raise BridgeError("插件未连接")
        encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        if len(encoded) > MAX_MESSAGE_BYTES:
            raise BridgeError("插件请求体过大")
        self._socket.sendall(struct.pack("!I", len(encoded)) + encoded)
        raw_len = self._recv_exact(self._socket, 4)
        length = struct.unpack("!I", raw_len)[0]
        if length == 0 or length > MAX_MESSAGE_BYTES:
            raise BridgeError(f"插件返回了非法帧长度: {length}")
        body = self._recv_exact(self._socket, length)
        resp = json.loads(body.decode("utf-8"))
        if not isinstance(resp, dict):
            raise BridgeError("插件响应格式无效")
        return resp

    def connect(self) -> dict[str, Any]:
        """读取 endpoint.json、握手鉴权并启动后台心跳线程。"""
        with self._lock:
            self.close()
            endpoint = self.read_endpoint()
            sock = socket.create_connection((endpoint["host"], endpoint["port"]), timeout=RPC_TIMEOUT)
            sock.settimeout(RPC_TIMEOUT)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            self._socket = sock
            try:
                resp = self._round_trip_locked(
                    {
                        "op": "hello",
                        "protocol": 1,
                        "token": endpoint["token"],
                    }
                )
                if not resp.get("ok"):
                    raise BridgeError(str(resp.get("error", "插件握手失败")))
                self.pid = int(endpoint["pid"])
                self.bundle_id = str(endpoint.get("bundle_id", ""))
                self.last_status = resp
                self._start_heartbeat()
                return resp
            except Exception:
                self.close()
                raise

    def _start_heartbeat(self) -> None:
        self._stop_heartbeat.clear()
        thread = threading.Thread(
            target=self._heartbeat_loop,
            name="zzz-mac-bridge-heartbeat",
            daemon=True,
        )
        self._heartbeat_thread = thread
        thread.start()

    def _heartbeat_loop(self) -> None:
        while not self._stop_heartbeat.wait(HEARTBEAT_INTERVAL):
            try:
                with self._lock:
                    if self._socket is None:
                        return
                    resp = self._round_trip_locked({"op": "ping"})
                    if not resp.get("ok"):
                        self.close()
                        return
            except Exception:
                self.close()
                return

    def request(self, op: str, **params: Any) -> dict[str, Any]:
        payload: dict[str, Any] = {"op": op, **params}
        with self._lock:
            if self._socket is None:
                self.connect()
            try:
                resp = self._round_trip_locked(payload)
            except Exception as exc:
                self.close()
                raise BridgeError(f"插件请求 {op} 失败: {exc}") from exc
            if not resp.get("ok"):
                raise BridgeError(str(resp.get("error", f"插件拒绝请求 {op}")))
            return resp

    def status(self) -> dict[str, Any]:
        resp = self.request("status")
        self.last_status = resp
        return resp

    def begin(self) -> dict[str, Any]:
        return self.request("begin")

    def end(self) -> dict[str, Any]:
        return self.request("end")

    def set_profile(self, profile: str) -> dict[str, Any]:
        return self.request("gamepad_profile", profile=profile)

    def reconnect_gamepad(self) -> dict[str, Any]:
        return self.request("gamepad_reconnect")

    def set_key(self, key: str, down: bool) -> dict[str, Any]:
        return self.request("gamepad_key", key=key, down=bool(down))

    def set_button(self, button: str, value: float) -> dict[str, Any]:
        return self.request("gamepad_button", button=button, value=float(value))

    def set_trigger(self, side: str, value: float) -> dict[str, Any]:
        return self.request("gamepad_trigger", side=side, value=float(value))

    def set_stick(self, side: str, x: float, y: float) -> dict[str, Any]:
        return self.request("gamepad_stick", side=side, x=float(x), y=float(y))

    def reset_gamepad(self) -> dict[str, Any]:
        return self.request("gamepad_reset")

    def set_desktop_key(self, key: str, down: bool) -> dict[str, Any]:
        return self.request("key", key=key, down=bool(down))

    def mouse_move(self, nx: float, ny: float) -> dict[str, Any]:
        return self.request(
            "mouse_move",
            nx=max(0.0, min(1.0, float(nx))),
            ny=max(0.0, min(1.0, float(ny))),
        )

    def mouse_button(
        self,
        button: int,
        down: bool,
        *,
        nx: float | None = None,
        ny: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"button": int(button), "down": bool(down)}
        if nx is not None and ny is not None:
            params["nx"] = max(0.0, min(1.0, float(nx)))
            params["ny"] = max(0.0, min(1.0, float(ny)))
        return self.request("mouse_button", **params)

    def mouse_delta(self, dx: float, dy: float) -> dict[str, Any]:
        return self.request("mouse_delta", dx=float(dx), dy=float(dy))

    def mouse_scroll(
        self,
        dx: float,
        dy: float,
        *,
        nx: float | None = None,
        ny: float | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"dx": float(dx), "dy": float(dy)}
        if nx is not None and ny is not None:
            params["nx"] = max(0.0, min(1.0, float(nx)))
            params["ny"] = max(0.0, min(1.0, float(ny)))
        return self.request("mouse_scroll", **params)

    def reset_all_inputs(self) -> dict[str, Any]:
        return self.request("input_reset")

    def align_window(
        self,
        width: int = 1920,
        height: int = 1080,
        *,
        mode: str = "physical",
        lock_aspect: bool = True,
        lock_size: bool = False,
    ) -> dict[str, Any]:
        return self.request(
            "window_resize",
            width=int(width),
            height=int(height),
            mode=mode,
            lock_aspect=bool(lock_aspect),
            lock_size=bool(lock_size),
        )

    def activate_window(self) -> dict[str, Any]:
        return self.request("window_activate")

    def close(self) -> None:
        self._stop_heartbeat.set()
        with self._lock:
            if self._socket is not None:
                with contextlib.suppress(OSError):
                    self._socket.close()
                self._socket = None
        thread = self._heartbeat_thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=0.5)
        self._heartbeat_thread = None

    def wait_until_ready(self, timeout: float = 10.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        last_err: Exception | None = None
        while time.monotonic() < deadline:
            try:
                return self.connect()
            except Exception as exc:
                last_err = exc
                time.sleep(0.25)
        raise BridgeError(f"等待插件就绪超时: {last_err}")

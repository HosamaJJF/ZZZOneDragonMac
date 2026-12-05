from __future__ import annotations

import ctypes
import logging
import sys
import threading
from pathlib import Path

import numpy as np
import psutil

from zzz_mac.config import SUPPORTED_BUNDLE_IDS
from zzz_mac.paths import get_audio_tap_dylib_path as _get_audio_tap_dylib_path

logger = logging.getLogger("zzz_mac.audio")

_LIB_LOCK = threading.Lock()
_AUDIO_TAP_LIB: ctypes.CDLL | None = None
_AUDIO_TAP_LIB_TRIED = False
_LAST_AUDIO_ERROR: str = ""


class ProcessAudioCaptureError(RuntimeError):
    """macOS 进程音频捕获失败。"""


def get_audio_tap_dylib_path() -> Path:
    return _get_audio_tap_dylib_path()


def _load_audio_tap_lib() -> ctypes.CDLL | None:
    global _AUDIO_TAP_LIB, _AUDIO_TAP_LIB_TRIED
    with _LIB_LOCK:
        if _AUDIO_TAP_LIB_TRIED:
            return _AUDIO_TAP_LIB
        _AUDIO_TAP_LIB_TRIED = True
        if sys.platform != "darwin":
            return None
        dylib = get_audio_tap_dylib_path()
        if not dylib.is_file():
            logger.warning("未找到 macOS 进程音频捕获库: %s（请执行 cmake --build build）", dylib)
            return None
        try:
            lib = ctypes.CDLL(str(dylib))
            lib.zzz_audio_tap_is_supported.argtypes = []
            lib.zzz_audio_tap_is_supported.restype = ctypes.c_int

            lib.zzz_audio_tap_open.argtypes = [
                ctypes.c_int32,
                ctypes.c_int32,
                ctypes.c_int32,
                ctypes.c_char_p,
                ctypes.c_int32,
            ]
            lib.zzz_audio_tap_open.restype = ctypes.c_void_p

            lib.zzz_audio_tap_read.argtypes = [
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_int32,
                ctypes.c_int32,
                ctypes.c_char_p,
                ctypes.c_int32,
            ]
            lib.zzz_audio_tap_read.restype = ctypes.c_int32

            lib.zzz_audio_tap_get_source_sample_rate.argtypes = [ctypes.c_void_p]
            lib.zzz_audio_tap_get_source_sample_rate.restype = ctypes.c_int32

            lib.zzz_audio_tap_get_source_channels.argtypes = [ctypes.c_void_p]
            lib.zzz_audio_tap_get_source_channels.restype = ctypes.c_int32

            lib.zzz_audio_tap_close.argtypes = [ctypes.c_void_p]
            lib.zzz_audio_tap_close.restype = None

            _AUDIO_TAP_LIB = lib
            return lib
        except Exception as exc:
            logger.warning("加载 %s 失败: %s", dylib, exc)
            return None


def is_process_audio_capture_supported() -> bool:
    """检查当前 macOS 环境是否支持 CoreAudio Process Tap（要求 macOS 14.2+ 且已构建 libZZZAudioTap.dylib）。"""
    lib = _load_audio_tap_lib()
    if lib is None:
        return False
    return bool(lib.zzz_audio_tap_is_supported())


def find_game_process_pid(
    bundle_ids: tuple[str, ...] = SUPPORTED_BUNDLE_IDS,
) -> int | None:
    """查找正在运行的 PlayCover 绝区零进程 PID。"""
    markers = tuple(f"{bid}.app" for bid in bundle_ids)
    try:
        for proc in psutil.process_iter(["pid", "name", "exe"]):
            info = proc.info
            exe = info.get("exe") or ""
            name = info.get("name") or ""
            if any(marker in exe for marker in markers) or name == "ZenlessZoneZero":
                pid = info.get("pid")
                if isinstance(pid, int) and pid > 0:
                    return pid
    except Exception:
        pass
    return None


def get_pid_by_hwnd(hwnd: int | None) -> int | None:
    """兼容上游按窗口句柄查 PID 的接口：macOS 下 hwnd 直接承载游戏 PID，缺失时自动检索进程。"""
    if isinstance(hwnd, int) and hwnd > 0:
        return hwnd
    return find_game_process_pid()


def get_last_audio_error() -> str:
    return _LAST_AUDIO_ERROR


class ProcessAudioCapture:
    """基于 macOS CoreAudio Process Tap 的单进程实时音频捕获（兼容上游 WASAPI 接口）。"""

    def __init__(self, pid: int, sample_rate: int, channels: int) -> None:
        self.pid: int = int(pid)
        self.sample_rate: int = int(sample_rate)
        self.channels: int = int(channels)
        self._handle: int | None = None
        self._source_sample_rate: int = 0
        self._source_channels: int = 0
        self._max_frames: int = max(4096, int(self.sample_rate * 0.25))
        self._buf: np.ndarray = np.empty((self._max_frames, self.channels), dtype=np.float32)

    @property
    def source_sample_rate(self) -> int:
        return self._source_sample_rate

    @property
    def source_channels(self) -> int:
        return self._source_channels

    def __enter__(self) -> ProcessAudioCapture:
        self.open()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    def open(self) -> None:
        global _LAST_AUDIO_ERROR
        lib = _load_audio_tap_lib()
        if lib is None:
            _LAST_AUDIO_ERROR = f"未加载音频捕获库 {get_audio_tap_dylib_path()}"
            raise ProcessAudioCaptureError(_LAST_AUDIO_ERROR)

        err_buf = ctypes.create_string_buffer(512)
        handle = lib.zzz_audio_tap_open(
            self.pid,
            self.sample_rate,
            self.channels,
            err_buf,
            len(err_buf),
        )
        if not handle:
            msg = err_buf.value.decode("utf-8", errors="replace").strip() or "打开 CoreAudio Process Tap 失败"
            _LAST_AUDIO_ERROR = msg
            raise ProcessAudioCaptureError(msg)

        _LAST_AUDIO_ERROR = ""
        self._handle = int(handle)
        self._source_sample_rate = int(lib.zzz_audio_tap_get_source_sample_rate(self._handle))
        self._source_channels = int(lib.zzz_audio_tap_get_source_channels(self._handle))
        logger.info(
            "CoreAudio Process Tap 已启动: pid=%d source=%dHz/%dch -> target=%dHz/%dch",
            self.pid,
            self._source_sample_rate,
            self._source_channels,
            self.sample_rate,
            self.channels,
        )

    def read(self, timeout_ms: int) -> np.ndarray:
        """读取捕获到的重采样音频，返回 shape=(帧数, 声道数) 的 float32 数组。"""
        if not self._handle:
            return np.empty((0, self.channels), dtype=np.float32)
        lib = _load_audio_tap_lib()
        if lib is None:
            return np.empty((0, self.channels), dtype=np.float32)

        err_buf = ctypes.create_string_buffer(256)
        ptr = self._buf.ctypes.data_as(ctypes.POINTER(ctypes.c_float))
        frames = int(
            lib.zzz_audio_tap_read(
                self._handle,
                ptr,
                self._max_frames,
                max(0, int(timeout_ms)),
                err_buf,
                len(err_buf),
            )
        )
        if frames < 0:
            msg = err_buf.value.decode("utf-8", errors="replace").strip() or "读取音频流失败"
            raise ProcessAudioCaptureError(msg)
        if frames == 0:
            return np.empty((0, self.channels), dtype=np.float32)
        return self._buf[:frames].copy()

    def close(self) -> None:
        handle = self._handle
        self._handle = None
        if handle:
            lib = _load_audio_tap_lib()
            if lib is not None:
                lib.zzz_audio_tap_close(handle)

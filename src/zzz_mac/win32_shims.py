from __future__ import annotations

import ctypes
import sys
import types
from typing import Any


class _Win32StubError(RuntimeError):
    """macOS 环境下不应在运行期触发的 Windows 专有调用。"""


class _WinDllFuncStub:
    """模拟 ctypes.windll.<dll>.<func>，允许设置 argtypes/restype 并在调用时安全返回 0。"""

    def __init__(self, name: str) -> None:
        self.__name__ = name
        self.argtypes: Any = None
        self.restype: Any = None

    def __call__(self, *_args: Any, **_kwargs: Any) -> int:
        return 0


class _WinDllLibStub:
    """模拟 ctypes.windll.<dll> 动态库句柄。"""

    def __init__(self, name: str) -> None:
        self._name = name
        self._funcs: dict[str, _WinDllFuncStub] = {}

    def __getattr__(self, item: str) -> Any:
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(item)
        func = self._funcs.get(item)
        if func is None:
            func = _WinDllFuncStub(f"{self._name}.{item}")
            self._funcs[item] = func
        return func


class _WinDllLoaderStub:
    """模拟 ctypes.windll 库加载器。"""

    def __init__(self) -> None:
        self._libs: dict[str, _WinDllLibStub] = {}

    def __getattr__(self, item: str) -> Any:
        if item.startswith("__") and item.endswith("__"):
            raise AttributeError(item)
        lib = self._libs.get(item)
        if lib is None:
            lib = _WinDllLibStub(item)
            self._libs[item] = lib
        return lib

    def __call__(self, name: str, *_args: Any, **_kwargs: Any) -> _WinDllLibStub:
        return self.__getattr__(name)


class _WinRegKeyStub:
    """模拟 winreg.HKEYType 上下文管理器。"""

    def __enter__(self) -> _WinRegKeyStub:
        return self

    def __exit__(self, *_exc: Any) -> bool:
        return False


def _make_stub_module(name: str, attrs: dict[str, Any] | None = None) -> types.ModuleType:
    mod = types.ModuleType(name)
    mod.__dict__["__zzz_mac_shim__"] = True
    if attrs:
        mod.__dict__.update(attrs)

    def _missing(attr: str) -> Any:
        if attr.startswith("__") and attr.endswith("__"):
            raise AttributeError(attr)

        def _noop(*_args: Any, **_kwargs: Any) -> Any:
            return 0

        return _noop

    mod.__getattr__ = _missing  # type: ignore[attr-defined]
    return mod


class _Win32WindowStub:
    """供上游 pc_game_window.py 类型注解解析使用的 Win32Window 占位类。"""

    _hWnd: int = 0
    title: str = ""
    isActive: bool = False

    def activate(self) -> None:
        return None

    def restore(self) -> None:
        return None

    def minimize(self) -> None:
        return None

    def close(self) -> None:
        return None


def install_win32_shims() -> list[str]:
    """在导入上游模块前，仅在非 Windows 平台为缺失的 Win32 模块挂上内存桩。"""
    if sys.platform == "win32":
        return []

    installed: list[str] = []

    specs: dict[str, dict[str, Any]] = {
        "pywintypes": {"error": _Win32StubError},
        "win32con": {
            "WM_ACTIVATE": 0x0006,
            "WA_ACTIVE": 1,
            "WM_LBUTTONDOWN": 0x0201,
            "WM_LBUTTONUP": 0x0202,
            "WM_MOUSEMOVE": 0x0200,
            "MK_LBUTTON": 0x0001,
            "CF_UNICODETEXT": 13,
            "SRCCOPY": 0x00CC0020,
        },
        "win32api": {
            "SetCursorPos": lambda _pos: None,
            "GetKeyState": lambda _vk: 0,
            "GetAsyncKeyState": lambda _vk: 0,
        },
        "win32gui": {
            "GetForegroundWindow": lambda: 0,
            "SetForegroundWindow": lambda _hwnd: None,
            "SendMessage": lambda *_args: 0,
            "PostMessage": lambda *_args: 0,
            "ClientToScreen": lambda _hwnd, pt: pt,
            "IsWindow": lambda _hwnd: False,
            "IsIconic": lambda _hwnd: False,
            "GetWindowRect": lambda _hwnd: (0, 0, 0, 0),
            "GetClientRect": lambda _hwnd: (0, 0, 0, 0),
        },
        "win32ui": {
            "error": _Win32StubError,
        },
        "win32clipboard": {
            "OpenClipboard": lambda: None,
            "EmptyClipboard": lambda: None,
            "CloseClipboard": lambda: None,
            "SetClipboardText": lambda *_args: None,
            "GetClipboardData": lambda *_args: "",
        },
        "win32process": {
            "GetWindowThreadProcessId": lambda _hwnd: (0, 0),
        },
        "winreg": {
            "HKEY_CURRENT_USER": 0x80000001,
            "KEY_READ": 0x20019,
            "KEY_WRITE": 0x20006,
            "REG_SZ": 1,
            "OpenKey": lambda *_args, **_kwargs: _WinRegKeyStub(),
            "CreateKeyEx": lambda *_args, **_kwargs: _WinRegKeyStub(),
            "QueryValueEx": lambda *_args, **_kwargs: ("", 1),
            "SetValueEx": lambda *_args, **_kwargs: None,
            "DeleteValue": lambda *_args, **_kwargs: None,
        },
        "pygetwindow": {
            "Win32Window": _Win32WindowStub,
            "getWindowsWithTitle": lambda _title: [],
        },
    }

    if not hasattr(ctypes, "windll"):
        ctypes.windll = _WinDllLoaderStub()  # type: ignore[attr-defined]
        installed.append("ctypes.windll")
    if not hasattr(ctypes, "WinDLL"):
        ctypes.WinDLL = _WinDllLoaderStub()  # type: ignore[attr-defined]
        installed.append("ctypes.WinDLL")

    for mod_name, attrs in specs.items():
        existing = sys.modules.get(mod_name)
        if existing is None:
            sys.modules[mod_name] = _make_stub_module(mod_name, attrs)
            installed.append(mod_name)
        elif mod_name == "pygetwindow":
            # 若真实 pygetwindow 已在 macOS 下先被导入，补齐其缺失的 Win32 占位符号
            for attr_name, attr_val in attrs.items():
                if not hasattr(existing, attr_name):
                    setattr(existing, attr_name, attr_val)
                    installed.append(f"{mod_name}.{attr_name}")

    return installed

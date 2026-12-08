# -*- mode: python ; coding: utf-8 -*-

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_dynamic_libs,
    collect_submodules,
)

REPO_ROOT = Path(SPECPATH).resolve().parent
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zzz_mac import __version__ as APP_VERSION  # noqa: E402

ICON_PATH = REPO_ROOT / "build" / "ZZZOneDragonMac.icns"
icon_arg = str(ICON_PATH) if ICON_PATH.is_file() else None

# 将 macOS 运行时基准清单作为 `_MEIPASS/module_manifest.py` 打入包内，
# 供上游 runtime_compatibility.load_runtime_manifest() 在热更新前检查新增导入兼容性
MODULE_MANIFEST_COPY = REPO_ROOT / "build" / "module_manifest.py"
MODULE_MANIFEST_COPY.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(REPO_ROOT / "packaging" / "runtime_manifest.py", MODULE_MANIFEST_COPY)

datas = [
    (str(MODULE_MANIFEST_COPY), "."),
]
datas += collect_data_files("certifi")
datas += collect_data_files("qfluentwidgets")
datas += collect_data_files("qframelesswindow")

binaries = []
binaries += collect_dynamic_libs("cryptography")
binaries += collect_dynamic_libs("onnxruntime")
binaries += collect_dynamic_libs("pygit2")

hiddenimports = [
    "_cffi_backend",
    "yaml",
    "yaml._yaml",
    *collect_submodules("zzz_mac"),
    *collect_submodules("cryptography"),
    *collect_submodules("qfluentwidgets"),
    *collect_submodules("qframelesswindow"),
    *collect_submodules("pygit2"),
    *collect_submodules("pynput"),
]

# 严禁将上游源码打包进 .app，确保上游代码放在用户数据目录并支持热更新
excludes = [
    "one_dragon",
    "one_dragon_qt",
    "zzz_od",
    "onnxocr",
    "pytest",
    "ruff",
    "tkinter",
    "_tkinter",
    "matplotlib",
    "IPython",
    "jupyter",
]

a = Analysis(
    [
        str(REPO_ROOT / "packaging" / "entrypoint.py"),
        str(REPO_ROOT / "packaging" / "runtime_manifest.py"),
    ],
    pathex=[str(SRC_DIR)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# 裁剪 PySide6.QtQml 钩子顺带拖入但本项目完全未使用的巨型 Qt 子框架（如 285MB QtWebEngineCore）
_PRUNE_QT_TOKENS = (
    "QtWebEngine",
    "QtWebChannel",
    "QtWebSockets",
    "QtWebView",
    "Qt3D",
    "QtQuick3D",
    "QtPdf",
    "QtCharts",
    "QtGraphs",
    "QtDataVisualization",
    "QtVirtualKeyboard",
    "QtLocation",
    "QtPositioning",
    "QtSensors",
    "QtBluetooth",
    "QtNfc",
    "QtRemoteObjects",
    "QtScxml",
    "QtStateMachine",
    "QtSpatialAudio",
    "QtTextToSpeech",
    "QtDesigner",
    "QtHelp",
    "QtTest",
    "QtSql",
)


def _keep_toc_entry(entry) -> bool:  # type: ignore[no-untyped-def]
    dest = str(entry[0])
    src = str(entry[1])
    return not any(tok in dest or tok in src for tok in _PRUNE_QT_TOKENS)


a.binaries = [e for e in a.binaries if _keep_toc_entry(e)]
a.datas = [e for e in a.datas if _keep_toc_entry(e)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ZZZOneDragonMac",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=os.environ.get("ZZZ_MAC_TARGET_ARCH", "arm64"),
    codesign_identity=None,
    entitlements_file=None,
    icon=icon_arg,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="ZZZOneDragonMac",
)

app = BUNDLE(
    coll,
    name="ZZZOneDragonMac.app",
    icon=icon_arg,
    bundle_identifier="com.zzzonemac.app",
    version=APP_VERSION,
    info_plist={
        "CFBundleName": "ZZZOneDragonMac",
        "CFBundleDisplayName": "绝区零 一条龙",
        "CFBundleShortVersionString": APP_VERSION,
        "CFBundleVersion": APP_VERSION,
        "LSMinimumSystemVersion": "14.2",
        "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
        "NSAudioCaptureUsageDescription": "用于按进程捕获 PlayCover 中《绝区零》的游戏音效，以支持战斗声音闪避识别。",
        "NSScreenCaptureUsageDescription": "用于捕获系统音频与游戏状态辅助识别。",
        "NSAppleEventsUsageDescription": "用于启动和管理 PlayCover 中的《绝区零》应用。",
    },
)

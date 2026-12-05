from __future__ import annotations

import hashlib
import os
import struct
import sys
import uuid
from pathlib import Path

APP_NAME = "ZZZOneDragonMac"
LAUNCH_AGENT_LABEL = "com.zzzonemac.onedragon"
ENV_DATA_DIR = "ZZZ_MAC_DATA_DIR"

BRIDGE_DYLIB_NAME = "libZZZPlayCoverBridge.dylib"
AUDIO_TAP_DYLIB_NAME = "libZZZAudioTap.dylib"


def is_frozen_app() -> bool:
    """判断当前是否运行在打包后的独立 .app / 冻结可执行环境中。"""
    return bool(getattr(sys, "frozen", False))


def get_bundle_app_path() -> Path | None:
    """冻结运行时返回外层 `.app` 路径，源码运行时返回 None。"""
    if not is_frozen_app():
        return None
    exe = Path(os.path.abspath(sys.executable))
    for parent in exe.parents:
        if parent.suffix == ".app":
            return parent
    return None


def get_source_repo_root() -> Path | None:
    """源码检出模式下返回仓库根目录；打包或外部安装模式下返回 None。"""
    if is_frozen_app():
        return None
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "zzz_mac").is_dir():
            return parent
    return None


def get_data_dir() -> Path:
    """返回可写用户数据根目录（存放 config/、upstream/、locks/ 等）。

    优先级：
    1. 环境变量 ``ZZZ_MAC_DATA_DIR``（便于测试或自定义数据盘位置）
    2. 源码开发模式：仓库根目录（与既有工作区布局完全兼容）
    3. 打包 .app / 独立安装模式：``~/Library/Application Support/ZZZOneDragonMac``
       （确保后续直接覆盖替换 .app 更新启动器时，配置与上游仓库完整保留）
    """
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if override:
        return Path(override).expanduser().resolve()
    repo = get_source_repo_root()
    if repo is not None:
        return repo
    return Path.home() / "Library" / "Application Support" / APP_NAME


def get_config_dir() -> Path:
    """返回 macOS 适配层配置目录。"""
    return get_data_dir() / "config"


def get_logs_dir() -> Path:
    """返回定时任务与适配层运行日志目录。"""
    override = os.environ.get(ENV_DATA_DIR, "").strip()
    if not override and is_frozen_app():
        return Path.home() / "Library" / "Logs" / APP_NAME
    return get_data_dir() / "logs"


def get_locks_dir() -> Path:
    """返回互斥锁目录（防止无头/定时任务重复并发执行）。"""
    return get_data_dir() / "locks"


def get_default_upstream_dir() -> Path:
    """返回默认纯净上游仓库路径。"""
    return get_data_dir() / "upstream"


def get_launch_agent_plist_path(label: str = LAUNCH_AGENT_LABEL) -> Path:
    """返回 macOS launchd LaunchAgent plist 路径。"""
    return Path.home() / "Library" / "LaunchAgents" / f"{label}.plist"


def get_native_library_search_dirs() -> list[Path]:
    """按优先级返回内置原生 dylib 的查找目录（兼顾 .app 打包与本地 cmake 构建）。"""
    candidates: list[Path] = []
    if is_frozen_app():
        bundle = get_bundle_app_path()
        if bundle is not None:
            candidates.append(bundle / "Contents" / "Frameworks")
            candidates.append(bundle / "Contents" / "Resources")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            mp = Path(meipass)
            candidates.extend([mp, mp / "lib", mp / "native"])
        candidates.append(Path(os.path.abspath(sys.executable)).parent)
    else:
        repo = get_source_repo_root()
        if repo is not None:
            candidates.append(repo / "build")
    candidates.append(get_data_dir() / "native")

    deduped: list[Path] = []
    seen: set[Path] = set()
    for d in candidates:
        if d not in seen:
            seen.add(d)
            deduped.append(d)
    return deduped


def find_native_library(filename: str) -> Path:
    """按优先级定位原生动态库文件；若尚不存在则返回首选预期路径。"""
    dirs = get_native_library_search_dirs()
    for directory in dirs:
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return dirs[0] / filename


def get_bridge_dylib_path() -> Path:
    """返回 PlayCover 桥接插件 libZZZPlayCoverBridge.dylib 路径。"""
    return find_native_library(BRIDGE_DYLIB_NAME)


def get_audio_tap_dylib_path() -> Path:
    """返回 macOS CoreAudio Process Tap 库 libZZZAudioTap.dylib 路径。"""
    return find_native_library(AUDIO_TAP_DYLIB_NAME)


def get_self_launch_command(*args: str) -> list[str]:
    """构造重新拉起自身的命令行（重启 GUI / launchd 定时任务通用）。

    源码模式保留虚拟环境 Python 符号链接路径（不 resolve），确保依赖环境一致；
    打包 .app 模式下直接调用自身可执行文件，无需外部 Python。
    """
    exe = os.path.abspath(sys.executable)
    if is_frozen_app():
        return [exe, *args]
    return [exe, "-m", "zzz_mac", *args]


def read_macho_uuid(path: Path) -> str | None:
    """纯 Python 解析 Mach-O 64 位头中的 LC_UUID（不受 ad-hoc codesign 影响，无需 Xcode 工具链）。"""
    try:
        if not path.is_file():
            return None
        with path.open("rb") as fp:
            header = fp.read(32)
            if len(header) < 32:
                return None
            magic = struct.unpack_from("<I", header, 0)[0]
            if magic != 0xFEEDFACF:  # MH_MAGIC_64
                return None
            ncmds = struct.unpack_from("<I", header, 16)[0]
            sizeofcmds = struct.unpack_from("<I", header, 20)[0]
            cmds = fp.read(sizeofcmds)
        offset = 0
        for _ in range(ncmds):
            if offset + 8 > len(cmds):
                break
            cmd, cmdsize = struct.unpack_from("<II", cmds, offset)
            if cmdsize < 8 or offset + cmdsize > len(cmds):
                break
            if cmd == 0x1B and cmdsize >= 24:  # LC_UUID
                raw_uuid = cmds[offset + 8 : offset + 24]
                return str(uuid.UUID(bytes=raw_uuid)).upper()
            offset += cmdsize
        return None
    except OSError:
        return None


def file_sha256(path: Path) -> str | None:
    """计算文件 SHA-256 摘要，文件不可读时返回 None。"""
    try:
        if not path.is_file():
            return None
        digest = hashlib.sha256()
        with path.open("rb") as fp:
            for chunk in iter(lambda: fp.read(65536), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def is_plugin_sync_needed(source_dylib: Path, installed_dylib: Path) -> bool:
    """判断内置/新编译的桥接插件是否与 PlayCover 已安装副本不一致（需要同步）。

    优先比对 Mach-O LC_UUID（避免 ad-hoc 重签导致误报），非 Mach-O 文件回退到 SHA-256。
    """
    if not source_dylib.is_file():
        return False
    if not installed_dylib.is_file():
        return True
    src_uuid = read_macho_uuid(source_dylib)
    dst_uuid = read_macho_uuid(installed_dylib)
    if src_uuid is not None and dst_uuid is not None:
        return src_uuid != dst_uuid
    src_hash = file_sha256(source_dylib)
    if src_hash is None:
        return False
    return file_sha256(installed_dylib) != src_hash


def describe_runtime_layout() -> dict[str, str]:
    """返回当前运行时目录分层信息（供自检与排障使用）。"""
    bundle = get_bundle_app_path()
    return {
        "mode": "app" if is_frozen_app() else "source",
        "bundle_app": str(bundle) if bundle is not None else "",
        "data_dir": str(get_data_dir()),
        "logs_dir": str(get_logs_dir()),
        "upstream_dir": str(get_default_upstream_dir()),
        "bridge_dylib": str(get_bridge_dylib_path()),
        "audio_tap_dylib": str(get_audio_tap_dylib_path()),
    }

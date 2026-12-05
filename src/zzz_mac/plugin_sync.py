from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from zzz_mac.config import (
    MacBridgeConfig,
    playcover_app_path,
    playcover_app_plugin_path,
    playcover_user_plugin_path,
)
from zzz_mac.paths import is_plugin_sync_needed

logger = logging.getLogger("zzz_mac.plugin_sync")


@dataclass(frozen=True)
class PluginSyncResult:
    """PlayCover 桥接插件安装或自动同步结果。"""

    status: str  # synced | up_to_date | skipped | error
    updated: bool
    message: str
    installed_paths: tuple[Path, ...] = ()


def find_vtool() -> str | None:
    """查找 macOS vtool 可执行文件（仅本地非 Catalyst 构建产物需转换平台时使用）。"""
    candidates = [
        "/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin/vtool",
        "/Library/Developer/CommandLineTools/usr/bin/vtool",
        shutil.which("vtool") or "",
    ]
    for path in candidates:
        if path and Path(path).is_file():
            return path
    try:
        res = subprocess.run(
            ["/usr/bin/xcrun", "--find", "vtool"],
            capture_output=True,
            text=True,
            check=True,
        )
        found = res.stdout.strip()
        if found and Path(found).is_file():
            return found
    except Exception:
        pass
    return None


def parse_vtool_platform(vtool_output: str) -> str | None:
    for line in vtool_output.splitlines():
        stripped = line.strip()
        if stripped.startswith("platform "):
            return stripped.split(None, 1)[1].strip().upper()
    return None


def inspect_macho_platform(dylib_path: Path) -> str | None:
    vtool = find_vtool()
    if not vtool or not dylib_path.is_file():
        return None
    try:
        res = subprocess.run(
            [vtool, "-show-build", str(dylib_path)],
            capture_output=True,
            text=True,
            check=True,
        )
    except Exception:
        return None
    return parse_vtool_platform(res.stdout)


def ensure_maccatalyst_platform(dylib_path: Path) -> str | None:
    """确保插件 Mach-O 平台为 MACCATALYST（打包版内置产物已是 Catalyst，无需 vtool）。"""
    plat = inspect_macho_platform(dylib_path)
    if plat == "MACCATALYST":
        return plat

    vtool = find_vtool()
    if not vtool:
        return plat

    subprocess.run(
        [
            vtool,
            "-set-build-version",
            "maccatalyst",
            "15.0",
            "18.0",
            "-replace",
            "-output",
            str(dylib_path),
            str(dylib_path),
        ],
        check=True,
    )
    return inspect_macho_platform(dylib_path)


def install_playcover_plugin(cfg: MacBridgeConfig) -> PluginSyncResult:
    """将桥接插件复制到 PlayCover UserPlugins 与应用包内并执行去隔离 + ad-hoc 签名。"""
    src = cfg.dylib_build_path
    if not src.is_file():
        return PluginSyncResult(
            status="error",
            updated=False,
            message=f"未找到桥接插件文件: {src}",
        )

    app_path = playcover_app_path(cfg.bundle_id)
    try:
        app_exists = app_path.is_dir()
    except OSError as exc:
        return PluginSyncResult(
            status="error",
            updated=False,
            message=f"无法访问 PlayCover 应用目录 {app_path}: {exc}",
        )
    if not app_exists:
        return PluginSyncResult(
            status="error",
            updated=False,
            message=f"未找到 PlayCover 绝区零应用目录: {app_path}",
        )

    targets = (
        playcover_user_plugin_path(cfg.bundle_id),
        playcover_app_plugin_path(cfg.bundle_id),
    )
    installed: list[Path] = []
    warnings: list[str] = []

    try:
        for dst in targets:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            plat = ensure_maccatalyst_platform(dst)
            if plat and plat != "MACCATALYST":
                warnings.append(f"{dst.name} 平台为 {plat}")
            subprocess.run(
                ["/usr/bin/xattr", "-d", "com.apple.quarantine", str(dst)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
            subprocess.run(
                ["/usr/bin/codesign", "--force", "--sign", "-", str(dst)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                text=True,
                check=True,
            )
            installed.append(dst)
    except Exception as exc:
        return PluginSyncResult(
            status="error",
            updated=False,
            message=f"安装或签名桥接插件失败: {exc}",
            installed_paths=tuple(installed),
        )

    msg = f"已同步 PlayCover 桥接插件到 {len(installed)} 处目录（重启游戏后生效）"
    if warnings:
        msg += f"（警告: {'; '.join(warnings)}）"
    return PluginSyncResult(
        status="synced",
        updated=True,
        message=msg,
        installed_paths=tuple(installed),
    )


def sync_playcover_plugin_if_needed(cfg: MacBridgeConfig) -> PluginSyncResult:
    """启动器自动检测：若内置/本地桥接插件与 PlayCover 已安装副本不一致则自动同步。"""
    src = cfg.dylib_build_path
    if not src.is_file():
        return PluginSyncResult("skipped", False, "未找到内置桥接插件，跳过同步")

    app_path = playcover_app_path(cfg.bundle_id)
    try:
        if not app_path.is_dir():
            return PluginSyncResult("skipped", False, "未检测到 PlayCover 绝区零，跳过插件同步")
        user_dst = playcover_user_plugin_path(cfg.bundle_id)
        app_dst = playcover_app_plugin_path(cfg.bundle_id)
        need_sync = is_plugin_sync_needed(src, user_dst) or is_plugin_sync_needed(src, app_dst)
    except OSError as exc:
        logger.debug("跳过自动检查 PlayCover 插件: %s", exc)
        return PluginSyncResult("skipped", False, f"跳过插件检查: {exc}")

    if not need_sync:
        return PluginSyncResult("up_to_date", False, "PlayCover 桥接插件已是最新版本")

    logger.info("检测到 PlayCover 桥接插件需要更新，正在自动同步...")
    return install_playcover_plugin(cfg)

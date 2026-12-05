from __future__ import annotations

import importlib
import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

UPSTREAM_REPO_URL = "https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon.git"
ENV_SKIP_AUTO_UPDATE = "ZZZ_MAC_SKIP_AUTO_UPDATE"
_MACOS_EXCLUDE_PATTERNS: tuple[str, ...] = (".DS_Store", "._*")

logger = logging.getLogger("zzz_mac.upstream")


@dataclass(frozen=True)
class UpstreamStatus:
    exists: bool
    is_git_repo: bool
    is_clean: bool
    head_short: str
    dirty_files: tuple[str, ...]
    src_dir: Path


@dataclass(frozen=True)
class StartupSyncResult:
    """启动时自动同步上游代码的结果。"""

    status: str  # skipped | cloned | updated | up_to_date | warning | error
    updated: bool
    message: str


def find_git_executable() -> str:
    """优先寻找可直接执行的 git（兼容受限环境变量场景）。"""
    xcode_git = Path("/Applications/Xcode.app/Contents/Developer/usr/bin/git")
    if xcode_git.is_file():
        return str(xcode_git)
    return shutil.which("git") or "/usr/bin/git"


def ensure_upstream_git_exclude(upstream_dir: Path) -> bool:
    """在 upstream/.git/info/exclude 中忽略 macOS 垃圾文件（.DS_Store / ._*）。

    不修改上游仓库内任何受跟踪文件（包括 .gitignore），即可避免 Finder 生成的
    .DS_Store 被 pygit2.Repository.status() 误判为「检测到程序文件有改动」。
    """
    git_dir = Path(upstream_dir).resolve() / ".git"
    if not git_dir.is_dir():
        return False
    exclude_path = git_dir / "info" / "exclude"
    try:
        exclude_path.parent.mkdir(parents=True, exist_ok=True)
        existing = exclude_path.read_text(encoding="utf-8") if exclude_path.is_file() else ""
        existing_lines = {line.strip() for line in existing.splitlines()}
        missing = [pat for pat in _MACOS_EXCLUDE_PATTERNS if pat not in existing_lines]
        if not missing:
            return False
        suffix = "" if (not existing or existing.endswith("\n")) else "\n"
        addition = "# macOS Finder metadata (added by ZZZOneDragonMac)\n" + "\n".join(missing) + "\n"
        exclude_path.write_text(existing + suffix + addition, encoding="utf-8")
        return True
    except OSError as exc:
        logger.debug("写入 %s 失败: %s", exclude_path, exc)
        return False


def inspect_upstream(upstream_dir: Path) -> UpstreamStatus:
    """检查 upstream/ 上游仓库是否存在、是否纯净（确保上游 Git 自动更新可用）。"""
    upstream_dir = Path(upstream_dir).resolve()
    src_dir = upstream_dir / "src"
    if not upstream_dir.is_dir():
        return UpstreamStatus(False, False, False, "", (), src_dir)
    if not (upstream_dir / ".git").exists():
        return UpstreamStatus(True, False, False, "", (), src_dir)

    git = find_git_executable()
    head = subprocess.run(
        [git, "-C", str(upstream_dir), "rev-parse", "--short", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    status = subprocess.run(
        [git, "-C", str(upstream_dir), "status", "--porcelain"],
        capture_output=True,
        text=True,
        check=False,
    )
    dirty = tuple(
        line
        for line in status.stdout.splitlines()
        if line.strip() and not (line.startswith("?? ") and Path(line[3:].strip()).name == ".DS_Store")
    )
    return UpstreamStatus(
        exists=True,
        is_git_repo=head.returncode == 0,
        is_clean=status.returncode == 0 and len(dirty) == 0,
        head_short=head.stdout.strip(),
        dirty_files=dirty,
        src_dir=src_dir,
    )


def ensure_upstream_cloned(upstream_dir: Path, repo_url: str = UPSTREAM_REPO_URL) -> Path:
    """若 upstream/ 不存在则浅克隆纯净上游仓库；已存在则不改动其内容。"""
    upstream_dir = Path(upstream_dir).resolve()
    if (upstream_dir / ".git").exists() and (upstream_dir / "src").is_dir():
        ensure_upstream_git_exclude(upstream_dir)
        return upstream_dir
    upstream_dir.parent.mkdir(parents=True, exist_ok=True)
    git = find_git_executable()
    subprocess.run(
        [git, "clone", "--depth", "1", repo_url, str(upstream_dir)],
        check=True,
    )
    ensure_upstream_git_exclude(upstream_dir)
    return upstream_dir


def _clear_upstream_src_modules(src_dir: Path, pre_modules: set[str]) -> int:
    """清除同步期间加载的上游源码模块，确保紧接着启动的主程序直接加载新版本代码。"""
    resolved_src = src_dir.resolve()
    removed = 0
    for name in list(set(sys.modules) - pre_modules):
        module = sys.modules.get(name)
        module_file = getattr(module, "__file__", None)
        if not module_file:
            continue
        try:
            if Path(module_file).resolve().is_relative_to(resolved_src):
                sys.modules.pop(name, None)
                removed += 1
        except OSError:
            continue
    importlib.invalidate_caches()
    return removed


def sync_upstream_on_startup(
    upstream_dir: Path,
    *,
    skip: bool = False,
    clone_if_missing: bool = True,
    progress_callback: Callable[[float, str], None] | None = None,
) -> StartupSyncResult:
    """对齐原版启动器 RuntimeLauncher._sync_code()：按 env_config.auto_update_code 在启动时同步上游代码。

    - 自动尊重「自动更新（auto_update_code）」与「强制更新（force_update）」、代码源、分支与代理配置；
    - 更新成功后清除同步阶段导入的上游模块缓存，本次启动直接生效无需二次重启；
    - 网络不可用或同步异常时仅记录告警并继续使用当前本地版本，不阻塞 GUI 或定时任务启动。
    """
    upstream_path = Path(upstream_dir).resolve()
    env_skip = os.environ.pop(ENV_SKIP_AUTO_UPDATE, "").strip().lower()
    if skip or env_skip in ("1", "true", "yes"):
        return StartupSyncResult("skipped", False, "已跳过启动自动更新")

    if not (upstream_path / "src").is_dir():
        if not clone_if_missing:
            return StartupSyncResult("error", False, f"未找到上游源码目录: {upstream_path / 'src'}")
        try:
            logger.info("首次运行，正在拉取上游仓库到 %s ...", upstream_path)
            ensure_upstream_cloned(upstream_path)
            return StartupSyncResult("cloned", True, f"首次拉取上游仓库完成: {upstream_path}")
        except Exception as exc:
            logger.error("首次拉取上游仓库失败: %s", exc)
            return StartupSyncResult("error", False, f"首次拉取上游仓库失败: {exc}")

    ensure_upstream_git_exclude(upstream_path)

    from zzz_mac.win32_shims import install_win32_shims

    pre_modules = set(sys.modules)
    install_win32_shims()
    src_str = str(upstream_path / "src")
    if src_str not in sys.path:
        sys.path.insert(0, src_str)

    try:
        from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext
        from one_dragon.envs.git_service import GitSyncStatus
        from one_dragon.utils import os_utils
        from one_dragon.utils.log_utils import log

        os_utils.set_work_dir(upstream_path)
        env_ctx = OneDragonEnvContext()
        if not env_ctx.env_config.auto_update_code:
            log.info("未开启代码自动更新，跳过启动代码同步")
            return StartupSyncResult("skipped", False, "未开启代码自动更新，跳过")

        log.info(
            "启动自动检查上游代码更新 (branch=%s, force_update=%s)...",
            env_ctx.env_config.git_branch,
            env_ctx.env_config.force_update,
        )

        def _default_progress(_progress: float, msg: str) -> None:
            if msg and "%" not in msg:
                logger.info("[代码同步] %s", msg)

        cb = progress_callback or _default_progress
        sync_status, message = env_ctx.git_service.fetch_latest_code(progress_callback=cb)

        if sync_status is GitSyncStatus.SUCCESS:
            log.info("启动自动更新上游代码成功: %s", message)
            env_ctx.after_app_shutdown()
            _clear_upstream_src_modules(upstream_path / "src", pre_modules)
            return StartupSyncResult("updated", True, message or "更新完成")

        if sync_status is GitSyncStatus.UP_TO_DATE:
            log.info("启动代码检查完成: %s", message)
            return StartupSyncResult("up_to_date", False, message or "当前已是最新版本")

        warn_msg = f"{message}，继续使用当前版本"
        log.warning("启动自动更新代码未完成: %s", warn_msg)
        return StartupSyncResult("warning", False, warn_msg)
    except Exception as exc:
        logger.warning("启动自动检查上游代码失败，继续使用当前版本: %s", exc)
        return StartupSyncResult("warning", False, f"启动自动更新异常: {exc}，继续使用当前版本")

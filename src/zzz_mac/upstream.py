from __future__ import annotations

import contextlib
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
UPSTREAM_REPO_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("GitHub", UPSTREAM_REPO_URL),
    ("CNB", "https://cnb.cool/OneDragon-Anything/ZenlessZoneZero-OneDragon.git"),
    ("Gitee", "https://gitee.com/OneDragon-Anything/ZenlessZoneZero-OneDragon.git"),
)
ENV_SKIP_AUTO_UPDATE = "ZZZ_MAC_SKIP_AUTO_UPDATE"
_MACOS_EXCLUDE_PATTERNS: tuple[str, ...] = (".DS_Store", "._*")

logger = logging.getLogger("zzz_mac.upstream")
_SSL_CONFIGURED = False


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


def configure_pygit2_ssl() -> None:
    """为内置 pygit2/libgit2 显式配置 certifi CA 证书路径（确保独立 .app HTTPS 可用）。"""
    global _SSL_CONFIGURED
    if _SSL_CONFIGURED:
        return
    try:
        import certifi
        import pygit2

        ca_file = certifi.where()
        if ca_file and os.path.isfile(ca_file):
            pygit2.settings.set_ssl_cert_locations(ca_file)
            os.environ.setdefault("SSL_CERT_FILE", ca_file)
            _SSL_CONFIGURED = True
    except Exception as exc:
        logger.debug("配置 pygit2 SSL 证书路径失败: %s", exc)


def find_git_executable() -> str | None:
    """优先寻找可直接执行的非桩 git（在未安装 Xcode CLT 的 Mac 上避免触发系统安装弹窗）。"""
    candidates = (
        "/Applications/Xcode.app/Contents/Developer/usr/bin/git",
        "/Library/Developer/CommandLineTools/usr/bin/git",
        "/opt/homebrew/bin/git",
        "/usr/local/bin/git",
    )
    for path in candidates:
        if Path(path).is_file():
            return path
    which_git = shutil.which("git")
    if which_git and which_git != "/usr/bin/git":
        return which_git
    # /usr/bin/git 在未安装 CLT 时是 xcrun 桩，先检查 xcode-select 路径是否存在
    if Path("/usr/bin/git").is_file():
        res = subprocess.run(
            ["/usr/bin/xcode-select", "-p"],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            return "/usr/bin/git"
    return None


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


def _inspect_upstream_with_pygit2(upstream_dir: Path, src_dir: Path) -> UpstreamStatus | None:
    try:
        import pygit2

        repo = pygit2.Repository(str(upstream_dir))
        head_short = ""
        with contextlib.suppress(Exception):
            head_short = str(repo.head.target)[:7]
        dirty = tuple(
            path
            for path, flag in sorted(repo.status().items())
            if flag != pygit2.GIT_STATUS_IGNORED
            and Path(path).name != ".DS_Store"
            and not Path(path).name.startswith("._")
        )
        return UpstreamStatus(
            exists=True,
            is_git_repo=True,
            is_clean=len(dirty) == 0,
            head_short=head_short,
            dirty_files=dirty,
            src_dir=src_dir,
        )
    except Exception:
        return None


def inspect_upstream(upstream_dir: Path) -> UpstreamStatus:
    """检查 upstream/ 上游仓库是否存在、是否纯净（不依赖系统 git 二进制）。"""
    upstream_dir = Path(upstream_dir).resolve()
    src_dir = upstream_dir / "src"
    if not upstream_dir.is_dir():
        return UpstreamStatus(False, False, False, "", (), src_dir)
    if not (upstream_dir / ".git").exists():
        return UpstreamStatus(True, False, False, "", (), src_dir)

    pygit_status = _inspect_upstream_with_pygit2(upstream_dir, src_dir)
    if pygit_status is not None:
        return pygit_status

    git = find_git_executable()
    if not git:
        return UpstreamStatus(True, False, False, "", (), src_dir)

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


def _clone_with_pygit2(
    url: str,
    target_dir: Path,
    progress_callback: Callable[[float, str], None] | None = None,
) -> None:
    import pygit2

    configure_pygit2_ssl()

    class _Callbacks(pygit2.RemoteCallbacks):
        def transfer_progress(self, stats) -> None:  # type: ignore[no-untyped-def]
            if progress_callback is None:
                return
            total = max(1, int(stats.total_objects))
            received = int(stats.received_objects)
            pct = min(0.95, received / total)
            progress_callback(pct, f"正在下载上游代码对象 ({received}/{total})...")

    if target_dir.exists():
        shutil.rmtree(target_dir, ignore_errors=True)
    pygit2.clone_repository(
        url,
        str(target_dir),
        callbacks=_Callbacks(),
        depth=1,
    )


def ensure_upstream_cloned(
    upstream_dir: Path,
    repo_url: str | None = None,
    progress_callback: Callable[[float, str], None] | None = None,
) -> Path:
    """若 upstream/ 不存在则浅克隆纯净上游仓库（优先内置 pygit2 多源回退，无需安装 git/Xcode）。"""
    upstream_dir = Path(upstream_dir).resolve()
    if (upstream_dir / ".git").exists() and (upstream_dir / "src").is_dir():
        ensure_upstream_git_exclude(upstream_dir)
        return upstream_dir

    upstream_dir.parent.mkdir(parents=True, exist_ok=True)
    candidates = (("指定仓库", repo_url),) if repo_url else UPSTREAM_REPO_CANDIDATES
    errors: list[str] = []

    for name, url in candidates:
        if progress_callback is not None:
            progress_callback(0.05, f"正在从 {name} 拉取上游代码仓库...")
        try:
            _clone_with_pygit2(url, upstream_dir, progress_callback=progress_callback)
            ensure_upstream_git_exclude(upstream_dir)
            if progress_callback is not None:
                progress_callback(1.0, f"从 {name} 拉取上游代码完成")
            return upstream_dir
        except Exception as exc:
            logger.warning("使用 pygit2 从 %s 拉取失败: %s", name, exc)
            errors.append(f"{name}: {exc}")
            if upstream_dir.exists():
                shutil.rmtree(upstream_dir, ignore_errors=True)

    # 兜底尝试系统 git 二进制
    git = find_git_executable()
    if git:
        for name, url in candidates:
            try:
                if progress_callback is not None:
                    progress_callback(0.1, f"正在使用系统 git 从 {name} 拉取...")
                subprocess.run(
                    [git, "clone", "--depth", "1", url, str(upstream_dir)],
                    check=True,
                )
                ensure_upstream_git_exclude(upstream_dir)
                if progress_callback is not None:
                    progress_callback(1.0, f"从 {name} 拉取上游代码完成")
                return upstream_dir
            except Exception as exc:
                errors.append(f"{name}(git): {exc}")
                if upstream_dir.exists():
                    shutil.rmtree(upstream_dir, ignore_errors=True)

    raise RuntimeError("所有代码源拉取失败: " + "；".join(errors))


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
    configure_pygit2_ssl()
    upstream_path = Path(upstream_dir).resolve()
    env_skip = os.environ.pop(ENV_SKIP_AUTO_UPDATE, "").strip().lower()
    if skip or env_skip in ("1", "true", "yes"):
        return StartupSyncResult("skipped", False, "已跳过启动自动更新")

    if not (upstream_path / "src").is_dir():
        if not clone_if_missing:
            return StartupSyncResult("error", False, f"未找到上游源码目录: {upstream_path / 'src'}")
        try:
            logger.info("首次运行，正在拉取上游仓库到 %s ...", upstream_path)
            ensure_upstream_cloned(upstream_path, progress_callback=progress_callback)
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

        from zzz_mac.patches import patch_runtime_compatibility

        patch_runtime_compatibility()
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

        if sync_status is GitSyncStatus.RUNTIME_INCOMPATIBLE:
            warn_msg = "新版本需要更新 macOS 启动器（ZZZOneDragonMac.app）才能使用，继续使用当前版本"
            log.warning("启动自动更新已拦截（运行环境不兼容）: %s", message)
            return StartupSyncResult("warning", False, warn_msg)

        warn_msg = f"{message}，继续使用当前版本"
        log.warning("启动自动更新代码未完成: %s", warn_msg)
        return StartupSyncResult("warning", False, warn_msg)
    except Exception as exc:
        logger.warning("启动自动检查上游代码失败，继续使用当前版本: %s", exc)
        return StartupSyncResult("warning", False, f"启动自动更新异常: {exc}，继续使用当前版本")

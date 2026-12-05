from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

UPSTREAM_REPO_URL = "https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon.git"


@dataclass(frozen=True)
class UpstreamStatus:
    exists: bool
    is_git_repo: bool
    is_clean: bool
    head_short: str
    dirty_files: tuple[str, ...]
    src_dir: Path


def find_git_executable() -> str:
    """优先寻找可直接执行的 git（兼容受限环境变量场景）。"""
    xcode_git = Path("/Applications/Xcode.app/Contents/Developer/usr/bin/git")
    if xcode_git.is_file():
        return str(xcode_git)
    return shutil.which("git") or "/usr/bin/git"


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
        return upstream_dir
    upstream_dir.parent.mkdir(parents=True, exist_ok=True)
    git = find_git_executable()
    subprocess.run(
        [git, "clone", "--depth", "1", repo_url, str(upstream_dir)],
        check=True,
    )
    return upstream_dir

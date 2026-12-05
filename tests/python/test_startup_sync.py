from __future__ import annotations

import sys
import types
from pathlib import Path

import pygit2
import pytest

from zzz_mac import cli, upstream
from zzz_mac.config import get_project_root


def _upstream_dir() -> Path:
    return get_project_root() / "upstream"


def test_ensure_upstream_git_exclude_hides_ds_store_from_pygit2(tmp_path: Path) -> None:
    repo_dir = tmp_path / "repo"
    pygit2.init_repository(str(repo_dir))
    (repo_dir / ".DS_Store").write_bytes(b"finder")
    sub = repo_dir / "assets"
    sub.mkdir()
    (sub / ".DS_Store").write_bytes(b"finder")

    repo = pygit2.Repository(str(repo_dir))
    assert ".DS_Store" in repo.status()

    assert upstream.ensure_upstream_git_exclude(repo_dir) is True
    # 幂等：再次调用不重复写入
    assert upstream.ensure_upstream_git_exclude(repo_dir) is False
    assert repo.status() == {}


def test_sync_upstream_on_startup_skip_and_env_consumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    res = upstream.sync_upstream_on_startup(tmp_path, skip=True)
    assert res.status == "skipped"
    assert res.updated is False

    monkeypatch.setenv(upstream.ENV_SKIP_AUTO_UPDATE, "1")
    res_env = upstream.sync_upstream_on_startup(tmp_path)
    assert res_env.status == "skipped"
    assert upstream.ENV_SKIP_AUTO_UPDATE not in upstream.os.environ


def test_clear_upstream_src_modules_only_removes_newly_loaded_upstream_code(tmp_path: Path) -> None:
    src_dir = tmp_path / "src"
    src_dir.mkdir()
    mod_file = src_dir / "dummy_up_mod.py"
    mod_file.write_text("X = 1\n", encoding="utf-8")

    pre = set(sys.modules)
    mod = types.ModuleType("_zzz_mac_test_dummy_up_mod")
    mod.__file__ = str(mod_file)
    sys.modules[mod.__name__] = mod
    try:
        removed = upstream._clear_upstream_src_modules(src_dir, pre)
        assert removed == 1
        assert mod.__name__ not in sys.modules
    finally:
        sys.modules.pop(mod.__name__, None)


@pytest.mark.skipif(not (_upstream_dir() / "src").is_dir(), reason="upstream/ 尚未拉取")
def test_sync_upstream_on_startup_honors_auto_update_and_nonfatal_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from zzz_mac.patches import attach_upstream_path
    from zzz_mac.win32_shims import install_win32_shims

    install_win32_shims()
    attach_upstream_path(_upstream_dir())

    from one_dragon.envs.env_config import EnvConfig
    from one_dragon.envs.git_service import GitService, GitSyncStatus

    # 1. auto_update_code=False 时直接跳过，不触发网络拉取
    called = False

    def fail_if_called(self, progress_callback=None, initial_tag=None):
        nonlocal called
        called = True
        return GitSyncStatus.UP_TO_DATE, "ok"

    monkeypatch.setattr(EnvConfig, "auto_update_code", property(lambda _self: False))
    monkeypatch.setattr(GitService, "fetch_latest_code", fail_if_called)

    res_disabled = upstream.sync_upstream_on_startup(_upstream_dir())
    assert res_disabled.status == "skipped"
    assert called is False

    # 2. auto_update_code=True 且远端不可达 -> 返回 warning 且不抛异常
    monkeypatch.setattr(EnvConfig, "auto_update_code", property(lambda _self: True))
    monkeypatch.setattr(
        GitService,
        "fetch_latest_code",
        lambda _self, progress_callback=None, initial_tag=None: (
            GitSyncStatus.REMOTE_UNAVAILABLE,
            "暂时无法获取更新",
        ),
    )
    res_offline = upstream.sync_upstream_on_startup(_upstream_dir())
    assert res_offline.status == "warning"
    assert res_offline.updated is False
    assert "继续使用当前版本" in res_offline.message

    # 3. auto_update_code=True 且同步成功 -> 返回 updated
    monkeypatch.setattr(
        GitService,
        "fetch_latest_code",
        lambda _self, progress_callback=None, initial_tag=None: (
            GitSyncStatus.SUCCESS,
            "更新完成",
        ),
    )
    # 避免测试中关闭进程全局 ONE_DRAGON_CONTEXT_EXECUTOR 影响后续用例
    from one_dragon.base.operation.one_dragon_env_context import OneDragonEnvContext

    monkeypatch.setattr(OneDragonEnvContext, "after_app_shutdown", lambda _self: None)
    res_ok = upstream.sync_upstream_on_startup(_upstream_dir())
    assert res_ok.status == "updated"
    assert res_ok.updated is True


def test_cli_accepts_no_auto_update_flag() -> None:
    parser = cli.build_parser()
    a1 = parser.parse_args(["launch", "--no-auto-update"])
    assert a1.command == "launch" and a1.no_auto_update is True
    a2 = parser.parse_args(["run-onedragon", "--no-auto-update", "-c"])
    assert a2.command == "run-onedragon" and a2.no_auto_update is True and a2.close_game is True

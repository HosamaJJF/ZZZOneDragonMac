from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

from zzz_mac import cli, patches, upstream, upstream_compat, win32_shims
from zzz_mac.config import get_project_root
from zzz_mac.paths import APP_NAME


def _resolve_local_upstream() -> Path | None:
    for candidate in (
        get_project_root() / "upstream",
        Path.home() / "Library" / "Application Support" / APP_NAME / "upstream",
    ):
        if (candidate / "pyproject.toml").is_file() and (candidate / "src").is_dir():
            return candidate
    return None


def _write_pyproject(path: Path, deps: list[str], *, requires_python: str = ">=3.11.9,<3.12") -> Path:
    dep_lines = "\n".join(f'    "{d}",' for d in deps)
    path.write_text(
        f'[project]\nname = "demo"\nrequires-python = "{requires_python}"\ndependencies = [\n{dep_lines}\n]\n',
        encoding="utf-8",
    )
    return path


def _onnx_policy(
    *,
    min_version: str = "1.32.0",
    upstream_baseline: str = "1.24.4",
    extra_overrides: dict[str, upstream_compat.DependencyOverride] | None = None,
) -> upstream_compat.UpstreamSyncPolicy:
    overrides = {
        "onnxruntime-directml": upstream_compat.DependencyOverride(
            upstream_package="onnxruntime-directml",
            mac_package="onnxruntime",
            policy="at_least",
            min_version=min_version,
            upstream_baseline=upstream_baseline,
            reason="避开 Apple M4 ARM SME 内存泄漏",
        )
    }
    if extra_overrides:
        overrides.update(extra_overrides)
    return upstream_compat.UpstreamSyncPolicy(
        ignore_packages=frozenset({"pywin32", "vgamepad"}),
        mac_only_packages=frozenset({"pillow"}),
        overrides=overrides,
    )


def test_dependency_at_least_override_covers_all_four_scenarios(tmp_path: Path) -> None:
    policy = _onnx_policy(min_version="1.32.0", upstream_baseline="1.24.4")

    # 场景 A: 上游仍在 1.24.4，macOS 为 1.32.0 -> 静默 OK
    up_a = _write_pyproject(tmp_path / "up_a.toml", ["onnxruntime-directml==1.24.4", "pywin32<312"])
    mac_a = _write_pyproject(tmp_path / "mac_a.toml", ["onnxruntime==1.32.0", "pillow>=10.0.0"])
    res_a = upstream_compat.check_dependencies(up_a, mac_a, policy)
    assert all(f.severity == "ok" for f in res_a)

    # 场景 B: 上游升至 1.26.0（仍低于 macOS 1.32.0）-> info 提示，不报 error
    up_b = _write_pyproject(tmp_path / "up_b.toml", ["onnxruntime-directml==1.26.0"])
    res_b = upstream_compat.check_dependencies(up_b, mac_a, policy)
    ort_b = [f for f in res_b if f.target == "onnxruntime"]
    assert len(ort_b) == 1 and ort_b[0].severity == "info"
    assert not any(f.severity == "error" for f in res_b)

    # 场景 C1: 上游升至 1.35.0（反超 macOS 1.32.0）-> error 触发跟进
    up_c1 = _write_pyproject(tmp_path / "up_c1.toml", ["onnxruntime-directml==1.35.0"])
    res_c1 = upstream_compat.check_dependencies(up_c1, mac_a, policy)
    ort_c1 = [f for f in res_c1 if f.target == "onnxruntime"]
    assert len(ort_c1) == 1 and ort_c1[0].severity == "error"
    assert "反超" in ort_c1[0].message

    # 场景 C2: 上游跨主版本升至 2.0.0 -> error 触发主版本评估
    up_c2 = _write_pyproject(tmp_path / "up_c2.toml", ["onnxruntime-directml==2.0.0"])
    res_c2 = upstream_compat.check_dependencies(up_c2, mac_a, policy)
    ort_c2 = [f for f in res_c2 if f.target == "onnxruntime"]
    assert len(ort_c2) == 1 and ort_c2[0].severity == "error"
    assert "主版本" in ort_c2[0].message

    # 场景 D: 本地误降级到 1.25.0（低于 min_version 1.32.0）-> error 阻断回退
    mac_d = _write_pyproject(tmp_path / "mac_d.toml", ["onnxruntime==1.25.0"])
    res_d = upstream_compat.check_dependencies(up_a, mac_d, policy)
    ort_d = [f for f in res_d if f.target == "onnxruntime"]
    assert len(ort_d) == 1 and ort_d[0].severity == "error"
    assert "min_version" in ort_d[0].message


def test_dependency_pinned_exact_and_missing_policies(tmp_path: Path) -> None:
    policy = _onnx_policy(
        extra_overrides={
            "pyside6": upstream_compat.DependencyOverride(
                upstream_package="pyside6",
                mac_package="pyside6",
                policy="pinned",
                pinned_version="6.11.1",
                upstream_baseline="6.11.1",
                reason="规避 6.12 macOS 已知崩溃",
            )
        }
    )

    up = _write_pyproject(
        tmp_path / "up.toml",
        ["pyside6==6.12.0", "cryptography==50.0.0", "pyyaml==6.0.4"],
        requires_python=">=3.12,<3.13",
    )
    mac = _write_pyproject(
        tmp_path / "mac.toml",
        ["pyside6==6.11.1", "pyyaml==6.0.3"],
        requires_python=">=3.11.9,<3.12",
    )
    findings = {f.target: f for f in upstream_compat.check_dependencies(up, mac, policy)}
    assert findings["requires-python"].severity == "error"
    assert findings["pyside6"].severity == "warn"
    assert findings["cryptography"].severity == "error"
    assert findings["pyyaml"].severity == "error"


def test_mac_manifest_compatibility_filters_windows_and_blocks_missing() -> None:
    local = b"import sys\nif not getattr(sys, 'frozen', False):\n    import json\n"

    # 仅新增 Windows / dev 模块 + 已有标准库 -> 兼容
    target_ok = (
        b"import sys\nif not getattr(sys, 'frozen', False):\n"
        b"    import json\n"
        b"    import secrets\n"
        b"    import win32api\n"
        b"    import vgamepad\n"
        b"    from ctypes import wintypes\n"
        b"    from ctypes.wintypes import DWORD\n"
        b"    from soundcard.mediafoundation import SoundcardRuntimeWarning\n"
    )
    assert upstream_compat.check_mac_manifest_compatible(local, target_ok) is True

    # 新增不存在的非 Windows 第三方库 -> 必须阻断
    target_missing = (
        b"import sys\nif not getattr(sys, 'frozen', False):\n"
        b"    import json\n"
        b"    import _zzz_mac_definitely_missing_pkg_12345\n"
    )
    assert upstream_compat.check_mac_manifest_compatible(local, target_missing) is False

    # 非法通配符导入 -> 阻断
    target_star = b"from os import *\n"
    assert upstream_compat.check_mac_manifest_compatible(local, target_star) is False


def test_is_ignored_import_handles_submodules_without_overmatching() -> None:
    assert upstream_compat.is_ignored_import("win32gui") is True
    assert upstream_compat.is_ignored_import("ctypes", "wintypes") is True
    assert upstream_compat.is_ignored_import("ctypes.wintypes", "DWORD") is True
    assert upstream_compat.is_ignored_import("ctypes") is False
    assert upstream_compat.is_ignored_import("cryptography.hazmat.primitives", "serialization") is False


def test_win32_shims_backfills_pygetwindow_win32window_when_preloaded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_pgw = types.ModuleType("pygetwindow")
    monkeypatch.setitem(sys.modules, "pygetwindow", fake_pgw)
    assert not hasattr(fake_pgw, "Win32Window")

    installed = win32_shims.install_win32_shims()
    assert hasattr(fake_pgw, "Win32Window")
    assert "pygetwindow.Win32Window" in installed


def test_mac_start_one_dragon_sets_pyinstaller_reset_env(monkeypatch: pytest.MonkeyPatch) -> None:
    upstream_dir = _resolve_local_upstream()
    if upstream_dir is None:
        pytest.skip("未找到本地或用户数据目录中的 upstream/")

    win32_shims.install_win32_shims()
    patches.attach_upstream_path(upstream_dir)
    patches._patch_app_utils()

    from one_dragon.utils import app_utils

    captured: dict[str, object] = {}

    def fake_popen(cmd, *, env=None, **_kw):
        captured["cmd"] = cmd
        captured["env"] = dict(env or {})
        return None

    monkeypatch.setattr(patches.subprocess, "Popen", fake_popen)
    app_utils.start_one_dragon(restart=False)
    env = captured["env"]
    assert isinstance(env, dict)
    assert env.get("PYINSTALLER_RESET_ENVIRONMENT") == "1"
    assert env.get(upstream.ENV_SKIP_AUTO_UPDATE) == "1"


def test_patch_runtime_compatibility_and_startup_incompatible_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    upstream_dir = _resolve_local_upstream()
    if upstream_dir is None:
        pytest.skip("未找到本地或用户数据目录中的 upstream/")

    win32_shims.install_win32_shims()
    patches.attach_upstream_path(upstream_dir)
    patches.patch_runtime_compatibility()

    from one_dragon.envs import git_service as od_git_service
    from one_dragon.envs import runtime_compatibility as od_rc
    from one_dragon.envs.env_config import EnvConfig
    from one_dragon.envs.git_service import GitService, GitSyncStatus

    assert od_git_service.check_manifest_compatible is od_rc.check_manifest_compatible
    assert od_git_service.check_manifest_compatible(
        b"import json\n",
        b"import json\nimport win32api\n",
    ) is True
    assert od_git_service.check_manifest_compatible(
        b"import json\n",
        b"import _zzz_mac_nonexistent_pkg_999\n",
    ) is False

    monkeypatch.setattr(EnvConfig, "auto_update_code", property(lambda _self: True))
    monkeypatch.setattr(
        GitService,
        "fetch_latest_code",
        lambda _self, progress_callback=None, initial_tag=None: (
            GitSyncStatus.RUNTIME_INCOMPATIBLE,
            "新版本需要更新启动器才能使用",
        ),
    )
    res = upstream.sync_upstream_on_startup(upstream_dir)
    assert res.status == "warning"
    assert res.updated is False
    assert "ZZZOneDragonMac.app" in res.message


def test_real_upstream_compatibility_check_and_cli_parser() -> None:
    parser = cli.build_parser()
    args = parser.parse_args(["check-upstream", "--json", "--strict"])
    assert args.command == "check-upstream"
    assert args.json is True
    assert args.strict is True

    upstream_dir = _resolve_local_upstream()
    if upstream_dir is None:
        pytest.skip("未找到本地或用户数据目录中的 upstream/")

    report = upstream_compat.run_upstream_compatibility_check(
        upstream_dir,
        repo_root=get_project_root(),
    )
    assert not report.has_errors, report.format_text(verbose=True)
    assert report.exit_code(strict=False) == 0

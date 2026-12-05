from __future__ import annotations

import importlib.util
import os
from pathlib import Path

import pytest

from zzz_mac import plugin_sync
from zzz_mac.config import MacBridgeConfig


def _load_build_app_module():
    spec = importlib.util.spec_from_file_location(
        "build_app_mod",
        Path(__file__).resolve().parents[2] / "packaging" / "build_app.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_plugin_sync_detects_missing_and_up_to_date(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src_bridge.dylib"
    app_dir = tmp_path / "com.miHoYo.Nap.app"
    user_dst = tmp_path / "UserPlugins" / "com.miHoYo.Nap" / "libZZZPlayCoverBridge.dylib"
    app_dst = app_dir / "Frameworks" / "UserPlugins" / "libZZZPlayCoverBridge.dylib"
    src.write_bytes(b"v1-binary")
    app_dir.mkdir(parents=True)

    cfg = MacBridgeConfig(bundle_id="com.miHoYo.Nap", maatools_address="127.0.0.1:1717")
    monkeypatch.setattr(MacBridgeConfig, "dylib_build_path", property(lambda _self: src))
    monkeypatch.setattr(plugin_sync, "playcover_app_path", lambda _bid: app_dir)
    monkeypatch.setattr(plugin_sync, "playcover_user_plugin_path", lambda _bid: user_dst)
    monkeypatch.setattr(plugin_sync, "playcover_app_plugin_path", lambda _bid: app_dst)
    monkeypatch.setattr(plugin_sync, "ensure_maccatalyst_platform", lambda _p: "MACCATALYST")

    signed: list[str] = []

    def fake_run(cmd, **_kw):
        if cmd[0].endswith("codesign"):
            signed.append(cmd[-1])
        return None

    monkeypatch.setattr(plugin_sync.subprocess, "run", fake_run)

    # 首次缺少已安装副本 -> 自动同步到两处
    res1 = plugin_sync.sync_playcover_plugin_if_needed(cfg)
    assert res1.status == "synced"
    assert res1.updated is True
    assert user_dst.read_bytes() == b"v1-binary"
    assert app_dst.read_bytes() == b"v1-binary"
    assert len(signed) == 2

    # 再次检查一致 -> up_to_date 不重复写入
    res2 = plugin_sync.sync_playcover_plugin_if_needed(cfg)
    assert res2.status == "up_to_date"
    assert res2.updated is False

    # 源插件更新后 -> 再次触发同步
    src.write_bytes(b"v2-binary")
    res3 = plugin_sync.sync_playcover_plugin_if_needed(cfg)
    assert res3.status == "synced"
    assert res3.updated is True
    assert user_dst.read_bytes() == b"v2-binary"


def test_unify_openssl_dylibs_picks_highest_version(tmp_path: Path) -> None:
    mod = _load_build_app_module()
    app = tmp_path / "Test.app"
    old_dir = app / "Contents" / "Frameworks" / "pygit2" / "__dot__dylibs"
    new_dir = app / "Contents" / "Frameworks" / "cv2" / "__dot__dylibs"
    old_dir.mkdir(parents=True)
    new_dir.mkdir(parents=True)

    (old_dir / "libcrypto.3.dylib").write_bytes(b"\x00OpenSSL 3.5.4 30 Sep 2025\x00")
    (old_dir / "libssl.3.dylib").write_bytes(b"old-ssl")
    (new_dir / "libcrypto.3.dylib").write_bytes(b"\x00OpenSSL 3.6.0 1 Oct 2025\x00")
    (new_dir / "libssl.3.dylib").write_bytes(b"new-ssl")

    assert mod._parse_openssl_version(old_dir / "libcrypto.3.dylib") == (3, 5, 4)
    assert mod._parse_openssl_version(new_dir / "libcrypto.3.dylib") == (3, 6, 0)

    mod.unify_openssl_dylibs(app)
    assert (old_dir / "libcrypto.3.dylib").read_bytes() == (new_dir / "libcrypto.3.dylib").read_bytes()
    assert (old_dir / "libssl.3.dylib").read_bytes() == b"new-ssl"


def test_gui_bootstrap_skips_dialog_when_upstream_ready_and_skip_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from zzz_mac import bootstrap_ui

    QApplication.instance() or QApplication([])
    up = tmp_path / "upstream"
    (up / "src").mkdir(parents=True)

    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(up),
        config_path=tmp_path / "mac_bridge.yml",
    )
    monkeypatch.setattr(
        bootstrap_ui,
        "sync_playcover_plugin_if_needed",
        lambda _cfg: plugin_sync.PluginSyncResult("up_to_date", False, "ok"),
    )

    outcome = bootstrap_ui.run_gui_startup_bootstrap(cfg, skip_auto_update=True)
    assert outcome.proceed is True
    assert outcome.upstream_ready is True
    assert outcome.sync_result.status == "skipped"

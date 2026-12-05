from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from test_bridge_client import FakeBridgeServer
from test_maatools import FakeMaaToolsServer

from zzz_mac import game_lifecycle
from zzz_mac.bridge_client import BridgeClient
from zzz_mac.config import MacBridgeConfig, get_project_root
from zzz_mac.maatools import MaaToolsClient
from zzz_mac.patches import apply_runtime_patches


def _upstream_dir() -> Path:
    return get_project_root() / "upstream"


def test_launch_playcover_game_skips_when_already_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = MacBridgeConfig(bundle_id="com.miHoYo.Nap", maatools_address="127.0.0.1:1717")
    monkeypatch.setattr(game_lifecycle, "find_game_process_pids", lambda _bids: [4242])
    called: list[list[str]] = []
    monkeypatch.setattr(
        game_lifecycle.subprocess,
        "run",
        lambda cmd, **_kw: called.append(list(cmd)),
    )

    res = game_lifecycle.launch_playcover_game(cfg)
    assert res.ok is True
    assert res.already_running is True
    assert "4242" in res.message
    assert called == []


def test_launch_playcover_game_cleans_stale_endpoint_and_runs_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_dir = tmp_path / "com.miHoYo.Nap.app"
    app_dir.mkdir()
    ep_file = tmp_path / "endpoint.json"
    ep_file.write_text(json.dumps({"pid": 99999999}), encoding="utf-8")

    cfg = MacBridgeConfig(bundle_id="com.miHoYo.Nap", maatools_address="127.0.0.1:1717")
    monkeypatch.setattr(MacBridgeConfig, "endpoint_path", property(lambda _self: ep_file))
    monkeypatch.setattr(game_lifecycle, "find_game_process_pids", lambda _bids: [])
    monkeypatch.setattr(game_lifecycle, "playcover_app_path", lambda _bid: app_dir)

    seen: list[list[str]] = []

    def fake_run(cmd, **_kw):
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(game_lifecycle.subprocess, "run", fake_run)

    res = game_lifecycle.launch_playcover_game(cfg, background=True)
    assert res.ok is True
    assert res.already_running is False
    assert seen == [["open", "-g", "-a", str(app_dir)]]
    assert not ep_file.exists()


def test_close_playcover_game_uses_maatools_and_sigterm_sigkill_escalation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. 无运行中进程且无 MaaTools -> already_closed
    ep_file = tmp_path / "endpoint.json"
    cfg = MacBridgeConfig(bundle_id="com.miHoYo.Nap", maatools_address="127.0.0.1:1")
    monkeypatch.setattr(MacBridgeConfig, "endpoint_path", property(lambda _self: ep_file))
    monkeypatch.setattr(game_lifecycle, "find_game_process_pids", lambda _bids: [])
    already = game_lifecycle.close_playcover_game(cfg)
    assert already.closed is True and already.already_closed is True

    # 2. FakeMaaTools + FakeBridge（无真实游戏进程）-> 发送 bridge.end() 与 MaaTools TERM
    bridge_srv = FakeBridgeServer(ep_file, desktop_ready=True)
    maatools_srv = FakeMaaToolsServer(width=1280, height=720)
    try:
        cfg_live = MacBridgeConfig(
            bundle_id="com.miHoYo.Nap", maatools_address=maatools_srv.address
        )
        mt = MaaToolsClient(maatools_srv.address, allowed_bundle_ids=("com.miHoYo.Nap",))
        br = BridgeClient(ep_file)
        mt.connect()
        br.connect()
        br.pid = 0  # 测试纯 MaaTools 路径，不向测试进程自身发信号
        ep_file.write_text(json.dumps({"pid": 99999999}), encoding="utf-8")

        res = game_lifecycle.close_playcover_game(cfg_live, maatools=mt, bridge=br)
        assert res.closed is True
        assert res.method == "maatools"
        assert maatools_srv.wait_until(lambda: maatools_srv.terminated)
        assert any(c.get("op") == "end" for c in bridge_srv.commands)
        assert br.connected is False
        assert mt.connected is False
    finally:
        bridge_srv.close()
        maatools_srv.close()

    # 3. 真实子进程响应 SIGTERM
    proc_term = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        monkeypatch.setattr(game_lifecycle, "find_game_process_pids", lambda _bids: [proc_term.pid])
        ep_file.write_text(json.dumps({"pid": proc_term.pid}), encoding="utf-8")
        res_term = game_lifecycle.close_playcover_game(
            cfg,
            timeout=5.0,
            term_grace=0.5,
            force_kill_after=3.0,
        )
        proc_term.wait(timeout=3.0)
        assert res_term.closed is True
        assert res_term.method == "sigterm"
        assert not ep_file.exists()
    finally:
        if proc_term.poll() is None:
            proc_term.kill()
            proc_term.wait(timeout=3.0)

    # 4. 忽略 SIGTERM 的子进程应升级为 SIGKILL 强制回收
    proc_stubborn = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)",
        ]
    )
    try:
        # 稍等子进程安装完 SIG_IGN
        import time

        time.sleep(0.25)
        monkeypatch.setattr(
            game_lifecycle, "find_game_process_pids", lambda _bids: [proc_stubborn.pid]
        )
        res_kill = game_lifecycle.close_playcover_game(
            cfg,
            timeout=4.0,
            term_grace=0.3,
            force_kill_after=0.8,
        )
        proc_stubborn.wait(timeout=3.0)
        assert res_kill.closed is True
        assert res_kill.method == "sigkill"
    finally:
        if proc_stubborn.poll() is None:
            proc_stubborn.kill()
            proc_stubborn.wait(timeout=3.0)


@pytest.mark.skipif(not (_upstream_dir() / "src").is_dir(), reason="upstream/ 尚未拉取")
def test_open_game_operation_nodes_and_controller_init_when_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    endpoint = tmp_path / "endpoint.json"
    bridge_srv = FakeBridgeServer(endpoint, desktop_ready=True)
    maatools_srv = FakeMaaToolsServer(width=1280, height=720)

    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address=maatools_srv.address,
        input_mode="pc",
        auto_align_window=True,
        upstream_dir=str(_upstream_dir()),
        config_path=tmp_path / "mac_bridge.yml",
    )
    apply_runtime_patches(cfg, include_gui=False)

    from zzz_od.context.zzz_context import ZContext
    from zzz_od.operation.enter_game.auto_hdr import DisableAutoHDR, EnableAutoHDR
    from zzz_od.operation.enter_game.open_game import OpenGame

    ctx = ZContext()
    ctx.init_controller()
    ctrl = ctx.controller
    assert ctrl is not None

    try:
        # 1. 游戏未启动时 init_before_context_run 也必须返回 True，允许后续进入 OpenAndEnterGame
        ctrl.maatools = MaaToolsClient("127.0.0.1:1", allowed_bundle_ids=("com.miHoYo.Nap",))
        ctrl.game_win.maatools = ctrl.maatools
        assert ctrl.init_before_context_run() is True
        assert ctrl.is_game_window_ready is False

        # B 服切换截图方式不应因 screenshot_controller is None 报错
        ctrl.screenshot_controller.init_screenshot("bitblt")

        # 2. 切回指向 Fake 服务器的 client，并让 launch_playcover_game 模拟已启动
        ctrl.maatools = MaaToolsClient(maatools_srv.address, allowed_bundle_ids=("com.miHoYo.Nap",))
        ctrl.bridge = BridgeClient(endpoint)
        ctrl.game_win.maatools = ctrl.maatools
        ctrl.game_win.bridge = ctrl.bridge

        monkeypatch.setattr(
            "zzz_mac.patches.launch_playcover_game",
            lambda _cfg: game_lifecycle.GameLaunchResult(
                ok=True,
                already_running=True,
                message="模拟启动成功",
            ),
        )

        # 启动 run_context 以便执行 Operation 状态机
        assert ctx.run_context.start_running() is True

        # 验证 DisableAutoHDR / EnableAutoHDR / OpenGame 节点注解完好且全流程执行成功
        assert DisableAutoHDR(ctx).execute().success is True
        assert EnableAutoHDR(ctx).execute().success is True

        op_res = OpenGame(ctx).execute()
        assert op_res.success is True
        assert any(c.get("op") == "window_resize" for c in bridge_srv.commands)
        assert any(c.get("op") == "begin" for c in bridge_srv.commands)
    finally:
        ctx.run_context.stop_running()
        ctx.run_context.after_app_shutdown()
        ctrl.cleanup_after_app_shutdown()
        bridge_srv.close()
        maatools_srv.close()

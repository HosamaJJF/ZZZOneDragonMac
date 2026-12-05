from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import psutil

from zzz_mac.bridge_client import BridgeClient
from zzz_mac.config import (
    SUPPORTED_BUNDLE_IDS,
    MacBridgeConfig,
    playcover_app_path,
    playcover_app_plugin_path,
    playcover_user_plugin_path,
)
from zzz_mac.maatools import MaaToolsClient

logger = logging.getLogger("zzz_mac.lifecycle")


@dataclass(frozen=True)
class GameLaunchResult:
    """启动 PlayCover 绝区零的结果。"""

    ok: bool
    already_running: bool
    message: str
    command: tuple[str, ...] = ()


@dataclass(frozen=True)
class GameCloseResult:
    """关闭 PlayCover 绝区零的结果。"""

    closed: bool
    already_closed: bool
    method: str
    pids: tuple[int, ...]
    message: str


def is_pid_alive(pid: int) -> bool:
    """检查目标 PID 是否仍在运行（排除僵尸进程）。"""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        proc = psutil.Process(pid)
        return proc.is_running() and proc.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False
    except psutil.Error:
        return True


def find_game_process_pids(
    bundle_ids: tuple[str, ...] = SUPPORTED_BUNDLE_IDS,
) -> list[int]:
    """查找全部运行中的 PlayCover 绝区零进程 PID。"""
    markers = tuple(f"{bid}.app" for bid in bundle_ids)
    pids: set[int] = set()
    try:
        for proc in psutil.process_iter(["pid", "name", "exe", "status"]):
            info = proc.info
            if info.get("status") == psutil.STATUS_ZOMBIE:
                continue
            exe = info.get("exe") or ""
            name = info.get("name") or ""
            if any(marker in exe for marker in markers) or name == "ZenlessZoneZero":
                pid = info.get("pid")
                if isinstance(pid, int) and pid > 0:
                    pids.add(pid)
    except Exception:
        pass
    return sorted(pids)


def read_endpoint_pid(endpoint_path: Path) -> int | None:
    """从插件 endpoint.json 中读取 PID，无效时返回 None。"""
    try:
        if not endpoint_path.is_file():
            return None
        data = json.loads(endpoint_path.read_text(encoding="utf-8"))
        pid = data.get("pid") if isinstance(data, dict) else None
        if isinstance(pid, int) and pid > 0:
            return pid
    except Exception:
        pass
    return None


def cleanup_stale_endpoint(endpoint_path: Path) -> bool:
    """清理旧会话遗留的过期 endpoint.json（仅在对应进程已退出时删除）。"""
    pid = read_endpoint_pid(endpoint_path)
    if pid is not None and is_pid_alive(pid):
        return False
    if endpoint_path.is_file():
        with contextlib.suppress(OSError):
            endpoint_path.unlink()
            return True
    return False


def is_bridge_plugin_installed(bundle_id: str) -> bool:
    """判断 PlayCover 目标绝区零是否已安装 libZZZPlayCoverBridge.dylib。"""
    for path in (
        playcover_app_plugin_path(bundle_id),
        playcover_user_plugin_path(bundle_id),
    ):
        try:
            if path.is_file():
                return True
        except OSError:
            continue
    return False


def launch_playcover_game(
    cfg: MacBridgeConfig,
    *,
    background: bool = False,
) -> GameLaunchResult:
    """通过 macOS `open` 启动 PlayCover 封装的绝区零应用（若已在运行则直接复用）。"""
    existing = find_game_process_pids((cfg.bundle_id,))
    if existing:
        return GameLaunchResult(
            ok=True,
            already_running=True,
            message=f"绝区零已在运行 (PID={existing[0]})",
        )

    cleanup_stale_endpoint(cfg.endpoint_path)

    app_path = playcover_app_path(cfg.bundle_id)
    cmd = ["open"]
    if background:
        cmd.append("-g")
    if app_path.is_dir():
        cmd.extend(["-a", str(app_path)])
    else:
        cmd.extend(["-b", cfg.bundle_id])

    logger.info("启动 PlayCover 绝区零: %s", " ".join(cmd))
    try:
        res = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return GameLaunchResult(
            ok=False,
            already_running=False,
            message=f"调用 open 启动游戏失败: {exc}",
            command=tuple(cmd),
        )

    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip() or f"exit={res.returncode}"
        return GameLaunchResult(
            ok=False,
            already_running=False,
            message=f"启动 PlayCover 绝区零失败（请确认已安装 {cfg.bundle_id}）: {detail}",
            command=tuple(cmd),
        )

    return GameLaunchResult(
        ok=True,
        already_running=False,
        message=f"已通过 PlayCover 启动绝区零 ({cfg.bundle_id})",
        command=tuple(cmd),
    )


def wait_game_ready(
    cfg: MacBridgeConfig,
    *,
    maatools: MaaToolsClient | None = None,
    bridge: BridgeClient | None = None,
    timeout: float = 90.0,
    desktop_grace: float = 25.0,
    poll_interval: float = 1.0,
    align_window: bool | None = None,
    begin_session: bool = False,
) -> tuple[bool, str]:
    """等待 PlayCover 绝区零的 MaaTools 与 PC 键鼠插件就绪，并可选自动对齐 1920×1080。"""
    owns_mt = maatools is None
    owns_br = bridge is None
    mt = maatools or MaaToolsClient(cfg.maatools_address, allowed_bundle_ids=(cfg.bundle_id,))
    br = bridge or BridgeClient(cfg.endpoint_path)
    want_align = cfg.auto_align_window if align_window is None else align_window
    expect_plugin = cfg.input_mode != "touch" and is_bridge_plugin_installed(cfg.bundle_id)

    deadline = time.monotonic() + max(1.0, float(timeout))
    window_ready_at: float | None = None
    aligned = False

    try:
        while time.monotonic() < deadline:
            if not mt.connected:
                with contextlib.suppress(Exception):
                    mt.connect()

            if mt.connected:
                if window_ready_at is None:
                    window_ready_at = time.monotonic()

                if cfg.input_mode != "touch":
                    if not br.connected:
                        with contextlib.suppress(Exception):
                            br.connect()
                    if br.connected:
                        if want_align and not aligned:
                            with contextlib.suppress(Exception):
                                br.align_window(
                                    width=cfg.target_width,
                                    height=cfg.target_height,
                                    mode=cfg.resize_mode,
                                    lock_aspect=cfg.lock_aspect,
                                    lock_size=cfg.lock_size,
                                )
                                time.sleep(0.15)
                                mt.refresh_size()
                                aligned = True
                        with contextlib.suppress(Exception):
                            br.status()
                        if br.desktop_ready:
                            if begin_session:
                                with contextlib.suppress(Exception):
                                    br.begin()
                            return True, f"游戏已就绪 (MaaTools={mt.width}x{mt.height}, desktop_ready=True)"

                    if not expect_plugin or (time.monotonic() - window_ready_at) >= desktop_grace:
                        return True, f"游戏窗口已就绪 (MaaTools={mt.width}x{mt.height}, desktop_ready={br.desktop_ready})"
                else:
                    return True, f"游戏窗口已就绪 (MaaTools={mt.width}x{mt.height})"

            time.sleep(max(0.1, float(poll_interval)))

        return False, f"等待绝区零窗口就绪超时（{timeout:.0f}s）"
    finally:
        if owns_br:
            br.close()
        if owns_mt:
            mt.close()


def _wait_pids_exit(pids: list[int], deadline: float, poll_interval: float = 0.25) -> list[int]:
    """轮询等待指定 PID 列表全部退出，返回到 deadline 时仍存活的 PID。"""
    alive = [pid for pid in pids if is_pid_alive(pid)]
    while alive and time.monotonic() < deadline:
        time.sleep(min(poll_interval, max(0.05, deadline - time.monotonic())))
        alive = [pid for pid in alive if is_pid_alive(pid)]
    return alive


def _signal_pids(pids: list[int], sig: signal.Signals) -> None:
    for pid in pids:
        with contextlib.suppress(ProcessLookupError, PermissionError, OSError):
            os.kill(pid, sig)


def close_playcover_game(
    cfg: MacBridgeConfig,
    *,
    maatools: MaaToolsClient | None = None,
    bridge: BridgeClient | None = None,
    timeout: float = 15.0,
    term_grace: float = 4.0,
    force_kill_after: float = 10.0,
) -> GameCloseResult:
    """优雅关闭 PlayCover 绝区零（MaaTools TERM -> SIGTERM -> 超时兜底 SIGKILL）。"""
    candidate_pids: set[int] = set()
    if bridge is not None and bridge.pid > 0:
        candidate_pids.add(bridge.pid)
    ep_pid = read_endpoint_pid(cfg.endpoint_path)
    if ep_pid is not None:
        candidate_pids.add(ep_pid)
    candidate_pids.update(find_game_process_pids((cfg.bundle_id,)))
    alive_pids = sorted(pid for pid in candidate_pids if is_pid_alive(pid))

    if bridge is not None:
        with contextlib.suppress(Exception):
            if bridge.connected:
                bridge.end()
        bridge.close()
        bridge.pid = 0

    owns_mt = maatools is None
    mt = maatools or MaaToolsClient(cfg.maatools_address, allowed_bundle_ids=(cfg.bundle_id,))
    mt_was_connected = mt.connected

    if not alive_pids and not mt_was_connected:
        # 再探测一次 MaaTools 端口，兼容仅通过端口暴露的测试或特殊实例
        try:
            mt.connect()
            mt_was_connected = mt.connected
        except Exception:
            cleanup_stale_endpoint(cfg.endpoint_path)
            return GameCloseResult(
                closed=True,
                already_closed=True,
                method="none",
                pids=(),
                message="绝区零未在运行，无需关闭",
            )

    start = time.monotonic()
    total_deadline = start + max(1.0, float(timeout))
    method = "none"

    try:
        sent_maatools_term = False
        try:
            mt.terminate()
            sent_maatools_term = True
            method = "maatools"
            logger.info("已向 MaaTools(%s) 发送 TERM 退出游戏", mt.address)
        except Exception as exc:
            logger.warning("MaaTools TERM 发送失败，将使用进程信号退出: %s", exc)
        finally:
            mt.close()

        if not alive_pids:
            # 无本机 OS PID 可跟踪（例如模拟 MaaTools 服务端）
            cleanup_stale_endpoint(cfg.endpoint_path)
            if sent_maatools_term:
                return GameCloseResult(
                    closed=True,
                    already_closed=False,
                    method="maatools",
                    pids=(),
                    message="已通过 MaaTools TERM 关闭绝区零",
                )
            return GameCloseResult(
                closed=False,
                already_closed=False,
                method="none",
                pids=(),
                message="未能定位绝区零进程且 MaaTools TERM 失败",
            )

        remaining = alive_pids
        if sent_maatools_term:
            grace_deadline = min(total_deadline, time.monotonic() + max(0.5, float(term_grace)))
            remaining = _wait_pids_exit(remaining, grace_deadline)

        if remaining:
            method = "sigterm"
            logger.info("向绝区零进程 %s 发送 SIGTERM", remaining)
            _signal_pids(remaining, signal.SIGTERM)
            kill_deadline = min(total_deadline, start + max(term_grace + 1.0, float(force_kill_after)))
            remaining = _wait_pids_exit(remaining, kill_deadline)

        if remaining and time.monotonic() < total_deadline:
            method = "sigkill"
            logger.warning("绝区零进程 %s 未响应 SIGTERM，发送 SIGKILL 强制结束", remaining)
            _signal_pids(remaining, signal.SIGKILL)
            remaining = _wait_pids_exit(remaining, total_deadline)

        cleanup_stale_endpoint(cfg.endpoint_path)

        if not remaining:
            return GameCloseResult(
                closed=True,
                already_closed=False,
                method=method,
                pids=tuple(alive_pids),
                message=f"绝区零已关闭 (method={method}, pids={alive_pids})",
            )

        return GameCloseResult(
            closed=False,
            already_closed=False,
            method="timeout",
            pids=tuple(remaining),
            message=f"关闭绝区零超时，仍有进程存活: {remaining}",
        )
    finally:
        if owns_mt:
            mt.close()

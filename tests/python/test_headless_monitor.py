from __future__ import annotations

import fcntl
import logging
import os
import pty
import select
import signal
import subprocess
import sys
import termios
import textwrap
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from zzz_mac import cli
from zzz_mac.headless_monitor import (
    ENV_NO_TERMINAL,
    HeadlessLogMirror,
    HeadlessRuntimeMonitor,
    inspect_active_headless_run,
    launch_terminal_log_viewer,
    stop_active_headless_run,
    write_run_state,
    write_watch_script,
)


def _spawn_in_pty(cmd: list[str]) -> tuple[subprocess.Popen[bytes], int]:
    """在带真实控制终端（TIOCSCTTY）的伪终端中启动进程，完整模拟 iTerm2 / Terminal.app。"""
    master_fd, slave_fd = pty.openpty()

    def _setup_ctty() -> None:
        os.setsid()
        fcntl.ioctl(slave_fd, termios.TIOCSCTTY, 0)

    proc = subprocess.Popen(
        cmd,
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        close_fds=True,
        preexec_fn=_setup_ctty,
    )
    os.close(slave_fd)
    return proc, master_fd


def _read_pty_until_exit(
    proc: subprocess.Popen[bytes],
    master_fd: int,
    *,
    timeout: float = 10.0,
    send_actions: list[tuple[str, bytes]] | None = None,
) -> tuple[int, str]:
    """驱动带伪终端的监控脚本进程，按关键字触发按键输入并收集全部输出。"""
    output = bytearray()
    pending = list(send_actions or [])
    deadline = time.monotonic() + timeout

    try:
        while time.monotonic() < deadline:
            rlist, _, _ = select.select([master_fd], [], [], 0.1)
            if rlist:
                try:
                    chunk = os.read(master_fd, 4096)
                except OSError:
                    chunk = b""
                if chunk:
                    output.extend(chunk)
                    text = output.decode("utf-8", errors="replace")
                    still_pending: list[tuple[str, bytes]] = []
                    for marker, payload in pending:
                        if marker in text:
                            os.write(master_fd, payload)
                        else:
                            still_pending.append((marker, payload))
                    pending = still_pending
            if proc.poll() is not None:
                # 排空残留缓冲
                while True:
                    rlist, _, _ = select.select([master_fd], [], [], 0.05)
                    if not rlist:
                        break
                    try:
                        chunk = os.read(master_fd, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output.extend(chunk)
                return int(proc.returncode), output.decode("utf-8", errors="replace")
    finally:
        with os.fdopen(master_fd, "rb", closefd=True):
            pass

    proc.kill()
    proc.wait(timeout=2)
    raise AssertionError(
        f"监控脚本在 {timeout}s 内未退出，当前输出:\n{output.decode('utf-8', errors='replace')}"
    )


def _spawn_fake_headless_worker(
    tmp_path: Path,
    *,
    mode: str,
) -> tuple[subprocess.Popen[str], Path, Path, Path]:
    """启动真实子进程模拟持锁运行的无头一条龙，便于端到端验证锁探测与信号控制。"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    lock_path = tmp_path / "onedragon.lock"
    state_path = tmp_path / "run_state.json"
    log_path = tmp_path / "onedragon.latest.log"
    signal_log = tmp_path / "signals.txt"

    script = textwrap.dedent(
        """
        import fcntl, json, os, signal, sys, time
        from pathlib import Path

        lock_path, state_path, log_path, signal_log, mode = sys.argv[1:6]
        fp = open(lock_path, "a+", encoding="utf-8")
        fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        fp.seek(0); fp.truncate(); fp.write(f"{os.getpid()}\\n"); fp.flush()

        def write_state(status, reason="", code=None):
            Path(state_path).write_text(
                json.dumps(
                    {
                        "pid": os.getpid(),
                        "status": status,
                        "finish_reason": reason,
                        "exit_code": code,
                        "started_at": "2026-12-21T18:00:00",
                        "updated_at": "2026-12-21T18:00:00",
                        "log_path": log_path,
                    },
                    indent=2,
                ) + "\\n",
                encoding="utf-8",
            )

        def append_log(msg):
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(msg + "\\n")
                lf.flush()

        stop_flag = False
        def on_term(_s, _f):
            global stop_flag
            stop_flag = True
            with open(signal_log, "a", encoding="utf-8") as sf:
                sf.write("SIGTERM\\n"); sf.flush()

        def on_usr1(_s, _f):
            with open(signal_log, "a", encoding="utf-8") as sf:
                sf.write("SIGUSR1\\n"); sf.flush()
            append_log("一条龙已暂停（测试确认）")

        signal.signal(signal.SIGTERM, on_term)
        signal.signal(signal.SIGUSR1, on_usr1)

        write_state("running")
        append_log("WORKER_READY")

        if mode == "complete":
            time.sleep(1.2)
            append_log("ALL_DONE_LINE")
            write_state("completed", "COMPLETED", 0)
            sys.exit(0)
        elif mode == "fail":
            time.sleep(1.2)
            append_log("FATAL_ERROR_LINE")
            write_state("failed", "FAILED", 1)
            sys.exit(1)
        else:
            deadline = time.monotonic() + 20.0
            while not stop_flag and time.monotonic() < deadline:
                time.sleep(0.05)
            if stop_flag:
                append_log("GRACEFUL_SHUTDOWN_DONE")
                write_state("stopped", "STOPPED", 130)
                sys.exit(130)
            write_state("completed", "COMPLETED", 0)
            sys.exit(0)
        """
    )

    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            script,
            str(lock_path),
            str(state_path),
            str(log_path),
            str(signal_log),
            mode,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    # 等待子进程拿到锁并写出 READY 日志
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if log_path.is_file() and "WORKER_READY" in log_path.read_text(encoding="utf-8"):
            break
        time.sleep(0.05)
    else:
        proc.kill()
        raise AssertionError("模拟无头子进程未就绪")
    return proc, lock_path, state_path, log_path


def test_log_mirror_rotates_tees_streams_and_tracks_operation(tmp_path: Path) -> None:
    latest = tmp_path / "onedragon.latest.log"
    prev = tmp_path / "onedragon.prev.log"
    latest.write_text("old-session-log\n", encoding="utf-8")

    preexisting_logger = logging.getLogger("zzz_mac.test_mirror_preexisting")
    preexisting_logger.propagate = False
    preexisting_logger.setLevel(logging.INFO)
    pre_handler = logging.StreamHandler(sys.stderr)
    preexisting_logger.addHandler(pre_handler)

    try:
        orig_stdout = sys.stdout
        orig_stderr = sys.stderr
        with HeadlessLogMirror(latest, prev_log_path=prev) as mirror:
            print("hello stdout")
            sys.stderr.write("hello stderr\n")
            preexisting_logger.info(
                "指令[ 实战模拟室 赏金专项 ] 节点 向前移动准备战斗 -> 开始自动战斗 返回状态 成功"
            )
            assert mirror.last_operation_summary == "实战模拟室 赏金专项 / 开始自动战斗 (成功)"

            # 上游 PR #3255 新版 INFO 节点日志格式（开始等待 / 仍在等待 / 等待结束 / 完成）
            preexisting_logger.info(
                "指令[ 实战模拟室 赏金专项 ] 节点 加载界面 开始等待 原因=等待加载画面 1"
            )
            assert mirror.last_operation_summary == "实战模拟室 赏金专项 / 加载界面 (等待: 等待加载画面 1)"

            preexisting_logger.info(
                "指令[ 实战模拟室 赏金专项 ] 节点 加载界面 仍在等待 原因=等待加载画面 1 已等待 120 轮 耗时=60.1s"
            )
            assert mirror.last_operation_summary == "实战模拟室 赏金专项 / 加载界面 (等待: 等待加载画面 1)"

            preexisting_logger.info(
                "指令[ 实战模拟室 赏金专项 ] 节点 加载界面 等待结束 共 125 轮 耗时=62.3s 最后原因=等待加载画面 1"
            )
            assert mirror.last_operation_summary == "实战模拟室 赏金专项 / 加载界面 (等待加载画面 1)"

            preexisting_logger.info(
                "指令[ 实战模拟室 赏金专项 ] 节点 开始自动战斗 完成 原始结果=SUCCESS 最终结果=SUCCESS 原因=战斗结束 去向=结束 耗时=12.3s"
            )
            assert mirror.last_operation_summary == "实战模拟室 赏金专项 / 开始自动战斗 (战斗结束)"

            preexisting_logger.info(
                "指令[ 实战模拟室 赏金专项 ] 节点 结算 完成 原始结果=RETRY 最终结果=FAIL（重试耗尽） 原因=none 去向=结束 耗时=30.0s"
            )
            assert mirror.last_operation_summary == "实战模拟室 赏金专项 / 结算 (FAIL（重试耗尽）)"

        assert sys.stdout is orig_stdout
        assert sys.stderr is orig_stderr
        assert pre_handler.stream is orig_stderr
    finally:
        preexisting_logger.removeHandler(pre_handler)

    assert prev.read_text(encoding="utf-8") == "old-session-log\n"
    mirrored_text = latest.read_text(encoding="utf-8")
    assert "hello stdout" in mirrored_text
    assert "hello stderr" in mirrored_text
    assert "实战模拟室 赏金专项" in mirrored_text


def test_runtime_monitor_heartbeat_and_signal_dispatch(tmp_path: Path) -> None:
    latest = tmp_path / "onedragon.latest.log"
    state_updates: list[str] = []

    class _FakeRunCtx:
        def __init__(self) -> None:
            self.is_context_stop = False
            self.is_context_pause = False
            self.stop_calls = 0
            self.toggle_calls = 0

        def stop_running(self) -> None:
            self.stop_calls += 1
            self.is_context_stop = True

        def switch_context_pause_and_run(self) -> None:
            self.toggle_calls += 1
            self.is_context_pause = not self.is_context_pause

    class _FakeCtrl:
        def __init__(self) -> None:
            self.screenshots = 10
            self.inputs = 3

        def get_activity_snapshot(self) -> dict[str, int]:
            return {"screenshots": self.screenshots, "inputs": self.inputs}

    fake_run_ctx = _FakeRunCtx()
    fake_ctrl = _FakeCtrl()
    fake_ctx = SimpleNamespace(run_context=fake_run_ctx, controller=fake_ctrl)

    with HeadlessLogMirror(latest) as mirror:
        sys.stderr.write(
            "[17:37:41.083] [operation.py 451] [INFO]: 指令[ 实战模拟室 赏金专项 ] "
            "节点 向前移动准备战斗 -> 开始自动战斗 返回状态 成功\n"
        )
        with HeadlessRuntimeMonitor(
            mirror=mirror,
            state_updater=state_updates.append,
            silence_threshold=1.0,
            poll_interval=0.05,
            install_signals=False,
        ) as monitor:
            monitor.attach_context(fake_ctx)
            # 先同步基准，再模拟静默期间持续截屏但不按键的场景
            time.sleep(0.15)
            fake_ctrl.screenshots += 25
            fake_ctrl.inputs += 2
            time.sleep(1.15)

            # 切换暂停 -> 再切换恢复 -> 优雅停止
            monitor.request_pause_toggle()
            time.sleep(0.15)
            assert fake_run_ctx.is_context_pause is True
            assert "paused" in state_updates

            monitor.request_pause_toggle()
            time.sleep(0.15)
            assert fake_run_ctx.is_context_pause is False
            assert "running" in state_updates

            monitor.request_stop()
            time.sleep(0.15)
            assert fake_run_ctx.stop_calls == 1
            assert "stopping" in state_updates

    text = latest.read_text(encoding="utf-8")
    assert "[心跳] 一条龙仍在运行" in text
    assert "最近节点=实战模拟室 赏金专项 / 开始自动战斗 (成功)" in text
    assert "截屏 25 次 / 输入 2 次" in text
    assert "收到停止信号，正在优雅停止一条龙" in text


def test_runtime_monitor_passes_by_user_when_supported(tmp_path: Path) -> None:
    latest = tmp_path / "onedragon.latest.log"

    class _ModernRunCtx:
        def __init__(self) -> None:
            self.by_user_values: list[bool] = []

        def stop_running(self, *, by_user: bool = False) -> None:
            self.by_user_values.append(by_user)

    modern_run_ctx = _ModernRunCtx()
    fake_ctx = SimpleNamespace(run_context=modern_run_ctx, controller=None)

    with (
        HeadlessLogMirror(latest) as mirror,
        HeadlessRuntimeMonitor(
            mirror=mirror,
            silence_threshold=10.0,
            poll_interval=0.05,
            install_signals=False,
        ) as monitor,
    ):
        monitor.attach_context(fake_ctx)
        monitor.request_stop()
        time.sleep(0.15)

    assert modern_run_ctx.by_user_values == [True]


def test_inspect_and_stop_active_headless_run(tmp_path: Path) -> None:
    # 无锁文件 -> 空闲
    idle = inspect_active_headless_run(locks_dir=tmp_path, logs_dir=tmp_path)
    assert idle.running is False

    # 模拟真实持锁运行的子进程
    proc, lock_path, _state_path, _log_path = _spawn_fake_headless_worker(tmp_path, mode="wait")
    try:
        active = inspect_active_headless_run(locks_dir=tmp_path, logs_dir=tmp_path)
        assert active.running is True
        assert active.pid == proc.pid
        assert active.status == "running"

        res = stop_active_headless_run(
            force=False,
            timeout=5.0,
            locks_dir=tmp_path,
            logs_dir=tmp_path,
        )
        assert res.was_running is True
        assert res.stopped is True
        assert res.signal_sent == "SIGTERM"
        assert proc.wait(timeout=3) == 130
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)

    after = inspect_active_headless_run(locks_dir=tmp_path, logs_dir=tmp_path)
    assert after.running is False
    assert after.status == "stopped"


def test_launch_terminal_log_viewer_uses_system_default_open_background(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(ENV_NO_TERMINAL, raising=False)
    monkeypatch.setattr("zzz_mac.headless_monitor.platform.system", lambda: "Darwin")

    captured: list[list[str]] = []

    def _fake_popen(cmd, **_kwargs):
        captured.append(list(cmd))
        return SimpleNamespace(pid=99999)

    monkeypatch.setattr("zzz_mac.headless_monitor.subprocess.Popen", _fake_popen)

    script = launch_terminal_log_viewer(
        target_pid=12345,
        background=True,
        logs_dir=tmp_path / "logs",
        locks_dir=tmp_path / "locks",
    )
    assert script is not None and script.is_file()
    assert os.access(script, os.X_OK)
    assert len(captured) == 1
    # 必须使用 /usr/bin/open -g 且不硬编码 -a Terminal，以尊重用户设置的默认终端（如 iTerm2）
    assert captured[0] == ["/usr/bin/open", "-g", str(script)]

    # 前台打开模式（用于手动点击“打开实时日志”）
    launch_terminal_log_viewer(
        target_pid=None,
        background=False,
        logs_dir=tmp_path / "logs",
        locks_dir=tmp_path / "locks",
    )
    assert captured[1] == ["/usr/bin/open", str(script)]

    # 环境变量屏蔽时应跳过弹窗
    monkeypatch.setenv(ENV_NO_TERMINAL, "1")
    assert launch_terminal_log_viewer(logs_dir=tmp_path / "logs", locks_dir=tmp_path / "locks") is None
    assert len(captured) == 2


@pytest.mark.skipif(not Path("/bin/zsh").is_file(), reason="需要 macOS /bin/zsh")
def test_watch_script_pty_ctrl_c_graceful_stop_keeps_tail_output(tmp_path: Path) -> None:
    proc, lock_path, state_path, log_path = _spawn_fake_headless_worker(tmp_path, mode="wait")
    try:
        script_path = write_watch_script(
            log_path=log_path,
            state_path=state_path,
            lock_path=lock_path,
            target_pid=proc.pid,
            script_path=tmp_path / "watch_onedragon.command",
        )
        watch_proc, master_fd = _spawn_in_pty([str(script_path)])

        rc, out = _read_pty_until_exit(
            watch_proc,
            master_fd,
            timeout=10.0,
            send_actions=[
                ("WORKER_READY", b"\x03"),  # 按 Ctrl+C 发送优雅停止
                ("3 秒后自动退出", b" "),  # 收到结束提示后按任意键立即关闭
            ],
        )
        assert rc == 0
        assert proc.wait(timeout=3) == 130
        assert "已发送优雅停止信号 SIGTERM" in out
        # 确认按下 Ctrl+C 后 tail 未被误杀，完整显示了主进程的收尾日志
        assert "GRACEFUL_SHUTDOWN_DONE" in out
        assert "一条龙已手动停止" in out
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)


@pytest.mark.skipif(not Path("/bin/zsh").is_file(), reason="需要 macOS /bin/zsh")
def test_watch_script_pty_pause_and_detach_keeps_worker_alive(tmp_path: Path) -> None:
    proc, lock_path, state_path, log_path = _spawn_fake_headless_worker(tmp_path, mode="wait")
    try:
        script_path = write_watch_script(
            log_path=log_path,
            state_path=state_path,
            lock_path=lock_path,
            target_pid=proc.pid,
            script_path=tmp_path / "watch_onedragon.command",
        )
        watch_proc, master_fd = _spawn_in_pty([str(script_path)])

        rc, out = _read_pty_until_exit(
            watch_proc,
            master_fd,
            timeout=10.0,
            send_actions=[
                ("WORKER_READY", b"p"),  # 按 p 切换暂停
                ("一条龙已暂停（测试确认）", b"q"),  # 按 q 仅退出日志窗口
            ],
        )
        assert rc == 0
        assert "已发送暂停/继续切换信号 SIGUSR1" in out
        assert "后台一条龙" in out
        # 退出查看后后台主进程必须仍然存活
        assert proc.poll() is None
        assert "SIGUSR1" in (tmp_path / "signals.txt").read_text(encoding="utf-8")
    finally:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            proc.wait(timeout=3)


@pytest.mark.skipif(not Path("/bin/zsh").is_file(), reason="需要 macOS /bin/zsh")
def test_watch_script_pty_completed_and_failed_exit_behaviors(tmp_path: Path) -> None:
    # 1. 正常完成：提示完成并可自动/按键退出 0
    proc_ok, lock_ok, state_ok, log_ok = _spawn_fake_headless_worker(tmp_path / "ok", mode="complete")
    try:
        script_ok = write_watch_script(
            log_path=log_ok,
            state_path=state_ok,
            lock_path=lock_ok,
            target_pid=proc_ok.pid,
            script_path=tmp_path / "ok" / "watch.command",
        )
        watch_ok, master_fd = _spawn_in_pty([str(script_ok)])
        rc_ok, out_ok = _read_pty_until_exit(
            watch_ok,
            master_fd,
            timeout=10.0,
            send_actions=[("3 秒后自动退出", b" ")],
        )
        assert rc_ok == 0
        assert "ALL_DONE_LINE" in out_ok
        assert "一条龙已运行完成" in out_ok
    finally:
        proc_ok.wait(timeout=3)

    # 2. 异常失败：保留窗口等待回车，退出码 1
    proc_err, lock_err, state_err, log_err = _spawn_fake_headless_worker(tmp_path / "err", mode="fail")
    try:
        script_err = write_watch_script(
            log_path=log_err,
            state_path=state_err,
            lock_path=lock_err,
            target_pid=proc_err.pid,
            script_path=tmp_path / "err" / "watch.command",
        )
        watch_err, master_fd = _spawn_in_pty([str(script_err)])
        rc_err, out_err = _read_pty_until_exit(
            watch_err,
            master_fd,
            timeout=10.0,
            send_actions=[("按回车键关闭", b"\n")],
        )
        assert rc_err == 1
        assert "FATAL_ERROR_LINE" in out_err
        assert "一条龙异常结束" in out_err
    finally:
        proc_err.wait(timeout=3)


def test_cli_logs_and_stop_commands(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("ZZZ_MAC_DATA_DIR", str(tmp_path))
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    latest = logs_dir / "onedragon.latest.log"
    latest.write_text("line-1\nline-2\nline-3\n", encoding="utf-8")
    write_run_state(
        pid=999999,
        status="completed",
        log_path=latest,
        started_at="2026-12-21T17:30:00",
        finish_reason="COMPLETED",
        exit_code=0,
        state_path=tmp_path / "locks" / "run_state.json",
    )

    assert cli.main(["logs", "-n", "2"]) == 0
    out = capsys.readouterr().out
    assert "line-1" not in out
    assert "line-2" in out and "line-3" in out

    # 当前无活跃进程时 stop 应返回 0 并给出中文提示
    assert cli.main(["stop"]) == 0
    assert "没有正在运行" in capsys.readouterr().out


def test_run_onedragon_headless_launches_background_terminal_and_handles_sigterm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import enum
    import threading
    import types

    from zzz_mac import headless
    from zzz_mac.config import MacBridgeConfig
    from zzz_mac.headless import HeadlessRunOptions, run_onedragon_headless
    from zzz_mac.headless_monitor import get_latest_log_path, read_run_state

    monkeypatch.setenv("ZZZ_MAC_DATA_DIR", str(tmp_path))

    viewer_calls: list[dict[str, object]] = []
    after_done_calls: list[tuple[object, object]] = []

    monkeypatch.setattr(
        headless,
        "sync_playcover_plugin_if_needed",
        lambda _cfg: SimpleNamespace(updated=False, message="ok"),
    )
    monkeypatch.setattr(
        headless,
        "sync_upstream_on_startup",
        lambda _path, skip=False: SimpleNamespace(status="skipped", message="skip"),
    )
    monkeypatch.setattr(headless, "apply_runtime_patches", lambda _cfg, include_gui=False: None)
    monkeypatch.setattr(
        headless,
        "launch_terminal_log_viewer",
        lambda **kwargs: viewer_calls.append(dict(kwargs)) or (tmp_path / "logs" / "watch.command"),
    )

    class _RunFinishReason(enum.Enum):
        COMPLETED = "COMPLETED"
        STOPPED = "STOPPED"
        FAILED = "FAILED"

    class _FakeRunCtx:
        def __init__(self) -> None:
            self.is_context_stop = False
            self.is_context_pause = False

        def stop_running(self) -> None:
            self.is_context_stop = True

        def switch_context_pause_and_run(self) -> None:
            self.is_context_pause = not self.is_context_pause

        def run_application(self, **_kwargs):
            # 在另一个线程向当前进程发送真实 SIGTERM，验证信号安全优雅停机
            def _send_term() -> None:
                time.sleep(0.15)
                os.kill(os.getpid(), signal.SIGTERM)

            threading.Thread(target=_send_term, daemon=True).start()
            deadline = time.monotonic() + 5.0
            while not self.is_context_stop and time.monotonic() < deadline:
                time.sleep(0.02)
            reason = (
                _RunFinishReason.STOPPED
                if self.is_context_stop
                else _RunFinishReason.COMPLETED
            )
            return SimpleNamespace(finish_reason=reason)

    class _FakeZContext:
        def __init__(self) -> None:
            self.custom_config = SimpleNamespace(ui_language="zh")
            self.current_instance_idx = 1
            self.one_dragon_config = SimpleNamespace(instance_list=[])
            self.run_context = _FakeRunCtx()
            self.controller = SimpleNamespace(
                get_activity_snapshot=lambda: {"screenshots": 5, "inputs": 1}
            )
            self.shutdown_called = False

        def init_async(self) -> None:
            return None

        def after_app_shutdown(self) -> None:
            self.shutdown_called = True

    # 注入最小上游模块桩，不依赖外部 upstream 目录即可完整测试无头生命周期
    mod_custom = types.ModuleType("one_dragon.base.config.custom_config")
    mod_custom.UILanguageEnum = SimpleNamespace(AUTO=SimpleNamespace(value=SimpleNamespace(value="auto")))  # type: ignore[attr-defined]
    mod_app_const = types.ModuleType("one_dragon.base.operation.application.application_const")
    mod_app_const.ONE_DRAGON_APP_ID = "one_dragon"  # type: ignore[attr-defined]
    mod_app_const.DEFAULT_GROUP_ID = "one_dragon"  # type: ignore[attr-defined]
    mod_app_pkg = types.ModuleType("one_dragon.base.operation.application")
    mod_app_pkg.application_const = mod_app_const  # type: ignore[attr-defined]
    mod_run_ctx = types.ModuleType("one_dragon.base.operation.application.application_run_context")
    mod_run_ctx.RunFinishReason = _RunFinishReason  # type: ignore[attr-defined]
    mod_finalizer = types.ModuleType("one_dragon.base.operation.one_dragon_finalizer")
    mod_finalizer.AfterDoneRequest = lambda **kw: SimpleNamespace(**kw)  # type: ignore[attr-defined]
    mod_finalizer.execute_after_done = lambda _ctx, res, req: after_done_calls.append((res, req))  # type: ignore[attr-defined]
    mod_i18 = types.ModuleType("one_dragon.utils.i18_utils")
    mod_i18.detect_and_set_default_language = lambda: None  # type: ignore[attr-defined]
    mod_i18.update_default_lang = lambda _lang: None  # type: ignore[attr-defined]
    mod_log = types.ModuleType("one_dragon.utils.log_utils")
    mod_log.log = logging.getLogger("zzz_mac.test_fake_od")  # type: ignore[attr-defined]
    mod_utils = types.ModuleType("one_dragon.utils")
    mod_utils.i18_utils = mod_i18  # type: ignore[attr-defined]
    mod_zctx = types.ModuleType("zzz_od.context.zzz_context")
    mod_zctx.ZContext = _FakeZContext  # type: ignore[attr-defined]

    for mod_name, mod_obj in (
        ("one_dragon", types.ModuleType("one_dragon")),
        ("one_dragon.base", types.ModuleType("one_dragon.base")),
        ("one_dragon.base.config", types.ModuleType("one_dragon.base.config")),
        ("one_dragon.base.config.custom_config", mod_custom),
        ("one_dragon.base.operation", types.ModuleType("one_dragon.base.operation")),
        ("one_dragon.base.operation.application", mod_app_pkg),
        ("one_dragon.base.operation.application.application_const", mod_app_const),
        ("one_dragon.base.operation.application.application_run_context", mod_run_ctx),
        ("one_dragon.base.operation.one_dragon_finalizer", mod_finalizer),
        ("one_dragon.utils", mod_utils),
        ("one_dragon.utils.i18_utils", mod_i18),
        ("one_dragon.utils.log_utils", mod_log),
        ("zzz_od", types.ModuleType("zzz_od")),
        ("zzz_od.context", types.ModuleType("zzz_od.context")),
        ("zzz_od.context.zzz_context", mod_zctx),
    ):
        monkeypatch.setitem(sys.modules, mod_name, mod_obj)

    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(tmp_path / "upstream"),
        config_path=tmp_path / "mac_bridge.yml",
    )
    rc = run_onedragon_headless(
        HeadlessRunOptions(
            close_game=True,
            sleep=True,
            use_lock=True,
            keep_awake=False,
            auto_update=False,
            show_terminal=True,
            terminal_background=True,
            heartbeat_seconds=10.0,
        ),
        cfg=cfg,
    )

    assert rc == 130
    assert len(viewer_calls) == 1
    assert viewer_calls[0]["background"] is True
    assert viewer_calls[0]["target_pid"] == os.getpid()
    assert len(after_done_calls) == 1
    assert after_done_calls[0][0].finish_reason == _RunFinishReason.STOPPED

    state = read_run_state(tmp_path / "locks" / "run_state.json")
    assert state["status"] == "stopped"
    assert state["finish_reason"] == "STOPPED"
    assert state["exit_code"] == 130

    latest_text = get_latest_log_path(tmp_path / "logs").read_text(encoding="utf-8")
    assert "[一条龙启动]" in latest_text
    assert "收到停止信号，正在优雅停止一条龙" in latest_text


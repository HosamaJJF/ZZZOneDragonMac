from __future__ import annotations

import contextlib
import fcntl
import logging
import os
import platform
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from zzz_mac.config import MacBridgeConfig
from zzz_mac.headless_monitor import (
    HeadlessLogMirror,
    HeadlessRuntimeMonitor,
    get_latest_log_path,
    launch_terminal_log_viewer,
    write_run_state,
)
from zzz_mac.patches import apply_runtime_patches
from zzz_mac.paths import get_locks_dir
from zzz_mac.plugin_sync import sync_playcover_plugin_if_needed
from zzz_mac.upstream import sync_upstream_on_startup

logger = logging.getLogger("zzz_mac.headless")


class RunAlreadyInProgressError(RuntimeError):
    """已有另一个无头一条龙实例正在运行。"""


@dataclass
class HeadlessRunOptions:
    """无头一条龙运行参数（对齐原版 ZApplicationLauncher / ExeLauncher）。"""

    instance: str = ""
    close_game: bool = False
    shutdown: int | None = None
    hibernate: bool = False
    sleep: bool = False
    address: str = ""
    use_lock: bool = True
    keep_awake: bool = True
    auto_update: bool = True
    init_timeout: int = 60
    show_terminal: bool = False
    terminal_background: bool = True
    heartbeat_seconds: float = 25.0


class SingleInstanceLock:
    """基于 POSIX flock 的单实例非阻塞互斥锁，防止定时任务与手动任务重叠执行。"""

    def __init__(self, lock_path: Path | None = None) -> None:
        self.lock_path = lock_path or (get_locks_dir() / "onedragon.lock")
        self._fp = None

    def __enter__(self) -> SingleInstanceLock:
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fp = self.lock_path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            fp.close()
            raise RunAlreadyInProgressError(
                f"检测到已有另一条龙任务正在运行（锁文件: {self.lock_path}），本次调度已跳过"
            ) from exc
        fp.seek(0)
        fp.truncate()
        fp.write(f"{os.getpid()}\n")
        fp.flush()
        self._fp = fp
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._fp is not None:
            with contextlib.suppress(OSError):
                fcntl.flock(self._fp.fileno(), fcntl.LOCK_UN)
            with contextlib.suppress(OSError):
                self._fp.close()
            self._fp = None


class MacKeepAwake:
    """运行期间通过 macOS `caffeinate -i -u -w <pid>` 防止系统空闲睡眠。

    退出上下文时立即终止 caffeinate，确保后续 `--sleep` / `pmset sleepnow` 不被阻塞。
    """

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled and platform.system() == "Darwin"
        self._proc: subprocess.Popen[bytes] | None = None

    def __enter__(self) -> MacKeepAwake:
        if not self.enabled:
            return self
        caffeinate = "/usr/bin/caffeinate"
        if not os.path.isfile(caffeinate):
            return self
        try:
            self._proc = subprocess.Popen(
                [caffeinate, "-i", "-u", "-w", str(os.getpid())],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            logger.info("已启用防睡眠保持 (caffeinate pid=%d)", self._proc.pid)
        except OSError as exc:
            logger.warning("启动 caffeinate 失败（不影响任务运行）: %s", exc)
            self._proc = None
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if self._proc is None:
            return
        with contextlib.suppress(OSError):
            self._proc.terminate()
        with contextlib.suppress(Exception):
            self._proc.wait(timeout=2.0)
        self._proc = None


def parse_instance_indices(raw: str) -> list[int]:
    """解析逗号分隔的账号实例序号列表（如 '1,2'）。"""
    if not raw or not raw.strip():
        return []
    result: list[int] = []
    for part in raw.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        result.append(int(cleaned))
    return result


def run_onedragon_headless(
    options: HeadlessRunOptions,
    cfg: MacBridgeConfig | None = None,
) -> int:
    """无头执行一条龙日常任务（支持定时任务 / 命令行脚本调用）。

    返回值：
    - ``0``: 运行完成
    - ``1``: 参数错误、初始化超时或任务失败
    - ``2``: 已有另一实例运行中（互斥锁跳过）
    - ``130``: 用户通过终端或信号手动停止
    """
    lock_ctx = SingleInstanceLock() if options.use_lock else contextlib.nullcontext()
    try:
        with lock_ctx:
            pid = os.getpid()
            started_at = datetime.now().isoformat(timespec="seconds")
            latest_log = get_latest_log_path()

            final_status = "failed"
            final_reason = ""
            final_exit_code = 1

            def _sync_state(
                status: str,
                *,
                reason: str = "",
                exit_code: int | None = None,
            ) -> None:
                with contextlib.suppress(OSError):
                    write_run_state(
                        pid=pid,
                        status=status,
                        log_path=latest_log,
                        started_at=started_at,
                        finish_reason=reason,
                        exit_code=exit_code,
                        instance=options.instance,
                    )

            with HeadlessLogMirror(latest_log) as log_mirror:
                print(
                    f"[一条龙启动] time={started_at} pid={pid} "
                    f"instance={options.instance or 'default'} close_game={options.close_game} "
                    f"sleep={options.sleep}",
                    flush=True,
                )
                _sync_state("running")

                if options.show_terminal:
                    launch_terminal_log_viewer(
                        target_pid=pid,
                        background=options.terminal_background,
                        log_path=latest_log,
                    )

                with HeadlessRuntimeMonitor(
                    mirror=log_mirror,
                    state_updater=lambda st: _sync_state(st),
                    silence_threshold=options.heartbeat_seconds,
                ) as monitor:
                    try:
                        active_cfg = cfg or MacBridgeConfig.load()
                        if options.address:
                            active_cfg.maatools_address = options.address

                        if monitor.stop_requested:
                            final_status, final_reason, final_exit_code = "stopped", "STOPPED", 130
                            return final_exit_code

                        plugin_res = sync_playcover_plugin_if_needed(active_cfg)
                        if plugin_res.updated:
                            print(f"[桥接插件同步] {plugin_res.message}", flush=True)

                        if monitor.stop_requested:
                            final_status, final_reason, final_exit_code = "stopped", "STOPPED", 130
                            return final_exit_code

                        sync_res = sync_upstream_on_startup(
                            active_cfg.upstream_path,
                            skip=not options.auto_update,
                        )
                        if sync_res.status != "skipped":
                            print(f"[代码自动更新] {sync_res.message}", flush=True)

                        if monitor.stop_requested:
                            final_status, final_reason, final_exit_code = "stopped", "STOPPED", 130
                            return final_exit_code

                        apply_runtime_patches(active_cfg, include_gui=False)

                        from one_dragon.base.config.custom_config import UILanguageEnum
                        from one_dragon.base.operation.application import application_const
                        from one_dragon.base.operation.application.application_run_context import (
                            RunFinishReason,
                        )
                        from one_dragon.base.operation.one_dragon_finalizer import (
                            AfterDoneRequest,
                            execute_after_done,
                        )
                        from one_dragon.utils import i18_utils
                        from one_dragon.utils.log_utils import log
                        from zzz_od.context.zzz_context import ZContext

                        ctx = ZContext()
                        monitor.attach_context(ctx)
                        try:
                            if ctx.custom_config.ui_language == UILanguageEnum.AUTO.value.value:
                                i18_utils.detect_and_set_default_language()
                            else:
                                i18_utils.update_default_lang(ctx.custom_config.ui_language)

                            if monitor.stop_requested:
                                log.info("启动阶段收到停止请求，已取消本次一条龙运行")
                                final_status, final_reason, final_exit_code = (
                                    "stopped",
                                    RunFinishReason.STOPPED.value,
                                    130,
                                )
                                return final_exit_code

                            ctx.init_async()

                            if options.instance:
                                try:
                                    indices = parse_instance_indices(options.instance)
                                except ValueError:
                                    log.error("无效的实例参数: %s", options.instance)
                                    final_status, final_reason, final_exit_code = (
                                        "failed",
                                        "INVALID_INSTANCE",
                                        1,
                                    )
                                    return final_exit_code

                                ctx.one_dragon_config.set_temp_instance_indices(indices)
                                valid = [
                                    idx
                                    for idx in indices
                                    if any(
                                        inst.idx == idx
                                        for inst in ctx.one_dragon_config.instance_list
                                    )
                                ]
                                if not valid:
                                    ctx.one_dragon_config.clear_temp_instance_indices()
                                    log.error("未找到有效的实例: %s", options.instance)
                                    final_status, final_reason, final_exit_code = (
                                        "failed",
                                        "INVALID_INSTANCE",
                                        1,
                                    )
                                    return final_exit_code
                                log.info("无头模式指定运行实例: %s", valid)
                                if ctx.current_instance_idx not in valid:
                                    ctx.switch_instance(valid[0])

                            with MacKeepAwake(enabled=options.keep_awake):
                                run_result = ctx.run_context.run_application(
                                    app_id=application_const.ONE_DRAGON_APP_ID,
                                    instance_idx=ctx.current_instance_idx,
                                    group_id=application_const.DEFAULT_GROUP_ID,
                                    init_timeout=options.init_timeout,
                                )

                            execute_after_done(
                                ctx,
                                run_result,
                                AfterDoneRequest(
                                    close_game=options.close_game,
                                    shutdown_seconds=options.shutdown,
                                    hibernate=options.hibernate,
                                    sleep=options.sleep,
                                ),
                            )

                            reason_val = run_result.finish_reason.value
                            log.info("无头一条龙运行结束: reason=%s", reason_val)
                            if run_result.finish_reason == RunFinishReason.COMPLETED:
                                final_status, final_reason, final_exit_code = (
                                    "completed",
                                    reason_val,
                                    0,
                                )
                            elif (
                                run_result.finish_reason == RunFinishReason.STOPPED
                                or monitor.stop_requested
                            ):
                                final_status, final_reason, final_exit_code = (
                                    "stopped",
                                    RunFinishReason.STOPPED.value,
                                    130,
                                )
                            else:
                                final_status, final_reason, final_exit_code = (
                                    "failed",
                                    reason_val,
                                    1,
                                )
                            return final_exit_code
                        finally:
                            ctx.after_app_shutdown()
                    except Exception:
                        final_status, final_reason, final_exit_code = "failed", "EXCEPTION", 1
                        raise
                    finally:
                        _sync_state(
                            final_status,
                            reason=final_reason,
                            exit_code=final_exit_code,
                        )
    except RunAlreadyInProgressError as exc:
        logger.warning("%s", exc)
        print(str(exc))
        return 2

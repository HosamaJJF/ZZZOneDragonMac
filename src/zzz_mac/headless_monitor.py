from __future__ import annotations

import contextlib
import fcntl
import inspect
import json
import logging
import os
import platform
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from zzz_mac.paths import get_locks_dir, get_logs_dir

logger = logging.getLogger("zzz_mac.headless_monitor")

LATEST_LOG_FILENAME = "onedragon.latest.log"
PREV_LOG_FILENAME = "onedragon.prev.log"
WATCH_SCRIPT_FILENAME = "watch_onedragon.command"
RUN_STATE_FILENAME = "run_state.json"
LOCK_FILENAME = "onedragon.lock"
ENV_NO_TERMINAL = "ZZZ_MAC_NO_TERMINAL"

_OPERATION_NODE_RE = re.compile(
    r"指令\[\s*(?P<op>[^\]]+?)\s*\]\s*节点\s*(?P<node>.+?)\s*返回状态\s*(?P<status>.+?)\s*$"
)
_OPERATION_NODE_DONE_RE = re.compile(
    r"指令\[\s*(?P<op>[^\]]+?)\s*\]\s*节点\s*(?P<node>.+?)\s*完成\s+"
    r"原始结果=\S+\s+最终结果=(?P<result>\S+)\s+原因=(?P<status>.+?)\s+去向="
)
_OPERATION_NODE_WAIT_RE = re.compile(
    r"指令\[\s*(?P<op>[^\]]+?)\s*\]\s*节点\s*(?P<node>.+?)\s*(?:开始等待|仍在等待)\s+"
    r"原因=(?P<status>.+?)(?:\s+已等待\s+\d+\s*轮\s+耗时=\S+)?\s*$"
)
_OPERATION_NODE_WAIT_END_RE = re.compile(
    r"指令\[\s*(?P<op>[^\]]+?)\s*\]\s*节点\s*(?P<node>.+?)\s*等待结束\s+"
    r"共\s*\d+\s*轮\s+耗时=\S+\s+最后原因=(?P<status>.+?)\s*$"
)


def _parse_operation_summary(line: str) -> str | None:
    """从上游 Operation 新/旧版日志行中提取最近执行的指令与节点摘要。"""
    if "指令[" not in line:
        return None

    def _clean_node(raw: str) -> str:
        node = raw.strip()
        if "->" in node:
            node = node.split("->")[-1].strip()
        return node

    if match := _OPERATION_NODE_RE.search(line):
        op_name = match.group("op").strip()
        node_part = _clean_node(match.group("node"))
        status = match.group("status").strip()
        return f"{op_name} / {node_part} ({status})"

    if match := _OPERATION_NODE_DONE_RE.search(line):
        op_name = match.group("op").strip()
        node_part = _clean_node(match.group("node"))
        status = match.group("status").strip()
        result = match.group("result").strip()
        label = status if status and status.lower() != "none" else result
        return f"{op_name} / {node_part} ({label})"

    if match := _OPERATION_NODE_WAIT_RE.search(line):
        op_name = match.group("op").strip()
        node_part = _clean_node(match.group("node"))
        status = match.group("status").strip()
        return f"{op_name} / {node_part} (等待: {status})"

    if match := _OPERATION_NODE_WAIT_END_RE.search(line):
        op_name = match.group("op").strip()
        node_part = _clean_node(match.group("node"))
        status = match.group("status").strip()
        return f"{op_name} / {node_part} ({status})"

    return None


def get_latest_log_path(logs_dir: Path | None = None) -> Path:
    """返回本次/最近一次无头运行的实时合流日志文件路径。"""
    base = Path(logs_dir) if logs_dir is not None else get_logs_dir()
    return base / LATEST_LOG_FILENAME


def get_prev_log_path(logs_dir: Path | None = None) -> Path:
    """返回上一次无头运行的轮转备份日志文件路径。"""
    base = Path(logs_dir) if logs_dir is not None else get_logs_dir()
    return base / PREV_LOG_FILENAME


def get_watch_script_path(logs_dir: Path | None = None) -> Path:
    """返回供默认终端（如 iTerm2 / Terminal.app）打开的实时日志监控脚本路径。"""
    base = Path(logs_dir) if logs_dir is not None else get_logs_dir()
    return base / WATCH_SCRIPT_FILENAME


def get_run_state_path(locks_dir: Path | None = None) -> Path:
    """返回无头运行状态 JSON 路径。"""
    base = Path(locks_dir) if locks_dir is not None else get_locks_dir()
    return base / RUN_STATE_FILENAME


def get_lock_file_path(locks_dir: Path | None = None) -> Path:
    """返回无头单实例互斥锁文件路径。"""
    base = Path(locks_dir) if locks_dir is not None else get_locks_dir()
    return base / LOCK_FILENAME


def is_pid_alive(pid: int) -> bool:
    """检查指定 PID 是否仍存活。"""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _is_lock_held_by_other(lock_path: Path) -> bool:
    """通过非阻塞 flock 检测互斥锁是否正被其他进程持有。"""
    if not lock_path.is_file():
        return False
    try:
        fp = lock_path.open("a+", encoding="utf-8")
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        else:
            with contextlib.suppress(OSError):
                fcntl.flock(fp.fileno(), fcntl.LOCK_UN)
            return False
    finally:
        with contextlib.suppress(OSError):
            fp.close()


def read_lock_pid(lock_path: Path | None = None) -> int | None:
    """读取单实例锁文件中记录的 PID。"""
    target = Path(lock_path) if lock_path is not None else get_lock_file_path()
    if not target.is_file():
        return None
    try:
        raw = target.read_text(encoding="utf-8").strip()
        return int(raw) if raw.isdigit() and int(raw) > 0 else None
    except OSError:
        return None


def write_run_state(
    *,
    pid: int,
    status: str,
    log_path: Path,
    started_at: str,
    finish_reason: str = "",
    exit_code: int | None = None,
    instance: str = "",
    state_path: Path | None = None,
) -> Path:
    """原子写入当前无头任务运行状态 JSON（供监控终端、CLI 与 GUI 读取）。"""
    target = Path(state_path) if state_path is not None else get_run_state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {
        "pid": int(pid),
        "status": str(status),
        "finish_reason": str(finish_reason),
        "exit_code": exit_code,
        "started_at": str(started_at),
        "updated_at": datetime.now().isoformat(timespec="seconds"),
        "log_path": str(log_path),
        "instance": str(instance),
    }
    tmp_path = target.with_suffix(".json.tmp")
    tmp_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(tmp_path, target)
    return target


def read_run_state(state_path: Path | None = None) -> dict[str, Any]:
    """读取最近一次无头运行状态 JSON；缺失或损坏时返回空字典。"""
    target = Path(state_path) if state_path is not None else get_run_state_path()
    if not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


@dataclass(frozen=True)
class ActiveHeadlessRun:
    """当前后台无头一条龙的实时探测结果。"""

    running: bool
    pid: int | None
    status: str
    started_at: str
    updated_at: str
    log_path: Path
    finish_reason: str = ""
    exit_code: int | None = None


def inspect_active_headless_run(
    *,
    locks_dir: Path | None = None,
    logs_dir: Path | None = None,
) -> ActiveHeadlessRun:
    """综合互斥锁与状态文件探测当前是否有活跃的无头一条龙进程。"""
    lock_path = get_lock_file_path(locks_dir)
    state_path = get_run_state_path(locks_dir)
    default_log = get_latest_log_path(logs_dir)

    state = read_run_state(state_path)
    lock_pid = read_lock_pid(lock_path)
    state_pid = state.get("pid") if isinstance(state.get("pid"), int) else None
    raw_log = str(state.get("log_path") or "").strip()
    log_path = Path(raw_log) if raw_log else default_log

    running = False
    active_pid: int | None = None
    if lock_pid is not None and is_pid_alive(lock_pid):
        if lock_pid == os.getpid() or _is_lock_held_by_other(lock_path):
            running = True
            active_pid = lock_pid
    elif (
        state_pid is not None
        and state.get("status") in ("running", "paused", "stopping")
        and is_pid_alive(state_pid)
        and (state_pid == os.getpid() or _is_lock_held_by_other(lock_path))
    ):
        running = True
        active_pid = state_pid

    if running:
        status = str(state.get("status") or "running")
        if status not in ("running", "paused", "stopping"):
            status = "running"
    else:
        status = str(state.get("status") or "idle")
        if status in ("running", "paused", "stopping"):
            status = "exited"

    raw_exit = state.get("exit_code")
    exit_code = int(raw_exit) if isinstance(raw_exit, int) else None
    return ActiveHeadlessRun(
        running=running,
        pid=active_pid if running else state_pid,
        status=status,
        started_at=str(state.get("started_at") or ""),
        updated_at=str(state.get("updated_at") or ""),
        log_path=log_path,
        finish_reason=str(state.get("finish_reason") or ""),
        exit_code=exit_code,
    )


@dataclass(frozen=True)
class StopHeadlessResult:
    """手动停止后台无头一条龙的结果。"""

    was_running: bool
    stopped: bool
    pid: int | None
    signal_sent: str
    message: str


def stop_active_headless_run(
    *,
    force: bool = False,
    timeout: float = 15.0,
    locks_dir: Path | None = None,
    logs_dir: Path | None = None,
) -> StopHeadlessResult:
    """向正在运行的后台无头一条龙发送停止信号并等待其退出。"""
    info = inspect_active_headless_run(locks_dir=locks_dir, logs_dir=logs_dir)
    if not info.running or info.pid is None:
        return StopHeadlessResult(
            was_running=False,
            stopped=False,
            pid=None,
            signal_sent="",
            message="当前没有正在运行的后台一条龙任务。",
        )

    lock_path = get_lock_file_path(locks_dir)
    pid = info.pid
    sig = signal.SIGKILL if force else signal.SIGTERM
    sig_name = "SIGKILL" if force else "SIGTERM"
    try:
        os.kill(pid, sig)
    except ProcessLookupError:
        return StopHeadlessResult(
            was_running=True,
            stopped=True,
            pid=pid,
            signal_sent=sig_name,
            message=f"后台一条龙任务 (PID={pid}) 已结束。",
        )
    except PermissionError as exc:
        return StopHeadlessResult(
            was_running=True,
            stopped=False,
            pid=pid,
            signal_sent=sig_name,
            message=f"向后台一条龙任务 (PID={pid}) 发送 {sig_name} 失败: {exc}",
        )

    def _still_running() -> bool:
        if not is_pid_alive(pid):
            return False
        return not (
            pid != os.getpid()
            and lock_path.is_file()
            and not _is_lock_held_by_other(lock_path)
        )

    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        if not _still_running():
            return StopHeadlessResult(
                was_running=True,
                stopped=True,
                pid=pid,
                signal_sent=sig_name,
                message=f"已停止后台一条龙任务 (PID={pid}, signal={sig_name})。",
            )
        time.sleep(0.2)

    if not _still_running():
        return StopHeadlessResult(
            was_running=True,
            stopped=True,
            pid=pid,
            signal_sent=sig_name,
            message=f"已停止后台一条龙任务 (PID={pid}, signal={sig_name})。",
        )

    return StopHeadlessResult(
        was_running=True,
        stopped=False,
        pid=pid,
        signal_sent=sig_name,
        message=(
            f"已向后台一条龙任务 (PID={pid}) 发送 {sig_name}，但 {timeout:.0f}s 内尚未完全退出；"
            "可稍候观察日志或加 `--force` 强制结束。"
        ),
    )


def toggle_pause_active_headless_run(
    *,
    locks_dir: Path | None = None,
    logs_dir: Path | None = None,
) -> tuple[bool, str]:
    """向活跃后台无头一条龙发送 SIGUSR1 切换暂停/继续。"""
    info = inspect_active_headless_run(locks_dir=locks_dir, logs_dir=logs_dir)
    if not info.running or info.pid is None:
        return False, "当前没有正在运行的后台一条龙任务。"
    try:
        os.kill(info.pid, signal.SIGUSR1)
        return True, f"已向后台一条龙任务 (PID={info.pid}) 发送暂停/继续切换信号。"
    except OSError as exc:
        return False, f"发送暂停/继续信号失败 (PID={info.pid}): {exc}"


class _TeeTextStream:
    """线程安全的文本流分流器：同步写入原流与实时合流日志文件，并追踪最近输出时间。"""

    def __init__(
        self,
        original: TextIO,
        mirror: HeadlessLogMirror,
    ) -> None:
        self._original = original
        self._mirror = mirror

    @property
    def encoding(self) -> str:
        return getattr(self._original, "encoding", "utf-8") or "utf-8"

    @property
    def errors(self) -> str | None:
        return getattr(self._original, "errors", None)

    def write(self, data: str) -> int:
        if not isinstance(data, str):
            data = str(data)
        self._mirror.write_mirrored(data)
        try:
            return self._original.write(data)
        except Exception:
            return len(data)

    def writelines(self, lines: Any) -> None:
        for line in lines:
            self.write(line)

    def flush(self) -> None:
        self._mirror.flush_file()
        with contextlib.suppress(Exception):
            self._original.flush()

    def isatty(self) -> bool:
        try:
            return bool(self._original.isatty())
        except Exception:
            return False

    def fileno(self) -> int:
        return self._original.fileno()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._original, name)


class HeadlessLogMirror:
    """将无头运行的 stdout / stderr 实时合流镜像到单次最新日志文件，并轮转旧日志。"""

    def __init__(
        self,
        log_path: Path | None = None,
        *,
        prev_log_path: Path | None = None,
        rotate_existing: bool = True,
    ) -> None:
        self.log_path = Path(log_path) if log_path is not None else get_latest_log_path()
        self.prev_log_path = (
            Path(prev_log_path)
            if prev_log_path is not None
            else self.log_path.with_name(PREV_LOG_FILENAME)
        )
        self.rotate_existing = rotate_existing
        self._lock = threading.Lock()
        self._fp: TextIO | None = None
        self._orig_stdout: TextIO | None = None
        self._orig_stderr: TextIO | None = None
        self._tee_stdout: _TeeTextStream | None = None
        self._tee_stderr: _TeeTextStream | None = None
        self._rebound_handlers: list[tuple[logging.StreamHandler[Any], Any]] = []
        self._last_output_monotonic: float = time.monotonic()
        self._line_buf: str = ""
        self._last_operation_summary: str = ""

    @property
    def last_output_monotonic(self) -> float:
        with self._lock:
            return self._last_output_monotonic

    @property
    def last_operation_summary(self) -> str:
        with self._lock:
            return self._last_operation_summary

    def write_mirrored(self, data: str) -> None:
        if not data:
            return
        with self._lock:
            fp = self._fp
            if fp is not None:
                with contextlib.suppress(OSError):
                    fp.write(data)
                    fp.flush()
            if data.strip():
                self._last_output_monotonic = time.monotonic()
                self._extract_operation_lines_locked(data)

    def _extract_operation_lines_locked(self, data: str) -> None:
        combined = self._line_buf + data
        parts = combined.splitlines(keepends=True)
        if parts and not parts[-1].endswith(("\n", "\r")):
            self._line_buf = parts.pop()
            if len(self._line_buf) > 4096:
                self._line_buf = self._line_buf[-1024:]
        else:
            self._line_buf = ""

        for raw_line in parts:
            summary = _parse_operation_summary(raw_line.strip())
            if summary:
                self._last_operation_summary = summary

    def flush_file(self) -> None:
        with self._lock:
            if self._fp is not None:
                with contextlib.suppress(OSError):
                    self._fp.flush()

    def _collect_all_loggers(self) -> list[logging.Logger]:
        result: list[logging.Logger] = [logging.getLogger()]
        for obj in list(logging.Logger.manager.loggerDict.values()):
            if isinstance(obj, logging.Logger):
                result.append(obj)
        return result

    def __enter__(self) -> HeadlessLogMirror:
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        if self.rotate_existing and self.log_path.is_file():
            with contextlib.suppress(OSError):
                if self.log_path.stat().st_size > 0:
                    os.replace(self.log_path, self.prev_log_path)

        self._fp = self.log_path.open("w", encoding="utf-8", buffering=1)
        self._last_output_monotonic = time.monotonic()

        self._orig_stdout = sys.stdout
        self._orig_stderr = sys.stderr
        self._tee_stdout = _TeeTextStream(self._orig_stdout, self)
        self._tee_stderr = _TeeTextStream(self._orig_stderr, self)
        sys.stdout = self._tee_stdout  # type: ignore[assignment]
        sys.stderr = self._tee_stderr  # type: ignore[assignment]

        # 同步重绑进入镜像前已经创建的 StreamHandler，避免旧日志句柄绕过分流
        self._rebound_handlers = []
        for lg in self._collect_all_loggers():
            for handler in list(lg.handlers):
                if not isinstance(handler, logging.StreamHandler):
                    continue
                if handler.stream is self._orig_stderr:
                    self._rebound_handlers.append((handler, self._orig_stderr))
                    handler.stream = self._tee_stderr
                elif handler.stream is self._orig_stdout:
                    self._rebound_handlers.append((handler, self._orig_stdout))
                    handler.stream = self._tee_stdout

        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        for handler, orig_stream in self._rebound_handlers:
            with contextlib.suppress(Exception):
                handler.stream = orig_stream
        self._rebound_handlers.clear()

        if self._orig_stdout is not None and sys.stdout is self._tee_stdout:
            sys.stdout = self._orig_stdout
        if self._orig_stderr is not None and sys.stderr is self._tee_stderr:
            sys.stderr = self._orig_stderr

        with self._lock:
            fp = self._fp
            self._fp = None
            if fp is not None:
                with contextlib.suppress(OSError):
                    fp.flush()
                    fp.close()


def render_watch_script(
    *,
    log_path: Path,
    state_path: Path,
    lock_path: Path,
    target_pid: int | None = None,
) -> str:
    """生成由系统默认终端（iTerm2 / Terminal.app）执行的实时日志与按键控制脚本。"""
    q_log = shlex.quote(str(log_path))
    q_state = shlex.quote(str(state_path))
    q_lock = shlex.quote(str(lock_path))
    q_pid = shlex.quote(str(target_pid) if target_pid and target_pid > 0 else "")

    return f"""#!/bin/zsh -f
set +e

LOG_FILE={q_log}
STATE_FILE={q_state}
LOCK_FILE={q_lock}
INITIAL_PID={q_pid}

# 确保系统基础工具可用（不受用户自定义 shell 配置影响）
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:${{PATH:-}}"

C_RESET=$'\\033[0m'
C_BOLD=$'\\033[1m'
C_CYAN=$'\\033[36m'
C_GREEN=$'\\033[32m'
C_YELLOW=$'\\033[33m'
C_RED=$'\\033[31m'
C_DIM=$'\\033[2m'

read_json_field() {{
  local key="$1"
  [ -f "$STATE_FILE" ] || return 0
  /usr/bin/sed -n -E 's/.*"'"$key"'"[[:space:]]*:[[:space:]]*"?([^",}}]*)"?.*/\\1/p' "$STATE_FILE" | /usr/bin/head -n 1
}}

is_pid_running() {{
  local p="$1"
  [ -n "$p" ] && kill -0 "$p" 2>/dev/null || return 1
  local st_pid st_val
  st_pid="$(read_json_field "pid" | /usr/bin/tr -dc '0-9')"
  if [ "$st_pid" = "$p" ]; then
    st_val="$(read_json_field "status")"
    case "$st_val" in
      completed|stopped|failed|not_started) return 1 ;;
    esac
  fi
  return 0
}}

resolve_target_pid() {{
  if is_pid_running "$INITIAL_PID"; then
    echo "$INITIAL_PID"
    return 0
  fi
  if [ -f "$LOCK_FILE" ]; then
    local lock_pid
    lock_pid="$(/bin/cat "$LOCK_FILE" 2>/dev/null | /usr/bin/tr -dc '0-9')"
    if is_pid_running "$lock_pid"; then
      echo "$lock_pid"
      return 0
    fi
  fi
  local state_pid
  state_pid="$(read_json_field "pid" | /usr/bin/tr -dc '0-9')"
  if is_pid_running "$state_pid"; then
    echo "$state_pid"
    return 0
  fi
  return 1
}}

TAIL_PID=""
STOP_REQUESTED=0

cleanup() {{
  if [ -n "${{TAIL_PID:-}}" ]; then
    kill "$TAIL_PID" 2>/dev/null
    wait "$TAIL_PID" 2>/dev/null
    TAIL_PID=""
  fi
}}

trap 'cleanup' EXIT HUP TERM

TARGET_PID="$(resolve_target_pid)"

if [ -z "$TARGET_PID" ]; then
  printf '\\033]0;绝区零 一条龙 - 最近日志\\007'
  echo "${{C_BOLD}}${{C_CYAN}}============================================================${{C_RESET}}"
  echo "${{C_BOLD}}  绝区零 一条龙 · 当前无运行中的后台任务${{C_RESET}}"
  echo "  日志: $LOG_FILE"
  echo "${{C_BOLD}}${{C_CYAN}}============================================================${{C_RESET}}"
  if [ -f "$LOG_FILE" ]; then
    echo "${{C_DIM}}--- 最近运行日志末尾 ---${{C_RESET}}"
    /usr/bin/tail -n 60 "$LOG_FILE"
  else
    echo "暂无运行日志文件。"
  fi
  if [ -t 0 ]; then
    echo ""
    printf '%s' "按回车键关闭窗口..."
    read -r _
  fi
  exit 0
fi

printf '\\033]0;绝区零 一条龙 - 实时日志 (PID %s)\\007' "$TARGET_PID"

echo "${{C_BOLD}}${{C_CYAN}}============================================================${{C_RESET}}"
echo "${{C_BOLD}}  绝区零 一条龙 · 实时运行日志 (PID: $TARGET_PID)${{C_RESET}}"
echo "  日志: $LOG_FILE"
echo "  控制: ${{C_YELLOW}}[s / Ctrl+C]${{C_RESET}} 优雅停止  |  ${{C_CYAN}}[p]${{C_RESET}} 暂停/继续  |  ${{C_RED}}[k]${{C_RESET}} 强制结束  |  ${{C_DIM}}[q]${{C_RESET}} 仅退出查看"
echo "${{C_DIM}}  说明: 直接关闭此窗口不会中断后台一条龙；手动停止不会关闭游戏或触发睡眠${{C_RESET}}"
echo "${{C_BOLD}}${{C_CYAN}}============================================================${{C_RESET}}"

request_force_kill() {{
  if ! kill -0 "$TARGET_PID" 2>/dev/null; then
    return 0
  fi
  STOP_REQUESTED=2
  echo ""
  echo "${{C_RED}}[监控] 正在发送强制结束信号 SIGKILL (PID=$TARGET_PID)...${{C_RESET}}"
  kill -KILL "$TARGET_PID" 2>/dev/null
}}

request_stop() {{
  if ! kill -0 "$TARGET_PID" 2>/dev/null; then
    return 0
  fi
  if [ "$STOP_REQUESTED" -eq 0 ]; then
    STOP_REQUESTED=1
    echo ""
    echo "${{C_YELLOW}}[监控] 已发送优雅停止信号 SIGTERM (PID=$TARGET_PID)，等待安全释放按键并退出...${{C_RESET}}"
    echo "${{C_DIM}}[监控] 若卡死无响应，可再次按 Ctrl+C 或 k 强制结束。${{C_RESET}}"
    kill -TERM "$TARGET_PID" 2>/dev/null
  else
    request_force_kill
  fi
}}

request_pause_toggle() {{
  if ! kill -0 "$TARGET_PID" 2>/dev/null; then
    return 0
  fi
  echo ""
  echo "${{C_CYAN}}[监控] 已发送暂停/继续切换信号 SIGUSR1 (PID=$TARGET_PID)...${{C_RESET}}"
  kill -USR1 "$TARGET_PID" 2>/dev/null
}}

trap 'request_stop' INT

if [ ! -f "$LOG_FILE" ]; then
  /usr/bin/touch "$LOG_FILE" 2>/dev/null
fi

# 在忽略 SIGINT 的子进程中运行 tail，确保按下 Ctrl+C 发送优雅停止后仍能完整看到收尾日志
( trap '' INT; exec /usr/bin/tail -n +1 -f "$LOG_FILE" ) &
TAIL_PID=$!

while is_pid_running "$TARGET_PID"; do
  if [ -t 0 ]; then
    KEY=""
    if read -r -s -k 1 -t 1 KEY 2>/dev/null; then
      case "$KEY" in
        $'\\x03'|s|S) request_stop ;;
        p|P) request_pause_toggle ;;
        k|K) request_force_kill ;;
        q|Q)
          echo ""
          echo "${{C_DIM}}[监控] 已退出日志查看，后台一条龙 (PID=$TARGET_PID) 将继续运行。${{C_RESET}}"
          exit 0
          ;;
      esac
    fi
  else
    /bin/sleep 1
  fi
done

/bin/sleep 0.4
cleanup

FINAL_STATUS="$(read_json_field "status")"
FINAL_CODE="$(read_json_field "exit_code")"
FINAL_REASON="$(read_json_field "finish_reason")"
[ "$FINAL_CODE" = "null" ] && FINAL_CODE=""
[ "$FINAL_REASON" = "null" ] && FINAL_REASON=""

echo ""
echo "${{C_BOLD}}${{C_CYAN}}============================================================${{C_RESET}}"
if [ "$FINAL_STATUS" = "completed" ] || [ "$FINAL_CODE" = "0" ]; then
  echo "${{C_GREEN}}✅ 一条龙已运行完成（退出码: ${{FINAL_CODE:-0}}）${{C_RESET}}"
  if [ -t 0 ]; then
    echo "${{C_DIM}}3 秒后自动退出日志窗口，按任意键立即关闭...${{C_RESET}}"
    read -r -s -k 1 -t 3 _ 2>/dev/null
  fi
  exit 0
elif [ "$FINAL_STATUS" = "stopped" ] || [ "$STOP_REQUESTED" -ge 1 ]; then
  echo "${{C_YELLOW}}⏹ 一条龙已手动停止（退出码: ${{FINAL_CODE:-130}}）${{C_RESET}}"
  if [ -t 0 ]; then
    echo "${{C_DIM}}3 秒后自动退出日志窗口，按任意键立即关闭...${{C_RESET}}"
    read -r -s -k 1 -t 3 _ 2>/dev/null
  fi
  exit 0
else
  echo "${{C_RED}}❌ 一条龙异常结束（状态: ${{FINAL_STATUS:-unknown}}，原因: ${{FINAL_REASON:-unknown}}，退出码: ${{FINAL_CODE:-unknown}}）${{C_RESET}}"
  if [ -t 0 ]; then
    printf '%s' "日志窗口已保留供排查；按回车键关闭..."
    read -r _
  fi
  exit 1
fi
"""


def write_watch_script(
    *,
    logs_dir: Path | None = None,
    locks_dir: Path | None = None,
    log_path: Path | None = None,
    state_path: Path | None = None,
    lock_path: Path | None = None,
    target_pid: int | None = None,
    script_path: Path | None = None,
) -> Path:
    """生成并赋权 `.command` 监控脚本，供系统默认终端打开。"""
    resolved_log = Path(log_path) if log_path is not None else get_latest_log_path(logs_dir)
    resolved_state = Path(state_path) if state_path is not None else get_run_state_path(locks_dir)
    resolved_lock = Path(lock_path) if lock_path is not None else get_lock_file_path(locks_dir)
    target = Path(script_path) if script_path is not None else get_watch_script_path(logs_dir)

    target.parent.mkdir(parents=True, exist_ok=True)
    content = render_watch_script(
        log_path=resolved_log,
        state_path=resolved_state,
        lock_path=resolved_lock,
        target_pid=target_pid,
    )
    tmp_path = target.with_suffix(".command.tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.chmod(tmp_path, 0o755)
    os.replace(tmp_path, target)
    return target


def launch_terminal_log_viewer(
    *,
    target_pid: int | None = None,
    background: bool = True,
    logs_dir: Path | None = None,
    locks_dir: Path | None = None,
    log_path: Path | None = None,
) -> Path | None:
    """通过 macOS `open` 使用系统默认终端（如 iTerm2 / Terminal.app）打开实时日志监控窗口。

    - 不硬编码 `-a Terminal`，严格尊重系统 `.command` 默认处理器；
    - `background=True` 时使用 `open -g` 后台打开，不抢占当前前台焦点；
    - 失败时仅打警告日志，绝不阻塞一条龙主流程。
    """
    if os.environ.get(ENV_NO_TERMINAL, "").strip() in ("1", "true", "TRUE", "yes"):
        return None

    script_path = write_watch_script(
        logs_dir=logs_dir,
        locks_dir=locks_dir,
        log_path=log_path,
        target_pid=target_pid,
    )
    if platform.system() != "Darwin":
        return script_path

    cmd = ["/usr/bin/open"]
    if background:
        cmd.append("-g")
    cmd.append(str(script_path))

    try:
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return script_path
    except OSError as exc:
        logger.warning("打开默认终端日志窗口失败（不影响一条龙运行）: %s", exc)
        return None


def _format_elapsed(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}h{minutes:02d}m{secs:02d}s"
    return f"{minutes:02d}m{secs:02d}s"


class HeadlessRuntimeMonitor:
    """无头运行信号响应（优雅停止 / 暂停继续）+ 静默期活动心跳监控器。

    所有信号处理器仅设置线程安全标志位，实际对上游上下文与日志的调用统一由后台
    监控线程执行，彻底避免 Python logging / RLock 信号重入死锁。
    """

    def __init__(
        self,
        *,
        mirror: HeadlessLogMirror | None = None,
        state_updater: Any = None,
        silence_threshold: float = 25.0,
        poll_interval: float = 0.2,
        install_signals: bool = True,
    ) -> None:
        self._mirror = mirror
        self._state_updater = state_updater
        self._silence_threshold = max(1.0, float(silence_threshold))
        self._poll_interval = max(0.05, float(poll_interval))
        self._install_signals = install_signals

        self._lock = threading.Lock()
        self._ctx: Any = None
        self._stop_thread_event = threading.Event()
        self._wake_event = threading.Event()

        self._stop_signal_count = 0
        self._stop_dispatched = False
        self._stop_announced = False
        self._pause_toggle_pending = 0
        self._started_monotonic = time.monotonic()
        self._last_heartbeat_monotonic = self._started_monotonic
        self._window_base_monotonic = self._started_monotonic
        self._window_base_screens = 0
        self._window_base_inputs = 0

        self._thread: threading.Thread | None = None
        self._prev_handlers: dict[int, Any] = {}

    @property
    def stop_requested(self) -> bool:
        with self._lock:
            return self._stop_signal_count > 0

    def attach_context(self, ctx: Any) -> None:
        activity = self._read_controller_activity(ctx)
        with self._lock:
            self._ctx = ctx
            if activity is not None:
                self._window_base_screens, self._window_base_inputs = activity
        self._wake_event.set()

    def request_stop(self) -> None:
        with self._lock:
            self._stop_signal_count += 1
        self._wake_event.set()

    def request_pause_toggle(self) -> None:
        with self._lock:
            self._pause_toggle_pending += 1
        self._wake_event.set()

    def _on_stop_signal(self, signum: int, _frame: Any) -> None:
        self._stop_signal_count += 1
        self._wake_event.set()
        # 直接在前台 CLI 运行时，第二次 Ctrl+C (SIGINT) 恢复默认中断以允许强制退出
        if signum == signal.SIGINT and self._stop_signal_count >= 2:
            raise KeyboardInterrupt

    def _on_pause_signal(self, _signum: int, _frame: Any) -> None:
        self._pause_toggle_pending += 1
        self._wake_event.set()

    def __enter__(self) -> HeadlessRuntimeMonitor:
        self._started_monotonic = time.monotonic()
        self._last_heartbeat_monotonic = self._started_monotonic
        if self._install_signals and threading.current_thread() is threading.main_thread():
            for sig, handler in (
                (signal.SIGINT, self._on_stop_signal),
                (signal.SIGTERM, self._on_stop_signal),
                (signal.SIGUSR1, self._on_pause_signal),
            ):
                with contextlib.suppress(ValueError, OSError):
                    self._prev_handlers[sig] = signal.getsignal(sig)
                    signal.signal(sig, handler)

        self._stop_thread_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="zzz-mac-headless-monitor",
            daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self._stop_thread_event.set()
        self._wake_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

        if self._prev_handlers and threading.current_thread() is threading.main_thread():
            for sig, prev in self._prev_handlers.items():
                with contextlib.suppress(ValueError, OSError):
                    signal.signal(sig, prev)
            self._prev_handlers.clear()

    def _emit_line(self, message: str) -> None:
        ts = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        line = f"[{ts}] [headless_monitor] [INFO]: {message}\n"
        try:
            sys.stderr.write(line)
            sys.stderr.flush()
        except Exception:
            if self._mirror is not None:
                self._mirror.write_mirrored(line)

    def _update_state(self, status: str) -> None:
        if callable(self._state_updater):
            with contextlib.suppress(Exception):
                self._state_updater(status)

    @staticmethod
    def _call_stop_running(run_ctx: Any) -> None:
        stop_fn = getattr(run_ctx, "stop_running", None)
        if not callable(stop_fn):
            return
        try:
            sig = inspect.signature(stop_fn)
            if "by_user" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            ):
                stop_fn(by_user=True)
                return
        except (TypeError, ValueError):
            pass
        stop_fn()

    def _handle_pending_signals(self) -> None:
        with self._lock:
            ctx = self._ctx
            stop_count = self._stop_signal_count
            need_announce = stop_count > 0 and not self._stop_announced
            need_stop = stop_count > 0 and not self._stop_dispatched
            pause_toggles = self._pause_toggle_pending
            if need_announce:
                self._stop_announced = True
            if need_stop and ctx is not None:
                self._stop_dispatched = True
            if pause_toggles > 0 and ctx is not None:
                self._pause_toggle_pending = 0

        if need_announce:
            self._emit_line(
                "收到停止信号，正在优雅停止一条龙（自动松开按键，不会关闭游戏或触发睡眠）..."
            )
            self._update_state("stopping")

        if need_stop and ctx is not None:
            with contextlib.suppress(Exception):
                run_ctx = getattr(ctx, "run_context", None)
                if run_ctx is not None:
                    self._call_stop_running(run_ctx)
            return

        if pause_toggles > 0 and ctx is not None and stop_count == 0:
            run_ctx = getattr(ctx, "run_context", None)
            if run_ctx is not None and not getattr(run_ctx, "is_context_stop", True):
                # 奇数次切换才实际改变暂停状态
                if pause_toggles % 2 == 1:
                    with contextlib.suppress(Exception):
                        run_ctx.switch_context_pause_and_run()
                is_paused = bool(getattr(run_ctx, "is_context_pause", False))
                self._update_state("paused" if is_paused else "running")
                if is_paused:
                    self._emit_line(
                        "一条龙已暂停（按键已释放，可手动操作游戏；在终端按 p 继续，按 s/Ctrl+C 停止）"
                    )
                else:
                    self._emit_line("一条龙已恢复运行")

    def _read_controller_activity(self, ctx: Any) -> tuple[int, int] | None:
        ctrl = getattr(ctx, "controller", None)
        if ctrl is None:
            return None
        getter = getattr(ctrl, "get_activity_snapshot", None)
        if callable(getter):
            try:
                snap = getter()
                return int(snap.get("screenshots", 0)), int(snap.get("inputs", 0))
            except Exception:
                return None
        return None

    def _maybe_emit_heartbeat(self) -> None:
        now = time.monotonic()
        with self._lock:
            ctx = self._ctx
            stop_requested = self._stop_signal_count > 0

        if stop_requested:
            return

        activity = self._read_controller_activity(ctx) if ctx is not None else None
        last_out = (
            self._mirror.last_output_monotonic
            if self._mirror is not None
            else self._window_base_monotonic
        )

        # 若最近有新的正常日志输出，刷新本轮静默窗口基准，确保统计精确对准静默期
        if last_out > self._window_base_monotonic + 0.01:
            self._window_base_monotonic = last_out
            if activity is not None:
                self._window_base_screens, self._window_base_inputs = activity
            return

        anchor = max(self._window_base_monotonic, self._last_heartbeat_monotonic)
        quiet_for = now - anchor
        if quiet_for < self._silence_threshold:
            return

        elapsed_window = max(1.0, now - anchor)
        self._last_heartbeat_monotonic = now

        run_ctx = getattr(ctx, "run_context", None) if ctx is not None else None
        if run_ctx is not None and getattr(run_ctx, "is_context_pause", False):
            self._emit_line(
                f"[心跳] 一条龙暂停中 | 已启动 {_format_elapsed(now - self._started_monotonic)} "
                "（在终端按 p 继续，按 s/Ctrl+C 停止）"
            )
            return

        parts: list[str] = ["[心跳] 一条龙仍在运行"]
        if self._mirror is not None and self._mirror.last_operation_summary:
            parts.append(f"最近节点={self._mirror.last_operation_summary}")

        if activity is not None:
            cur_screens, cur_inputs = activity
            delta_screens = max(0, cur_screens - self._window_base_screens)
            delta_inputs = max(0, cur_inputs - self._window_base_inputs)
            self._window_base_screens = cur_screens
            self._window_base_inputs = cur_inputs
            parts.append(
                f"近{int(round(elapsed_window))}s 截屏 {delta_screens} 次 / 输入 {delta_inputs} 次"
            )

        parts.append(f"已运行 {_format_elapsed(now - self._started_monotonic)}")
        self._emit_line(" | ".join(parts))
        self._window_base_monotonic = time.monotonic()

    def _loop(self) -> None:
        while not self._stop_thread_event.is_set():
            self._wake_event.wait(timeout=self._poll_interval)
            self._wake_event.clear()
            if self._stop_thread_event.is_set():
                break
            self._handle_pending_signals()
            self._maybe_emit_heartbeat()

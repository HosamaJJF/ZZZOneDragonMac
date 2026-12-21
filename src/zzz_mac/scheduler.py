from __future__ import annotations

import os
import plistlib
import re
import subprocess
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zzz_mac.paths import (
    ENV_DATA_DIR,
    LAUNCH_AGENT_LABEL,
    get_data_dir,
    get_launch_agent_plist_path,
    get_logs_dir,
    get_self_launch_command,
)

DEFAULT_LAUNCHD_PATH = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"

_WEEKDAY_ALIASES: dict[str, int] = {
    "0": 0,
    "7": 0,
    "sun": 0,
    "sunday": 0,
    "日": 0,
    "天": 0,
    "周日": 0,
    "周天": 0,
    "星期日": 0,
    "星期天": 0,
    "1": 1,
    "mon": 1,
    "monday": 1,
    "一": 1,
    "周一": 1,
    "星期一": 1,
    "2": 2,
    "tue": 2,
    "tues": 2,
    "tuesday": 2,
    "二": 2,
    "周二": 2,
    "星期二": 2,
    "3": 3,
    "wed": 3,
    "wednesday": 3,
    "三": 3,
    "周三": 3,
    "星期三": 3,
    "4": 4,
    "thu": 4,
    "thur": 4,
    "thurs": 4,
    "thursday": 4,
    "四": 4,
    "周四": 4,
    "星期四": 4,
    "5": 5,
    "fri": 5,
    "friday": 5,
    "五": 5,
    "周五": 5,
    "星期五": 5,
    "6": 6,
    "sat": 6,
    "saturday": 6,
    "六": 6,
    "周六": 6,
    "星期六": 6,
}

_WEEKDAY_CN: dict[int, str] = {
    0: "日",
    1: "一",
    2: "二",
    3: "三",
    4: "四",
    5: "五",
    6: "六",
}


class SchedulerError(RuntimeError):
    """macOS launchd 定时调度操作失败。"""


@dataclass
class ScheduleSpec:
    """一条龙定时执行配置。"""

    times: list[str] = field(default_factory=lambda: ["05:00"])
    weekdays: list[int] = field(default_factory=list)
    instance: str = ""
    close_game: bool = True
    sleep: bool = False
    hibernate: bool = False
    shutdown: int | None = None
    address: str = ""
    show_terminal: bool = True
    label: str = LAUNCH_AGENT_LABEL

    def normalized(self) -> ScheduleSpec:
        return ScheduleSpec(
            times=parse_times_list(self.times),
            weekdays=parse_weekdays(self.weekdays),
            instance=self.instance.strip(),
            close_game=bool(self.close_game),
            sleep=bool(self.sleep),
            hibernate=bool(self.hibernate),
            shutdown=self.shutdown,
            address=self.address.strip(),
            show_terminal=bool(self.show_terminal),
            label=self.label.strip() or LAUNCH_AGENT_LABEL,
        )


@dataclass(frozen=True)
class ScheduleStatus:
    """launchd 定时任务当前状态。"""

    installed: bool
    loaded: bool
    label: str
    plist_path: Path
    spec: ScheduleSpec | None
    state: str = ""
    runs: int | None = None
    last_exit_code: int | None = None
    stdout_log: str = ""
    stderr_log: str = ""
    program_arguments: tuple[str, ...] = ()


def parse_time_spec(raw: str) -> tuple[int, int]:
    """解析 `HH:MM` 格式的时间字符串。"""
    cleaned = raw.strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", cleaned)
    if not match:
        raise ValueError(f"时间格式无效（期望 HH:MM，例如 05:00）: {raw!r}")
    hour = int(match.group(1))
    minute = int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"时间超出范围（00:00 ~ 23:59）: {raw!r}")
    return hour, minute


def parse_times_list(items: str | Iterable[str]) -> list[str]:
    """解析单个或多个时间项（支持英文/中文逗号分隔），去重排序为 `HH:MM`。"""
    raw_items: list[str] = [items] if isinstance(items, str) else list(items)
    parsed: set[tuple[int, int]] = set()
    for entry in raw_items:
        for token in re.split(r"[,，\s]+", str(entry).strip()):
            if token:
                parsed.add(parse_time_spec(token))
    if not parsed:
        raise ValueError("至少需要指定一个执行时间（例如 05:00）")
    return [f"{h:02d}:{m:02d}" for h, m in sorted(parsed)]


def parse_weekdays(items: str | Iterable[str | int]) -> list[int]:
    """解析星期过滤（空列表表示每天；0/7=周日，1..6=周一..周六）。"""
    raw_items: list[str | int] = [items] if isinstance(items, str) else list(items)
    result: set[int] = set()
    for entry in raw_items:
        if isinstance(entry, int):
            if entry == 7:
                result.add(0)
            elif 0 <= entry <= 6:
                result.add(entry)
            else:
                raise ValueError(f"星期编号超出范围（0-7）: {entry}")
            continue
        for token in re.split(r"[,，\s]+", str(entry).strip()):
            if not token:
                continue
            key = token.lower()
            if key not in _WEEKDAY_ALIASES:
                raise ValueError(f"无法识别的星期参数: {token!r}")
            result.add(_WEEKDAY_ALIASES[key])
    return sorted(result)


def format_schedule_summary(spec: ScheduleSpec) -> str:
    """生成面向用户的中文定时摘要。"""
    norm = spec.normalized()
    if norm.weekdays:
        # 展示顺序：一..六、日
        ordered = [d for d in (1, 2, 3, 4, 5, 6, 0) if d in norm.weekdays]
        day_text = "每周" + "、".join(_WEEKDAY_CN[d] for d in ordered)
    else:
        day_text = "每天"

    time_text = " / ".join(norm.times)
    flags: list[str] = []
    if norm.instance:
        flags.append(f"实例 {norm.instance}")
    if norm.close_game:
        flags.append("结束后关闭游戏")
    if norm.sleep:
        flags.append("结束后睡眠")
    elif norm.hibernate:
        flags.append("结束后休眠")
    elif norm.shutdown is not None:
        flags.append(f"结束后 {norm.shutdown}s 关机")
    flags.append("终端日志" if norm.show_terminal else "静默后台")
    suffix = f"（{'，'.join(flags)}）" if flags else ""
    return f"{day_text} {time_text}{suffix}"


def _build_run_args(spec: ScheduleSpec) -> list[str]:
    args: list[str] = ["run-onedragon"]
    if spec.instance:
        args.extend(["--instance", spec.instance])
    if spec.close_game:
        args.append("--close-game")
    if spec.sleep:
        args.append("--sleep")
    elif spec.hibernate:
        args.append("--hibernate")
    elif spec.shutdown is not None:
        args.extend(["--shutdown", str(spec.shutdown)])
    if spec.address:
        args.extend(["--address", spec.address])
    args.append("--show-terminal" if spec.show_terminal else "--no-show-terminal")
    return args


def build_launchd_plist(
    spec: ScheduleSpec,
    *,
    program_arguments: list[str] | None = None,
    working_directory: Path | None = None,
    logs_dir: Path | None = None,
    env_overrides: dict[str, str] | None = None,
) -> dict[str, Any]:
    """根据 ScheduleSpec 构建标准 macOS launchd LaunchAgent plist 字典。"""
    norm = spec.normalized()
    prog_args = (
        list(program_arguments)
        if program_arguments is not None
        else get_self_launch_command(*_build_run_args(norm))
    )
    work_dir = Path(working_directory) if working_directory is not None else get_data_dir()
    log_root = Path(logs_dir) if logs_dir is not None else get_logs_dir()

    intervals: list[dict[str, int]] = []
    for t_str in norm.times:
        hour, minute = parse_time_spec(t_str)
        if norm.weekdays:
            for wd in norm.weekdays:
                intervals.append({"Weekday": wd, "Hour": hour, "Minute": minute})
        else:
            intervals.append({"Hour": hour, "Minute": minute})

    calendar_value: dict[str, int] | list[dict[str, int]] = (
        intervals[0] if len(intervals) == 1 else intervals
    )

    env: dict[str, str] = {
        "PATH": DEFAULT_LAUNCHD_PATH,
        "LANG": "zh_CN.UTF-8",
    }
    custom_data_dir = os.environ.get(ENV_DATA_DIR, "").strip()
    if custom_data_dir:
        env[ENV_DATA_DIR] = custom_data_dir
    if env_overrides:
        env.update(env_overrides)

    return {
        "Label": norm.label,
        "ProgramArguments": prog_args,
        "WorkingDirectory": str(work_dir),
        "StartCalendarInterval": calendar_value,
        "EnvironmentVariables": env,
        "StandardOutPath": str(log_root / "schedule.stdout.log"),
        "StandardErrorPath": str(log_root / "schedule.stderr.log"),
        "ProcessType": "Interactive",
        "LimitLoadToSessionType": "Aqua",
        "RunAtLoad": False,
    }


def parse_launchd_plist(data: dict[str, Any]) -> ScheduleSpec:
    """从 launchd plist 字典反向解析 ScheduleSpec。"""
    label = str(data.get("Label") or LAUNCH_AGENT_LABEL)
    raw_cal = data.get("StartCalendarInterval")
    cal_items: list[dict[str, Any]]
    if isinstance(raw_cal, dict):
        cal_items = [raw_cal]
    elif isinstance(raw_cal, list):
        cal_items = [item for item in raw_cal if isinstance(item, dict)]
    else:
        cal_items = []

    times_set: set[str] = set()
    weekdays_set: set[int] = set()
    for item in cal_items:
        h = item.get("Hour")
        m = item.get("Minute")
        if isinstance(h, int) and isinstance(m, int) and 0 <= h <= 23 and 0 <= m <= 59:
            times_set.add(f"{h:02d}:{m:02d}")
        wd = item.get("Weekday")
        if isinstance(wd, int):
            weekdays_set.add(0 if wd == 7 else wd)

    prog_args = [str(a) for a in (data.get("ProgramArguments") or [])]
    instance = ""
    close_game = False
    sleep = False
    hibernate = False
    shutdown: int | None = None
    address = ""
    show_terminal = True

    idx = 0
    while idx < len(prog_args):
        tok = prog_args[idx]
        if tok in ("-i", "--instance") and idx + 1 < len(prog_args):
            instance = prog_args[idx + 1]
            idx += 2
            continue
        if tok in ("-c", "--close-game"):
            close_game = True
        elif tok == "--sleep":
            sleep = True
        elif tok == "--hibernate":
            hibernate = True
        elif tok in ("-s", "--shutdown"):
            if idx + 1 < len(prog_args) and prog_args[idx + 1].isdigit():
                shutdown = int(prog_args[idx + 1])
                idx += 2
                continue
            shutdown = 60
        elif tok == "--address" and idx + 1 < len(prog_args):
            address = prog_args[idx + 1]
            idx += 2
            continue
        elif tok == "--show-terminal":
            show_terminal = True
        elif tok == "--no-show-terminal":
            show_terminal = False
        idx += 1

    return ScheduleSpec(
        times=sorted(times_set) or ["05:00"],
        weekdays=sorted(weekdays_set),
        instance=instance,
        close_game=close_game,
        sleep=sleep,
        hibernate=hibernate,
        shutdown=shutdown,
        address=address,
        show_terminal=show_terminal,
        label=label,
    )


def get_launchd_domain() -> str:
    return f"gui/{os.getuid()}"


def _run_launchctl(args: list[str]) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["/bin/launchctl", *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        raise SchedulerError(f"调用 launchctl 失败: {exc}") from exc


def install_launch_agent(
    spec: ScheduleSpec,
    *,
    plist_path: Path | None = None,
    logs_dir: Path | None = None,
    load: bool = True,
) -> Path:
    """写入 LaunchAgent plist 并注册到当前用户 macOS GUI launchd 会话。"""
    norm = spec.normalized()
    target_plist = plist_path or get_launch_agent_plist_path(norm.label)
    log_root = logs_dir or get_logs_dir()

    target_plist.parent.mkdir(parents=True, exist_ok=True)
    log_root.mkdir(parents=True, exist_ok=True)

    payload = build_launchd_plist(norm, logs_dir=log_root)
    tmp_path = target_plist.with_suffix(".plist.tmp")
    with tmp_path.open("wb") as fp:
        plistlib.dump(payload, fp, fmt=plistlib.FMT_XML, sort_keys=True)
    os.replace(tmp_path, target_plist)

    if load:
        domain = get_launchd_domain()
        service = f"{domain}/{norm.label}"
        # 先卸载旧注册（若尚未加载则忽略）
        _run_launchctl(["bootout", service])
        res = _run_launchctl(["bootstrap", domain, str(target_plist)])
        if res.returncode != 0:
            detail = (res.stderr or res.stdout or "").strip() or f"exit={res.returncode}"
            raise SchedulerError(f"launchctl bootstrap 失败: {detail}")

    return target_plist


def remove_launch_agent(
    label: str = LAUNCH_AGENT_LABEL,
    *,
    plist_path: Path | None = None,
    unload: bool = True,
) -> bool:
    """从 launchd 卸载并删除 LaunchAgent plist。"""
    target_plist = plist_path or get_launch_agent_plist_path(label)
    if unload:
        service = f"{get_launchd_domain()}/{label}"
        _run_launchctl(["bootout", service])
    existed = target_plist.is_file()
    if existed:
        target_plist.unlink()
    return existed


def kickstart_launch_agent(label: str = LAUNCH_AGENT_LABEL) -> None:
    """立即手动触发一次已注册的 launchd 定时任务（不等待计划时间）。"""
    service = f"{get_launchd_domain()}/{label}"
    res = _run_launchctl(["kickstart", service])
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip() or f"exit={res.returncode}"
        raise SchedulerError(f"立即触发定时任务失败（请确认已启用定时任务）: {detail}")


def _parse_launchctl_print(output: str) -> tuple[str, int | None, int | None]:
    state = ""
    runs: int | None = None
    last_exit: int | None = None
    for line in output.splitlines():
        stripped = line.strip()
        if stripped.startswith("state = "):
            state = stripped.split("=", 1)[1].strip()
        elif stripped.startswith("runs = "):
            val = stripped.split("=", 1)[1].strip()
            if val.isdigit():
                runs = int(val)
        elif stripped.startswith("last exit code = "):
            val = stripped.split("=", 1)[1].strip()
            if val.lstrip("-").isdigit():
                last_exit = int(val)
    return state, runs, last_exit


def get_launch_agent_status(
    label: str = LAUNCH_AGENT_LABEL,
    *,
    plist_path: Path | None = None,
    query_launchctl: bool = True,
) -> ScheduleStatus:
    """读取 LaunchAgent plist 与 launchd 实时加载状态。"""
    target_plist = plist_path or get_launch_agent_plist_path(label)
    try:
        installed = target_plist.is_file()
    except OSError:
        installed = False
    spec: ScheduleSpec | None = None
    stdout_log = ""
    stderr_log = ""
    prog_args: tuple[str, ...] = ()

    if installed:
        try:
            with target_plist.open("rb") as fp:
                data = plistlib.load(fp)
            if isinstance(data, dict):
                spec = parse_launchd_plist(data)
                stdout_log = str(data.get("StandardOutPath") or "")
                stderr_log = str(data.get("StandardErrorPath") or "")
                prog_args = tuple(str(a) for a in (data.get("ProgramArguments") or []))
        except Exception:
            spec = None

    loaded = False
    state = ""
    runs: int | None = None
    last_exit: int | None = None
    if query_launchctl:
        service = f"{get_launchd_domain()}/{label}"
        try:
            res = _run_launchctl(["print", service])
            if res.returncode == 0:
                loaded = True
                state, runs, last_exit = _parse_launchctl_print(res.stdout)
        except SchedulerError:
            loaded = False

    return ScheduleStatus(
        installed=installed,
        loaded=loaded,
        label=label,
        plist_path=target_plist,
        spec=spec,
        state=state,
        runs=runs,
        last_exit_code=last_exit,
        stdout_log=stdout_log,
        stderr_log=stderr_log,
        program_arguments=prog_args,
    )

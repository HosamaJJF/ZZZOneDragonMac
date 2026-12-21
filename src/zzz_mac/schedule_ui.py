from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from zzz_mac.headless_monitor import (
    ActiveHeadlessRun,
    StopHeadlessResult,
    inspect_active_headless_run,
    launch_terminal_log_viewer,
    stop_active_headless_run,
)
from zzz_mac.paths import get_logs_dir
from zzz_mac.scheduler import (
    ScheduleSpec,
    ScheduleStatus,
    format_schedule_summary,
    get_launch_agent_status,
    install_launch_agent,
    kickstart_launch_agent,
    remove_launch_agent,
)

MAX_SCHEDULE_TIMES = 8

# 界面展示顺序：周一 ~ 周日，对应 launchd Weekday (1..6, 0)
WEEKDAY_DISPLAY_ITEMS: tuple[tuple[int, str], ...] = (
    (1, "周一"),
    (2, "周二"),
    (3, "周三"),
    (4, "周四"),
    (5, "周五"),
    (6, "周六"),
    (0, "周日"),
)


@dataclass(frozen=True)
class ScheduleBackend:
    """便于单元测试注入的定时调度操作集合。"""

    get_status: Callable[..., ScheduleStatus] = get_launch_agent_status
    install: Callable[..., Path] = install_launch_agent
    remove: Callable[..., bool] = remove_launch_agent
    kickstart: Callable[..., None] = kickstart_launch_agent
    logs_dir: Callable[[], Path] = get_logs_dir
    open_dir: Callable[[Path], Any] | None = None
    inspect_active: Callable[..., ActiveHeadlessRun] = inspect_active_headless_run
    stop_active: Callable[..., StopHeadlessResult] = stop_active_headless_run
    open_terminal_log: Callable[..., Path | None] = launch_terminal_log_viewer


def default_schedule_spec() -> ScheduleSpec:
    return ScheduleSpec(times=["05:00"], close_game=True, show_terminal=True)


def normalize_instance_input(raw: str) -> str:
    """校验并规范化逗号/空白分隔的账号实例编号输入。"""
    cleaned = raw.strip()
    if not cleaned:
        return ""
    tokens = [tok for tok in re.split(r"[,，\s]+", cleaned) if tok]
    if not tokens:
        return ""
    result: list[str] = []
    seen: set[int] = set()
    for tok in tokens:
        if not tok.isdigit() or int(tok) <= 0:
            raise ValueError(f"运行实例编号必须为正整数（如 1 或 1,2），当前无效值: {tok!r}")
        idx = int(tok)
        if idx not in seen:
            seen.add(idx)
            result.append(str(idx))
    return ",".join(result)


def suggest_next_time(existing_times: list[str]) -> tuple[int, int]:
    """根据已有时间列表推荐一个新的默认时间点 (hour, minute)。"""
    existing = set(existing_times)
    for candidate in ("20:00", "05:00", "12:00", "08:00", "18:00", "22:00"):
        if candidate not in existing:
            h, m = candidate.split(":")
            return int(h), int(m)
    for hour in range(24):
        cand = f"{hour:02d}:00"
        if cand not in existing:
            return hour, 0
    return 5, 0


def weekdays_from_selection(selected: list[int]) -> list[int]:
    """将选中的星期集合转换为 ScheduleSpec.weekdays（7 天全选归一为空列表表示每天）。"""
    unique = sorted({d for d in selected if 0 <= d <= 6})
    if not unique:
        raise ValueError("请至少选择一个执行星期")
    if len(unique) == 7:
        return []
    return unique


def format_weekday_hint(selected: list[int]) -> str:
    """根据当前勾选的星期生成简洁中文提示。"""
    unique = {d for d in selected if 0 <= d <= 6}
    if not unique:
        return "请至少选择一天"
    if len(unique) == 7:
        return "每天执行"
    names = [label for wd, label in WEEKDAY_DISPLAY_ITEMS if wd in unique]
    return "每" + "、".join(names)


def format_launchd_status_line(
    status: ScheduleStatus,
    active_run: ActiveHeadlessRun | None = None,
) -> str:
    """生成弹窗顶部展示的 launchd 与后台运行实时状态摘要。"""
    if not status.installed:
        base = "当前状态：未启用"
    elif not status.loaded:
        base = "当前状态：已写入配置，但尚未加载到 launchd（点击「保存并启用」重新注册）"
    else:
        parts: list[str] = ["launchd 已加载"]
        if status.state:
            parts.append(f"状态 {status.state}")
        if status.runs is not None:
            parts.append(f"已运行 {status.runs} 次")
        if status.last_exit_code is not None:
            parts.append(f"上次退出码 {status.last_exit_code}")
        base = f"当前状态：已启用（{'，'.join(parts)}）"

    if active_run is not None and active_run.running and active_run.pid:
        run_label = "后台暂停中" if active_run.status == "paused" else "后台运行中"
        return f"{base} ｜ {run_label}（PID {active_run.pid}）"
    return base


def format_available_instances_hint(ctx: Any) -> str:
    """读取上下文中的已有账号实例列表，生成辅助说明文字。"""
    od_cfg = getattr(ctx, "one_dragon_config", None)
    instance_list = getattr(od_cfg, "instance_list", None) or []
    if not instance_list:
        return "留空则遵循上方「运行实例」配置；多实例用逗号分隔（如 1,2）"
    labels: list[str] = []
    for item in instance_list:
        idx = getattr(item, "idx", None)
        name = getattr(item, "name", "")
        if idx is not None:
            labels.append(f"{idx}({name})" if name else str(idx))
    if not labels:
        return "留空则遵循上方「运行实例」配置；多实例用逗号分隔（如 1,2）"
    return f"留空遵循上方「运行实例」配置；当前实例：{'、'.join(labels)}"


def _open_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(["open", str(path)])


def create_schedule_setting_dialog(
    parent: Any,
    *,
    ctx: Any = None,
    initial_spec: ScheduleSpec | None = None,
    backend: ScheduleBackend | None = None,
) -> Any:
    """创建宽敞完整的 macOS 定时每日运行设置对话框（MessageBoxBase）。"""
    from PySide6.QtCore import Qt, QTime
    from PySide6.QtGui import QColor
    from PySide6.QtWidgets import (
        QFrame,
        QHBoxLayout,
        QScrollArea,
        QVBoxLayout,
        QWidget,
    )
    from qfluentwidgets import (
        CaptionLabel,
        CheckBox,
        FluentIcon,
        InfoBar,
        LineEdit,
        MessageBoxBase,
        PillPushButton,
        PushButton,
        StrongBodyLabel,
        SubtitleLabel,
        TimeEdit,
        TransparentPushButton,
        TransparentToolButton,
    )

    ops = backend or ScheduleBackend()

    class _TimeRow(QWidget):
        def __init__(self, hour: int, minute: int, on_remove: Callable[[Any], None], row_parent=None) -> None:
            super().__init__(row_parent)
            layout = QHBoxLayout(self)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)

            self.time_edit = TimeEdit(self)
            self.time_edit.setDisplayFormat("HH:mm")
            self.time_edit.setTime(QTime(hour, minute))
            self.time_edit.setMinimumWidth(140)
            layout.addWidget(self.time_edit)

            self.remove_btn = TransparentToolButton(FluentIcon.DELETE, self)
            self.remove_btn.setToolTip("删除此时间点")
            self.remove_btn.clicked.connect(lambda: on_remove(self))
            layout.addWidget(self.remove_btn)
            layout.addStretch(1)

        def time_str(self) -> str:
            # macOS 上点击按钮可能不触发焦点转移，先强制提交输入框中的编辑文本
            self.time_edit.interpretText()
            t = self.time_edit.time()
            return f"{t.hour():02d}:{t.minute():02d}"

        def set_time_str(self, hhmm: str) -> None:
            parts = hhmm.split(":")
            self.time_edit.setTime(QTime(int(parts[0]), int(parts[1])))

    class MacScheduleSettingDialog(MessageBoxBase):
        """macOS launchd 定时每日运行完整配置弹窗。"""

        def __init__(self, dlg_parent=None) -> None:
            super().__init__(dlg_parent)
            self._ops = ops
            self._ctx = ctx
            self._status = self._ops.get_status(query_launchctl=True)
            self._active_run = self._safe_inspect_active()
            base_spec = (
                self._status.spec
                or initial_spec
                or default_schedule_spec()
            ).normalized()
            self._base_spec = base_spec
            self.saved_spec: ScheduleSpec | None = None
            self.schedule_changed: bool = False
            self._time_rows: list[_TimeRow] = []

            self.widget.setMinimumWidth(560)
            self.viewLayout.setContentsMargins(24, 20, 24, 14)
            self.viewLayout.setSpacing(8)

            def _make_hint(text: str) -> CaptionLabel:
                lbl = CaptionLabel(text, self)
                lbl.setTextColor(QColor(102, 102, 102), QColor(175, 175, 175))
                lbl.setWordWrap(True)
                return lbl

            # 标题与当前 launchd 状态
            self.title_label = SubtitleLabel("定时每日运行设置（macOS）", self)
            self.viewLayout.addWidget(self.title_label)

            self.status_label = _make_hint(
                format_launchd_status_line(self._status, self._active_run)
            )
            self.viewLayout.addWidget(self.status_label)

            # ① 执行时间
            time_header = QHBoxLayout()
            time_header.setContentsMargins(0, 4, 0, 0)
            time_header.addWidget(StrongBodyLabel("每日执行时间（24 小时制）", self))
            time_header.addStretch(1)
            self.add_time_btn = PushButton(icon=FluentIcon.ADD, text="添加时间", parent=self)
            self.add_time_btn.clicked.connect(self._on_add_time_clicked)
            time_header.addWidget(self.add_time_btn)
            self.viewLayout.addLayout(time_header)

            self._times_container = QWidget(self)
            self._times_layout = QVBoxLayout(self._times_container)
            self._times_layout.setContentsMargins(0, 2, 0, 2)
            self._times_layout.setSpacing(6)

            self._times_scroll = QScrollArea(self)
            self._times_scroll.setWidgetResizable(True)
            self._times_scroll.setFrameShape(QFrame.Shape.NoFrame)
            self._times_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._times_scroll.setWidget(self._times_container)
            self._times_scroll.setStyleSheet(
                "QScrollArea { background: transparent; border: none; }"
                "QScrollArea > QWidget > QWidget { background: transparent; }"
            )
            self.viewLayout.addWidget(self._times_scroll)

            for t_str in base_spec.times:
                h_str, m_str = t_str.split(":")
                self._append_time_row(int(h_str), int(m_str))

            time_tip = _make_hint("可直接键入数字或点击微调修改时间，支持多个时间点（保存自动去重排序）。")
            self.viewLayout.addWidget(time_tip)

            # ② 执行周期（星期）
            weekday_header = QHBoxLayout()
            weekday_header.setContentsMargins(0, 6, 0, 0)
            weekday_header.addWidget(StrongBodyLabel("执行周期", self))
            self.weekday_hint_label = _make_hint("")
            self.weekday_hint_label.setWordWrap(False)
            weekday_header.addSpacing(8)
            weekday_header.addWidget(self.weekday_hint_label)
            weekday_header.addStretch(1)
            self.select_all_days_btn = TransparentPushButton("全选每天", self)
            self.select_all_days_btn.clicked.connect(self._on_select_all_weekdays)
            weekday_header.addWidget(self.select_all_days_btn)
            self.viewLayout.addLayout(weekday_header)

            weekday_row = QHBoxLayout()
            weekday_row.setContentsMargins(0, 0, 0, 0)
            weekday_row.setSpacing(6)
            self.weekday_buttons: dict[int, PillPushButton] = {}
            initial_days = set(base_spec.weekdays) if base_spec.weekdays else {0, 1, 2, 3, 4, 5, 6}
            for wd, label in WEEKDAY_DISPLAY_ITEMS:
                btn = PillPushButton(label, self)
                btn.setCheckable(True)
                btn.setChecked(wd in initial_days)
                btn.toggled.connect(self._refresh_weekday_hint)
                self.weekday_buttons[wd] = btn
                weekday_row.addWidget(btn)
            weekday_row.addStretch(1)
            self.viewLayout.addLayout(weekday_row)
            self._refresh_weekday_hint()

            # ③ 指定运行实例
            inst_title = StrongBodyLabel("指定运行实例（可选）", self)
            inst_title.setContentsMargins(0, 4, 0, 0)
            self.viewLayout.addWidget(inst_title)
            self.instance_edit = LineEdit(self)
            self.instance_edit.setClearButtonEnabled(True)
            self.instance_edit.setPlaceholderText("留空按当前一条龙设置运行；多实例用逗号分隔，如 1,2")
            self.instance_edit.setText(base_spec.instance)
            self.viewLayout.addWidget(self.instance_edit)

            self.instance_hint = _make_hint(format_available_instances_hint(self._ctx))
            self.viewLayout.addWidget(self.instance_hint)

            # ④ 运行监控与结束后操作
            after_title = StrongBodyLabel("运行日志与结束后操作", self)
            after_title.setContentsMargins(0, 4, 0, 0)
            self.viewLayout.addWidget(after_title)

            self.show_terminal_cb = CheckBox(
                "运行时后台打开默认终端查看日志（不抢焦点，支持按键暂停/停止）",
                self,
            )
            self.show_terminal_cb.setChecked(base_spec.show_terminal)
            self.viewLayout.addWidget(self.show_terminal_cb)

            after_row = QHBoxLayout()
            after_row.setContentsMargins(0, 2, 0, 0)
            after_row.setSpacing(20)
            self.close_game_cb = CheckBox("结束后关闭游戏", self)
            self.close_game_cb.setChecked(base_spec.close_game)
            self.sleep_cb = CheckBox("结束后系统睡眠", self)
            self.sleep_cb.setChecked(base_spec.sleep)
            after_row.addWidget(self.close_game_cb)
            after_row.addWidget(self.sleep_cb)
            after_row.addStretch(1)
            self.viewLayout.addLayout(after_row)

            # ⑤ 快捷运维操作
            action_row = QHBoxLayout()
            action_row.setContentsMargins(0, 6, 0, 0)
            action_row.setSpacing(8)
            self.run_now_btn = PushButton(icon=FluentIcon.PLAY, text="保存并立即试跑", parent=self)
            self.watch_log_btn = PushButton(icon=FluentIcon.COMMAND_PROMPT, text="打开实时日志", parent=self)
            self.stop_run_btn = PushButton(icon=FluentIcon.PAUSE, text="停止当前任务", parent=self)
            self.stop_run_btn.setEnabled(bool(self._active_run and self._active_run.running))

            self.run_now_btn.clicked.connect(self._on_run_now_clicked)
            self.watch_log_btn.clicked.connect(self._on_watch_log_clicked)
            self.stop_run_btn.clicked.connect(self._on_stop_run_clicked)

            action_row.addWidget(self.run_now_btn)
            action_row.addWidget(self.watch_log_btn)
            action_row.addWidget(self.stop_run_btn)
            action_row.addStretch(1)
            self.viewLayout.addLayout(action_row)

            manage_row = QHBoxLayout()
            manage_row.setContentsMargins(0, 2, 0, 0)
            manage_row.setSpacing(8)
            self.open_log_btn = PushButton(icon=FluentIcon.FOLDER, text="打开日志目录", parent=self)
            self.disable_btn = PushButton(icon=FluentIcon.CLOSE, text="停用定时任务", parent=self)
            self.disable_btn.setEnabled(self._status.installed)

            self.open_log_btn.clicked.connect(self._on_open_log_clicked)
            self.disable_btn.clicked.connect(self._on_disable_clicked)

            manage_row.addWidget(self.open_log_btn)
            manage_row.addWidget(self.disable_btn)
            manage_row.addStretch(1)
            self.viewLayout.addLayout(manage_row)

            wake_tip = _make_hint(
                "提示：Mac 锁屏睡眠时会在唤醒后自动补跑；如需接通电源时按时自动唤醒，可在终端执行 "
                "sudo pmset repeat wakeorpoweron MTWRFSU HH:MM:00"
            )
            self.viewLayout.addWidget(wake_tip)

            self.yesButton.setText("保存并启用")
            self.cancelButton.setText("取消")

        def _append_time_row(self, hour: int, minute: int) -> _TimeRow:
            row = _TimeRow(hour, minute, self._on_remove_time_row, row_parent=self._times_container)
            self._time_rows.append(row)
            self._times_layout.addWidget(row)
            self._refresh_time_rows_state()
            return row

        def _refresh_time_rows_state(self) -> None:
            can_remove = len(self._time_rows) > 1
            for row in self._time_rows:
                row.remove_btn.setEnabled(can_remove)
            self.add_time_btn.setEnabled(len(self._time_rows) < MAX_SCHEDULE_TIMES)
            # 1~2 行按实际高度展示，超过 2 行固定滚动区高度确保对话框总高稳妥适配小屏窗口
            visible_rows = min(len(self._time_rows), 2)
            row_h = max(36, self._time_rows[0].sizeHint().height()) if self._time_rows else 36
            spacing = self._times_layout.spacing()
            margins = self._times_layout.contentsMargins()
            target_h = (
                visible_rows * row_h
                + max(0, visible_rows - 1) * spacing
                + margins.top()
                + margins.bottom()
                + 2
            )
            self._times_scroll.setFixedHeight(target_h)

        def _on_add_time_clicked(self) -> None:
            if len(self._time_rows) >= MAX_SCHEDULE_TIMES:
                return
            hour, minute = suggest_next_time([row.time_str() for row in self._time_rows])
            self._append_time_row(hour, minute)

        def _on_remove_time_row(self, row: _TimeRow) -> None:
            if len(self._time_rows) <= 1 or row not in self._time_rows:
                return
            self._time_rows.remove(row)
            self._times_layout.removeWidget(row)
            row.deleteLater()
            self._refresh_time_rows_state()

        def _selected_weekdays(self) -> list[int]:
            return [wd for wd, btn in self.weekday_buttons.items() if btn.isChecked()]

        def _on_select_all_weekdays(self) -> None:
            for btn in self.weekday_buttons.values():
                btn.setChecked(True)
            self._refresh_weekday_hint()

        def _refresh_weekday_hint(self, *_args: Any) -> None:
            self.weekday_hint_label.setText(format_weekday_hint(self._selected_weekdays()))

        def _safe_inspect_active(self) -> ActiveHeadlessRun | None:
            try:
                return self._ops.inspect_active()
            except Exception:
                return None

        def _refresh_status_banner(self) -> None:
            self._status = self._ops.get_status(query_launchctl=True)
            self._active_run = self._safe_inspect_active()
            self.status_label.setText(
                format_launchd_status_line(self._status, self._active_run)
            )
            self.disable_btn.setEnabled(self._status.installed)
            self.stop_run_btn.setEnabled(bool(self._active_run and self._active_run.running))

        def collect_spec(self) -> ScheduleSpec:
            times = [row.time_str() for row in self._time_rows]
            weekdays = weekdays_from_selection(self._selected_weekdays())
            instance = normalize_instance_input(self.instance_edit.text())
            sleep_enabled = bool(self.sleep_cb.isChecked())
            return ScheduleSpec(
                times=times,
                weekdays=weekdays,
                instance=instance,
                close_game=bool(self.close_game_cb.isChecked()),
                sleep=sleep_enabled,
                hibernate=False if sleep_enabled else self._base_spec.hibernate,
                shutdown=None if sleep_enabled else self._base_spec.shutdown,
                address=self._base_spec.address,
                show_terminal=bool(self.show_terminal_cb.isChecked()),
                label=self._base_spec.label,
            ).normalized()

        def _save_to_launchd(self) -> ScheduleSpec | None:
            try:
                spec = self.collect_spec()
                self._ops.install(spec)
            except Exception as exc:
                InfoBar.error(
                    title="保存定时任务失败",
                    content=str(exc),
                    parent=self,
                    duration=5000,
                )
                return None
            self.saved_spec = spec
            self._base_spec = spec
            self.schedule_changed = True
            self._refresh_status_banner()
            return spec

        def validate(self) -> bool:
            return self._save_to_launchd() is not None

        def _on_run_now_clicked(self) -> None:
            spec = self._save_to_launchd()
            if spec is None:
                return
            try:
                self._ops.kickstart()
                detail = (
                    "已自动在后台打开默认终端实时日志（不抢焦点）"
                    if spec.show_terminal
                    else f"日志位置：{self._ops.logs_dir()}"
                )
                InfoBar.success(
                    title="已触发后台试跑",
                    content=detail,
                    parent=self,
                    duration=4000,
                )
            except Exception as exc:
                InfoBar.error(
                    title="触发试跑失败",
                    content=str(exc),
                    parent=self,
                    duration=5000,
                )

        def _on_watch_log_clicked(self) -> None:
            active = self._safe_inspect_active()
            try:
                opened = self._ops.open_terminal_log(
                    target_pid=active.pid if active and active.running else None,
                    background=False,
                    logs_dir=self._ops.logs_dir(),
                )
                if opened is None:
                    raise RuntimeError("未能打开默认终端窗口")
                InfoBar.success(
                    title="已打开实时日志终端",
                    content="支持按 s / Ctrl+C 优雅停止、按 p 暂停/继续",
                    parent=self,
                    duration=3500,
                )
            except Exception as exc:
                InfoBar.error(
                    title="打开实时日志失败",
                    content=str(exc),
                    parent=self,
                    duration=4000,
                )

        def _on_stop_run_clicked(self) -> None:
            try:
                res = self._ops.stop_active(force=False, timeout=5.0)
                self._refresh_status_banner()
                if not res.was_running:
                    InfoBar.info(
                        title="无运行中的任务",
                        content=res.message,
                        parent=self,
                        duration=3000,
                    )
                elif res.stopped:
                    InfoBar.success(
                        title="已停止后台一条龙",
                        content=res.message,
                        parent=self,
                        duration=4000,
                    )
                else:
                    InfoBar.warning(
                        title="已发送停止信号",
                        content=res.message,
                        parent=self,
                        duration=5000,
                    )
            except Exception as exc:
                InfoBar.error(
                    title="停止任务失败",
                    content=str(exc),
                    parent=self,
                    duration=5000,
                )

        def _on_open_log_clicked(self) -> None:
            log_dir = self._ops.logs_dir()
            opener = self._ops.open_dir or _open_directory
            try:
                opener(log_dir)
            except Exception as exc:
                InfoBar.error(
                    title="打开日志目录失败",
                    content=str(exc),
                    parent=self,
                    duration=4000,
                )

        def _on_disable_clicked(self) -> None:
            try:
                self._ops.remove()
                self.schedule_changed = True
                self._refresh_status_banner()
                InfoBar.info(
                    title="已停用定时任务",
                    content="已从 macOS launchd 移除定时调度",
                    parent=self,
                    duration=3000,
                )
            except Exception as exc:
                InfoBar.error(
                    title="停用定时任务失败",
                    content=str(exc),
                    parent=self,
                    duration=5000,
                )

    return MacScheduleSettingDialog(parent)


def create_schedule_setting_card(
    host_interface: Any,
    *,
    backend: ScheduleBackend | None = None,
) -> Any:
    """创建挂载在「一条龙运行 → 运行设置」的单行定时任务卡片（开关 + 设置按钮）。"""
    from one_dragon_qt.widgets.setting_card.switch_setting_card import SwitchSettingCard
    from PySide6.QtCore import Qt
    from qfluentwidgets import FluentIcon, InfoBar, PushButton

    ops = backend or ScheduleBackend()

    class MacScheduleSettingCard(SwitchSettingCard):
        """与上游「应用通知」风格一致的定时每日运行卡片。"""

        def __init__(self, card_parent=None) -> None:
            super().__init__(
                icon=FluentIcon.CALENDAR,
                title="定时每日运行（macOS）",
                content="未启用（点击右侧「设置」配置执行时间与周期）",
                parent=card_parent,
            )
            self._host = host_interface
            self._ops = ops
            self._full_content: str = ""
            self._last_spec: ScheduleSpec = default_schedule_spec()

            self.setting_btn = PushButton(text="设置", icon=FluentIcon.SETTING, parent=self)
            self.setting_btn.clicked.connect(self.open_settings_dialog)
            self.hBoxLayout.addWidget(self.setting_btn, 0, Qt.AlignmentFlag.AlignRight)
            self.hBoxLayout.addSpacing(16)

            self.value_changed.connect(self._on_switch_changed)
            self.refresh_from_system()

        def _available_content_width(self) -> int:
            card_w = self.width()
            if card_w <= 0:
                return 220
            controls_w = self.btn.sizeHint().width() + self.setting_btn.sizeHint().width()
            # 预留左侧图标、左右边距与控件间距，确保摘要不把开关与设置按钮挤出右边界
            return max(110, card_w - controls_w - 115)

        def _apply_elided_content(self) -> None:
            text = self._full_content
            max_w = self._available_content_width()
            self.contentLabel.setMaximumWidth(max_w)
            fm = self.contentLabel.fontMetrics()
            elided = fm.elidedText(text, Qt.TextElideMode.ElideRight, max_w)
            self.contentLabel.setText(elided)
            self.contentLabel.setVisible(bool(text))
            self.contentLabel.setToolTip(text if fm.horizontalAdvance(text) > max_w else "")
            self.setToolTip(text)

        def setContent(self, content: str) -> None:  # noqa: N802
            self._full_content = content or ""
            self._apply_elided_content()

        def resizeEvent(self, event) -> None:  # noqa: N802
            super().resizeEvent(event)
            self._apply_elided_content()

        def refresh_from_system(self) -> ScheduleStatus:
            status = self._ops.get_status(query_launchctl=False)
            if status.spec is not None:
                self._last_spec = status.spec.normalized()
            self.setValue(status.installed, emit_signal=False)
            if status.installed:
                self.setContent(f"已启用：{format_schedule_summary(self._last_spec)}")
            else:
                self.setContent("未启用（点击右侧「设置」配置执行时间与周期）")
            return status

        def _toast_parent(self) -> Any:
            win = self._host.window() if hasattr(self._host, "window") else None
            return win if win is not None else self._host

        def _on_switch_changed(self, checked: bool) -> None:
            if checked:
                try:
                    spec = self._last_spec.normalized()
                    self._ops.install(spec)
                    self.setContent(f"已启用：{format_schedule_summary(spec)}")
                    InfoBar.success(
                        title="已启用定时任务",
                        content=f"{format_schedule_summary(spec)}（点击「设置」可调整时间与周期）",
                        parent=self._toast_parent(),
                        duration=3500,
                    )
                except Exception as exc:
                    self.setValue(False, emit_signal=False)
                    InfoBar.error(
                        title="启用定时任务失败",
                        content=str(exc),
                        parent=self._toast_parent(),
                        duration=5000,
                    )
            else:
                try:
                    self._ops.remove()
                    self.setContent("未启用（点击右侧「设置」配置执行时间与周期）")
                    InfoBar.info(
                        title="已停用定时任务",
                        content="已从 macOS launchd 移除定时调度",
                        parent=self._toast_parent(),
                        duration=3000,
                    )
                except Exception as exc:
                    self.setValue(True, emit_signal=False)
                    InfoBar.error(
                        title="停用定时任务失败",
                        content=str(exc),
                        parent=self._toast_parent(),
                        duration=5000,
                    )

        def open_settings_dialog(self) -> Any:
            parent_win = self._toast_parent()
            dialog = create_schedule_setting_dialog(
                parent_win,
                ctx=getattr(self._host, "ctx", None),
                initial_spec=self._last_spec,
                backend=self._ops,
            )
            accepted = dialog.exec()
            self.refresh_from_system()
            if accepted and dialog.saved_spec is not None:
                InfoBar.success(
                    title="定时任务已更新",
                    content=format_schedule_summary(dialog.saved_spec),
                    parent=parent_win,
                    duration=3500,
                )
            return dialog

    return MacScheduleSettingCard(card_parent=host_interface)

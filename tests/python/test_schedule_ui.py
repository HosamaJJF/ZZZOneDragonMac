from __future__ import annotations

import gc
import os
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

from zzz_mac.config import MacBridgeConfig, get_project_root
from zzz_mac.headless_monitor import ActiveHeadlessRun, StopHeadlessResult
from zzz_mac.paths import APP_NAME
from zzz_mac.schedule_ui import (
    MAX_SCHEDULE_TIMES,
    ScheduleBackend,
    create_schedule_setting_card,
    create_schedule_setting_dialog,
    format_available_instances_hint,
    format_launchd_status_line,
    format_weekday_hint,
    normalize_instance_input,
    suggest_next_time,
    weekdays_from_selection,
)
from zzz_mac.scheduler import ScheduleSpec, ScheduleStatus


def _find_upstream_dir() -> Path | None:
    for candidate in (
        get_project_root() / "upstream",
        Path.home() / "Library" / "Application Support" / APP_NAME / "upstream",
    ):
        if (candidate / "src").is_dir():
            return candidate
    return None


def test_schedule_ui_helpers() -> None:
    assert normalize_instance_input("") == ""
    assert normalize_instance_input("   ") == ""
    assert normalize_instance_input("1") == "1"
    assert normalize_instance_input("2， 1, 2  3") == "2,1,3"

    for bad in ("0", "-1", "abc", "1,foo"):
        with pytest.raises(ValueError):
            normalize_instance_input(bad)

    assert suggest_next_time(["05:00"]) == (20, 0)
    assert suggest_next_time(["05:00", "20:00"]) == (12, 0)

    assert weekdays_from_selection([0, 1, 2, 3, 4, 5, 6]) == []
    assert weekdays_from_selection([5, 1, 3, 1]) == [1, 3, 5]
    with pytest.raises(ValueError):
        weekdays_from_selection([])

    assert format_weekday_hint([0, 1, 2, 3, 4, 5, 6]) == "每天执行"
    assert format_weekday_hint([1, 3, 5]) == "每周一、周三、周五"
    assert format_weekday_hint([]) == "请至少选择一天"

    uninstalled = ScheduleStatus(
        installed=False,
        loaded=False,
        label="com.zzzonemac.onedragon",
        plist_path=Path("/tmp/test.plist"),
        spec=None,
    )
    assert "未启用" in format_launchd_status_line(uninstalled)

    loaded = ScheduleStatus(
        installed=True,
        loaded=True,
        label="com.zzzonemac.onedragon",
        plist_path=Path("/tmp/test.plist"),
        spec=ScheduleSpec(times=["05:00"]),
        state="waiting",
        runs=3,
        last_exit_code=0,
    )
    line = format_launchd_status_line(loaded)
    assert "launchd 已加载" in line
    assert "已运行 3 次" in line
    assert "上次退出码 0" in line

    fake_ctx = SimpleNamespace(
        one_dragon_config=SimpleNamespace(
            instance_list=[
                SimpleNamespace(idx=1, name="主号"),
                SimpleNamespace(idx=2, name="小号"),
            ]
        )
    )
    hint = format_available_instances_hint(fake_ctx)
    assert "1(主号)" in hint and "2(小号)" in hint


@dataclass
class _FakeScheduleStore:
    installed: bool = False
    loaded: bool = False
    spec: ScheduleSpec | None = None
    install_calls: int = 0
    remove_calls: int = 0
    kickstart_calls: int = 0
    opened_dirs: list[Path] | None = None
    active_running: bool = False
    active_pid: int = 43210
    stop_calls: int = 0
    watch_calls: list[dict[str, object]] | None = None

    def make_backend(self, tmp_path: Path) -> ScheduleBackend:
        plist_path = tmp_path / "com.zzzonemac.onedragon.plist"
        logs_path = tmp_path / "logs"
        self.opened_dirs = []
        self.watch_calls = []

        def _get_status(*, query_launchctl: bool = True, **_kwargs) -> ScheduleStatus:
            return ScheduleStatus(
                installed=self.installed,
                loaded=self.loaded if query_launchctl else False,
                label="com.zzzonemac.onedragon",
                plist_path=plist_path,
                spec=self.spec,
                state="waiting" if self.loaded else "",
                runs=2 if self.loaded else None,
                last_exit_code=0 if self.loaded else None,
            )

        def _install(spec: ScheduleSpec, **_kwargs) -> Path:
            self.spec = spec.normalized()
            self.installed = True
            self.loaded = True
            self.install_calls += 1
            return plist_path

        def _remove(**_kwargs) -> bool:
            existed = self.installed
            self.installed = False
            self.loaded = False
            self.spec = None
            self.remove_calls += 1
            return existed

        def _kickstart(**_kwargs) -> None:
            if not self.installed:
                raise RuntimeError("not installed")
            self.kickstart_calls += 1

        def _open_dir(path: Path) -> None:
            assert self.opened_dirs is not None
            self.opened_dirs.append(path)

        def _inspect_active(**_kwargs) -> ActiveHeadlessRun:
            return ActiveHeadlessRun(
                running=self.active_running,
                pid=self.active_pid if self.active_running else None,
                status="running" if self.active_running else "idle",
                started_at="2026-12-21T17:30:00" if self.active_running else "",
                updated_at="",
                log_path=logs_path / "onedragon.latest.log",
            )

        def _stop_active(**_kwargs) -> StopHeadlessResult:
            self.stop_calls += 1
            was = self.active_running
            self.active_running = False
            return StopHeadlessResult(
                was_running=was,
                stopped=was,
                pid=self.active_pid if was else None,
                signal_sent="SIGTERM" if was else "",
                message="已停止后台一条龙任务" if was else "无运行中的任务",
            )

        def _open_terminal_log(**kwargs) -> Path:
            assert self.watch_calls is not None
            self.watch_calls.append(dict(kwargs))
            return logs_path / "watch_onedragon.command"

        return ScheduleBackend(
            get_status=_get_status,
            install=_install,
            remove=_remove,
            kickstart=_kickstart,
            logs_dir=lambda: logs_path,
            open_dir=_open_dir,
            inspect_active=_inspect_active,
            stop_active=_stop_active,
            open_terminal_log=_open_terminal_log,
        )


def test_schedule_card_and_dialog_full_workflow_offscreen(tmp_path: Path) -> None:
    upstream_dir = _find_upstream_dir()
    if upstream_dir is None:
        pytest.skip("本地与用户数据目录均未找到 upstream/src")

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from zzz_mac.patches import apply_runtime_patches

    cfg = MacBridgeConfig(
        bundle_id="com.miHoYo.Nap",
        maatools_address="127.0.0.1:1717",
        upstream_dir=str(upstream_dir),
        config_path=tmp_path / "mac_bridge.yml",
    )
    apply_runtime_patches(cfg, include_gui=True)

    from PySide6.QtCore import QTime
    from PySide6.QtWidgets import QApplication
    from zzz_od.context.zzz_context import ZContext
    from zzz_od.gui.view.one_dragon.zzz_one_dragon_run_interface import ZOneDragonRunInterface

    app = QApplication.instance() or QApplication([])
    ctx = ZContext()
    ctx.init_controller()

    # 1. 验证在「一条龙运行」页面上卡片开关与「设置」按钮完整可见、不被右边界裁切
    od = ZOneDragonRunInterface(ctx)
    od.resize(1000, 720)
    od.show()
    od.on_interface_shown()
    app.processEvents()
    gc.collect()
    app.processEvents()

    mounted_card = getattr(od, "_mac_schedule_card", None)
    assert mounted_card is not None
    assert mounted_card.btn.isVisible()
    assert mounted_card.setting_btn.isVisible()
    assert mounted_card.btn.geometry().right() < mounted_card.width()
    assert mounted_card.setting_btn.geometry().right() <= mounted_card.width()

    # 2. 使用假后端测试卡片开关启停与 GC 后信号存活
    store = _FakeScheduleStore(
        installed=True,
        loaded=True,
        spec=ScheduleSpec(
            times=["06:30"],
            weekdays=[1, 3, 5],
            instance="1",
            close_game=True,
            sleep=False,
            address="127.0.0.1:1719",
        ),
    )
    backend = store.make_backend(tmp_path)

    card = create_schedule_setting_card(od, backend=backend)
    card.resize(480, 50)
    card.show()
    app.processEvents()
    gc.collect()
    app.processEvents()

    assert card.btn.isChecked() is True
    assert "06:30" in card._full_content

    # 拨关 -> 移除 launchd，但记住上次配置
    card.btn.setChecked(False)
    app.processEvents()
    assert store.installed is False
    assert store.remove_calls == 1

    # 重新拨开 -> 按上次记住的时间与星期恢复
    card.btn.setChecked(True)
    app.processEvents()
    assert store.installed is True
    assert store.install_calls == 1
    assert store.spec is not None
    assert store.spec.times == ["06:30"]
    assert store.spec.weekdays == [1, 3, 5]
    assert store.spec.address == "127.0.0.1:1719"

    # 3. 测试完整配置弹窗：修改时间、增删多时间、星期选择、实例校验、试跑、日志与停用
    dlg = create_schedule_setting_dialog(od, ctx=ctx, initial_spec=store.spec, backend=backend)
    dlg.show()
    app.processEvents()

    assert len(dlg._time_rows) == 1
    assert dlg._time_rows[0].time_str() == "06:30"
    assert dlg._time_rows[0].remove_btn.isEnabled() is False

    # 修改第 1 个时间并添加第 2 个时间
    dlg._time_rows[0].time_edit.setTime(QTime(8, 15))
    dlg.add_time_btn.click()
    app.processEvents()
    assert len(dlg._time_rows) == 2
    assert dlg._time_rows[0].remove_btn.isEnabled() is True
    dlg._time_rows[1].time_edit.setTime(QTime(21, 45))

    # 验证最多可添加到上限，再删除回 2 个
    while len(dlg._time_rows) < MAX_SCHEDULE_TIMES:
        dlg.add_time_btn.click()
    assert dlg.add_time_btn.isEnabled() is False
    while len(dlg._time_rows) > 2:
        dlg._time_rows[-1].remove_btn.click()
        app.processEvents()
    assert len(dlg._time_rows) == 2
    assert dlg.add_time_btn.isEnabled() is True

    # 取消所有星期 -> 校验失败，不写入
    for btn in dlg.weekday_buttons.values():
        btn.setChecked(False)
    prev_installs = store.install_calls
    assert dlg.validate() is False
    assert store.install_calls == prev_installs

    # 点击「全选每天」-> 归一为空列表（每天）
    dlg.select_all_days_btn.click()
    app.processEvents()
    assert dlg.weekday_hint_label.text() == "每天执行"

    # 非法实例编号 -> 校验失败
    dlg.instance_edit.setText("abc")
    assert dlg.validate() is False
    assert store.install_calls == prev_installs

    # 合法实例 + 睡眠勾选 + 终端弹窗切换 -> 保存成功并保留原 CLI address
    dlg.instance_edit.setText("2， 1")
    assert dlg.show_terminal_cb.isChecked() is True
    dlg.show_terminal_cb.setChecked(False)
    dlg.close_game_cb.setChecked(True)
    dlg.sleep_cb.setChecked(True)
    assert dlg.validate() is True
    assert store.spec is not None
    assert store.spec.times == ["08:15", "21:45"]
    assert store.spec.weekdays == []
    assert store.spec.instance == "2,1"
    assert store.spec.close_game is True
    assert store.spec.sleep is True
    assert store.spec.show_terminal is False
    assert store.spec.address == "127.0.0.1:1719"

    # 重新勾选默认终端日志，并模拟后台正在运行以验证“打开实时日志”与“停止当前任务”按钮
    dlg.show_terminal_cb.setChecked(True)
    store.active_running = True
    assert dlg.validate() is True
    assert store.spec.show_terminal is True
    assert dlg.stop_run_btn.isEnabled() is True
    assert f"PID {store.active_pid}" in dlg.status_label.text()

    dlg.watch_log_btn.click()
    app.processEvents()
    assert store.watch_calls and store.watch_calls[-1]["target_pid"] == store.active_pid
    assert store.watch_calls[-1]["background"] is False

    dlg.stop_run_btn.click()
    app.processEvents()
    assert store.stop_calls == 1
    assert dlg.stop_run_btn.isEnabled() is False

    # 立即试跑 + 打开日志目录 + 停用任务
    dlg.run_now_btn.click()
    app.processEvents()
    assert store.kickstart_calls == 1

    dlg.open_log_btn.click()
    app.processEvents()
    assert store.opened_dirs == [tmp_path / "logs"]

    dlg.disable_btn.click()
    app.processEvents()
    assert store.installed is False
    assert dlg.disable_btn.isEnabled() is False

    # 刷新主卡片状态应同步变为未启用
    card.refresh_from_system()
    assert card.btn.isChecked() is False

    dlg.close()
    card.close()
    od.close()
    for w in (dlg, card, od):
        w.deleteLater()
    ctx.after_app_shutdown()
    app.processEvents()

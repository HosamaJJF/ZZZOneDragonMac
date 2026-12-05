from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QMessageBox, QVBoxLayout
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    IndeterminateProgressBar,
    ProgressBar,
    PushButton,
    SubtitleLabel,
)

from zzz_mac import __version__
from zzz_mac.config import MacBridgeConfig
from zzz_mac.paths import get_data_dir
from zzz_mac.plugin_sync import PluginSyncResult, sync_playcover_plugin_if_needed
from zzz_mac.upstream import (
    ENV_SKIP_AUTO_UPDATE,
    StartupSyncResult,
    sync_upstream_on_startup,
)

logger = logging.getLogger("zzz_mac.bootstrap")


@dataclass(frozen=True)
class BootstrapOutcome:
    """GUI 启动前环境初始化（首次拉取/自动更新/插件同步）结果。"""

    proceed: bool
    upstream_ready: bool
    sync_result: StartupSyncResult
    plugin_result: PluginSyncResult


class _BootstrapWorker(QThread):
    progress_changed = Signal(float, str)
    completed = Signal(object, object)

    def __init__(self, cfg: MacBridgeConfig, *, skip_auto_update: bool) -> None:
        super().__init__()
        self._cfg = cfg
        self._skip_auto_update = skip_auto_update

    def run(self) -> None:
        self.progress_changed.emit(-1.0, "正在检查 PlayCover 桥接插件...")
        plugin_res = sync_playcover_plugin_if_needed(self._cfg)
        if plugin_res.updated:
            self.progress_changed.emit(-1.0, plugin_res.message)

        first_run = not (self._cfg.upstream_path / "src").is_dir()
        if first_run:
            self.progress_changed.emit(0.02, "首次运行：正在配置绝区零一条龙运行环境...")
        elif not self._skip_auto_update:
            self.progress_changed.emit(-1.0, "正在检查上游代码更新...")

        def on_progress(progress: float, msg: str) -> None:
            if msg:
                self.progress_changed.emit(float(progress), msg)

        sync_res = sync_upstream_on_startup(
            self._cfg.upstream_path,
            skip=self._skip_auto_update and not first_run,
            clone_if_missing=True,
            progress_callback=on_progress,
        )
        self.completed.emit(sync_res, plugin_res)


class StartupBootstrapDialog(QDialog):
    """独立 .app 启动引导窗口：展示首次拉取仓库、自动代码更新与插件同步进度。"""

    def __init__(self, cfg: MacBridgeConfig, *, skip_auto_update: bool) -> None:
        super().__init__(None)
        self._cfg = cfg
        self._skip_auto_update = skip_auto_update
        self._has_local_upstream = (cfg.upstream_path / "src").is_dir()
        self._skipped_by_user = False
        self._sync_result = StartupSyncResult("skipped", False, "未执行")
        self._plugin_result = PluginSyncResult("skipped", False, "未执行")
        self._worker: _BootstrapWorker | None = None

        self.setWindowTitle(f"绝区零 一条龙 (mac-{__version__})")
        self.setFixedSize(480, 195)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 18)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = SubtitleLabel("绝区零 一条龙 · 启动准备", self)
        ver_label = CaptionLabel(f"mac-{__version__}", self)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(ver_label)
        layout.addLayout(header)

        self._status_label = BodyLabel("正在初始化运行环境...", self)
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        self._indeterminate_bar = IndeterminateProgressBar(self)
        self._determinate_bar = ProgressBar(self)
        self._determinate_bar.setRange(0, 100)
        self._determinate_bar.hide()
        layout.addWidget(self._indeterminate_bar)
        layout.addWidget(self._determinate_bar)

        data_hint = CaptionLabel(f"数据目录：{get_data_dir()}", self)
        data_hint.setWordWrap(False)
        layout.addWidget(data_hint)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        self._skip_btn = PushButton("跳过本次更新", self)
        self._skip_btn.setVisible(self._has_local_upstream)
        self._skip_btn.clicked.connect(self._on_skip_clicked)
        btn_row.addWidget(self._skip_btn)
        layout.addLayout(btn_row)

        self._start_worker()

    def _start_worker(self) -> None:
        self._worker = _BootstrapWorker(self._cfg, skip_auto_update=self._skip_auto_update)
        self._worker.progress_changed.connect(self._on_progress)
        self._worker.completed.connect(self._on_completed)
        self._worker.start()

    def _on_progress(self, progress: float, message: str) -> None:
        self._status_label.setText(message)
        if 0.0 <= progress <= 1.0:
            self._indeterminate_bar.hide()
            self._determinate_bar.show()
            self._determinate_bar.setValue(int(round(progress * 100)))
        else:
            self._determinate_bar.hide()
            self._indeterminate_bar.show()

    def _on_skip_clicked(self) -> None:
        self._skipped_by_user = True
        self._sync_result = StartupSyncResult("skipped", False, "用户手动跳过本次启动更新")
        self.accept()

    def _on_completed(self, sync_res: StartupSyncResult, plugin_res: PluginSyncResult) -> None:
        if self._skipped_by_user:
            return
        self._sync_result = sync_res
        self._plugin_result = plugin_res
        self.accept()

    def wait_or_detach_worker(self) -> None:
        worker = self._worker
        if worker is not None and worker.isRunning():
            # 用户手动跳过时不再阻塞主界面，保留线程引用防止 Qt 销毁运行中 QThread 触发 abort
            _DETACHED_WORKERS.append(worker)
            worker.finished.connect(lambda w=worker: _cleanup_detached(w))

    @property
    def outcome(self) -> BootstrapOutcome:
        ready = (self._cfg.upstream_path / "src").is_dir()
        return BootstrapOutcome(
            proceed=ready,
            upstream_ready=ready,
            sync_result=self._sync_result,
            plugin_result=self._plugin_result,
        )


_DETACHED_WORKERS: list[QThread] = []


def _cleanup_detached(worker: QThread) -> None:
    if worker in _DETACHED_WORKERS:
        _DETACHED_WORKERS.remove(worker)


def run_gui_startup_bootstrap(
    cfg: MacBridgeConfig,
    *,
    skip_auto_update: bool = False,
) -> BootstrapOutcome:
    """运行带图形进度提示的启动引导流程；首次克隆失败时弹出中文重试对话框。"""
    has_upstream = (cfg.upstream_path / "src").is_dir()
    env_skip = os.environ.get(ENV_SKIP_AUTO_UPDATE, "").strip().lower() in ("1", "true", "yes")
    if has_upstream and (skip_auto_update or env_skip):
        if env_skip:
            os.environ.pop(ENV_SKIP_AUTO_UPDATE, None)
        plugin_res = sync_playcover_plugin_if_needed(cfg)
        return BootstrapOutcome(
            proceed=True,
            upstream_ready=True,
            sync_result=StartupSyncResult("skipped", False, "已跳过启动自动更新"),
            plugin_result=plugin_res,
        )

    while True:
        dialog = StartupBootstrapDialog(cfg, skip_auto_update=skip_auto_update)
        dialog.exec()
        dialog.wait_or_detach_worker()
        outcome = dialog.outcome
        if outcome.upstream_ready:
            return outcome

        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Critical)
        box.setWindowTitle("环境初始化失败")
        box.setText("首次拉取《绝区零 一条龙》上游代码仓库失败")
        box.setInformativeText(
            f"{outcome.sync_result.message}\n\n"
            f"请检查网络连接或代理设置后点击「重试」。\n"
            f"数据目录：{get_data_dir()}"
        )
        retry_btn = box.addButton("重试", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("退出", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not retry_btn:
            return BootstrapOutcome(
                proceed=False,
                upstream_ready=False,
                sync_result=outcome.sync_result,
                plugin_result=outcome.plugin_result,
            )

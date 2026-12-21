from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from zzz_mac import __version__, cli, paths
from zzz_mac.headless import (
    RunAlreadyInProgressError,
    SingleInstanceLock,
    parse_instance_indices,
)
from zzz_mac.scheduler import (
    ScheduleSpec,
    _parse_launchctl_print,
    build_launchd_plist,
    format_schedule_summary,
    get_launch_agent_status,
    install_launch_agent,
    parse_launchd_plist,
    parse_time_spec,
    parse_times_list,
    parse_weekdays,
    remove_launch_agent,
)


def test_paths_source_mode_and_env_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(paths.ENV_DATA_DIR, raising=False)
    repo = paths.get_source_repo_root()
    assert repo is not None
    assert (repo / "pyproject.toml").is_file()
    assert paths.get_data_dir() == repo
    assert paths.get_self_launch_command("run-onedragon", "-c")[1:] == [
        "-m",
        "zzz_mac",
        "run-onedragon",
        "-c",
    ]

    custom_dir = tmp_path / "custom_data"
    monkeypatch.setenv(paths.ENV_DATA_DIR, str(custom_dir))
    assert paths.get_data_dir() == custom_dir.resolve()
    assert paths.get_default_upstream_dir() == custom_dir.resolve() / "upstream"
    assert paths.get_logs_dir() == custom_dir.resolve() / "logs"


def test_paths_frozen_app_mode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_app = tmp_path / "ZZZOneDragonMac.app"
    fake_exe = fake_app / "Contents" / "MacOS" / "ZZZOneDragonMac"
    fake_fw = fake_app / "Contents" / "Frameworks"
    fake_exe.parent.mkdir(parents=True)
    fake_fw.mkdir(parents=True)
    fake_exe.write_bytes(b"")
    fake_bridge = fake_fw / paths.BRIDGE_DYLIB_NAME
    fake_bridge.write_bytes(b"fake-bridge")
    fake_audio = fake_fw / paths.AUDIO_TAP_DYLIB_NAME
    fake_audio.write_bytes(b"fake-audio")

    monkeypatch.delenv(paths.ENV_DATA_DIR, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert paths.is_frozen_app() is True
    assert paths.get_bundle_app_path() == fake_app
    assert paths.get_source_repo_root() is None
    assert paths.get_data_dir() == Path.home() / "Library" / "Application Support" / paths.APP_NAME
    assert paths.get_logs_dir() == Path.home() / "Library" / "Logs" / paths.APP_NAME
    assert paths.get_bridge_dylib_path() == fake_bridge
    assert paths.get_audio_tap_dylib_path() == fake_audio
    assert paths.get_self_launch_command("run-onedragon", "--close-game") == [
        str(fake_exe),
        "run-onedragon",
        "--close-game",
    ]


def test_plugin_sync_needed_by_sha256(tmp_path: Path) -> None:
    src = tmp_path / "src.dylib"
    dst = tmp_path / "dst.dylib"
    assert paths.is_plugin_sync_needed(src, dst) is False

    src.write_bytes(b"v1")
    assert paths.is_plugin_sync_needed(src, dst) is True

    dst.write_bytes(b"v1")
    assert paths.is_plugin_sync_needed(src, dst) is False

    src.write_bytes(b"v2")
    assert paths.is_plugin_sync_needed(src, dst) is True

    built = paths.get_bridge_dylib_path()
    if built.is_file():
        uid = paths.read_macho_uuid(built)
        assert uid is not None and len(uid) == 36
        assert paths.is_plugin_sync_needed(built, built) is False


def test_schedule_parsing_and_summary() -> None:
    assert parse_time_spec("5:05") == (5, 5)
    assert parse_times_list(["20:30", "05:00，05:00, 12:15"]) == ["05:00", "12:15", "20:30"]
    assert parse_weekdays("周一,3,fri,7") == [0, 1, 3, 5]

    with pytest.raises(ValueError):
        parse_time_spec("25:00")
    with pytest.raises(ValueError):
        parse_times_list([])
    with pytest.raises(ValueError):
        parse_weekdays("funday")

    spec = ScheduleSpec(
        times=["05:00", "20:00"],
        weekdays=[1, 3, 5],
        instance="1,2",
        close_game=True,
        sleep=True,
    )
    summary = format_schedule_summary(spec)
    assert "每周一、三、五" in summary
    assert "05:00 / 20:00" in summary
    assert "实例 1,2" in summary
    assert "结束后关闭游戏" in summary
    assert "结束后睡眠" in summary


def test_launchd_plist_roundtrip_and_file_lifecycle(tmp_path: Path) -> None:
    spec = ScheduleSpec(
        times=["05:00", "20:30"],
        weekdays=[1, 5],
        instance="1,2",
        close_game=True,
        sleep=True,
        address="127.0.0.1:1719",
    )
    plist_data = build_launchd_plist(
        spec,
        working_directory=tmp_path,
        logs_dir=tmp_path / "logs",
    )
    assert plist_data["Label"] == paths.LAUNCH_AGENT_LABEL
    assert plist_data["ProcessType"] == "Interactive"
    assert plist_data["LimitLoadToSessionType"] == "Aqua"
    assert plist_data["RunAtLoad"] is False
    assert len(plist_data["StartCalendarInterval"]) == 4

    parsed = parse_launchd_plist(plist_data)
    assert parsed.times == ["05:00", "20:30"]
    assert parsed.weekdays == [1, 5]
    assert parsed.instance == "1,2"
    assert parsed.close_game is True
    assert parsed.sleep is True
    assert parsed.address == "127.0.0.1:1719"
    assert parsed.show_terminal is True
    assert "--show-terminal" in plist_data["ProgramArguments"]

    # 关闭终端弹窗时应写入 --no-show-terminal 并可往返解析
    silent_plist = build_launchd_plist(
        ScheduleSpec(times=["05:00"], close_game=True, show_terminal=False)
    )
    assert "--no-show-terminal" in silent_plist["ProgramArguments"]
    assert parse_launchd_plist(silent_plist).show_terminal is False

    # 兼容未携带 --show-terminal 参数的历史 plist：默认开启终端日志
    legacy_plist = dict(single_plist := build_launchd_plist(ScheduleSpec(times=["05:00"], close_game=True)))
    legacy_plist["ProgramArguments"] = [
        arg for arg in legacy_plist["ProgramArguments"] if arg not in ("--show-terminal", "--no-show-terminal")
    ]
    assert parse_launchd_plist(legacy_plist).show_terminal is True
    assert single_plist["StartCalendarInterval"] == {"Hour": 5, "Minute": 0}

    # 写入/读取/删除（不触碰真实 launchctl）
    plist_file = tmp_path / "LaunchAgents" / f"{paths.LAUNCH_AGENT_LABEL}.plist"
    written = install_launch_agent(
        spec,
        plist_path=plist_file,
        logs_dir=tmp_path / "logs",
        load=False,
    )
    assert written == plist_file and plist_file.is_file()

    st = get_launch_agent_status(plist_path=plist_file, query_launchctl=False)
    assert st.installed is True
    assert st.spec is not None
    assert st.spec.times == ["05:00", "20:30"]
    assert st.stdout_log.endswith("schedule.stdout.log")

    assert remove_launch_agent(plist_path=plist_file, unload=False) is True
    assert remove_launch_agent(plist_path=plist_file, unload=False) is False


def test_parse_launchctl_print_output() -> None:
    sample = """
gui/501/com.zzzonemac.onedragon = {
    state = waiting
    runs = 12
    last exit code = 0
}
"""
    assert _parse_launchctl_print(sample) == ("waiting", 12, 0)


def test_single_instance_lock_and_instance_parser(tmp_path: Path) -> None:
    assert parse_instance_indices("1, 2,3") == [1, 2, 3]
    assert parse_instance_indices("") == []

    lock_file = tmp_path / "onedragon.lock"
    with SingleInstanceLock(lock_file), pytest.raises(RunAlreadyInProgressError):
        SingleInstanceLock(lock_file).__enter__()
    # 退出后应可重新获取锁
    with SingleInstanceLock(lock_file):
        assert lock_file.read_text(encoding="utf-8").strip().isdigit()


def test_cli_normalize_and_schedule_dry_run(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.normalize_cli_argv([]) == ["launch"]
    assert cli.normalize_cli_argv(["-psn_0_12345"]) == ["launch"]
    assert cli.normalize_cli_argv(["-o", "-c", "-i", "1,2", "--sleep"]) == [
        "run-onedragon",
        "-c",
        "-i",
        "1,2",
        "--sleep",
    ]
    assert cli.normalize_cli_argv(["-c", "--onedragon"]) == ["run-onedragon", "-c"]

    assert cli.main(["-v"]) == 0
    assert f"mac-{__version__}" in capsys.readouterr().out

    rc = cli.main(
        [
            "schedule",
            "set",
            "--time",
            "05:00",
            "--time",
            "20:00",
            "--weekday",
            "周一,周五",
            "--instance",
            "1",
            "--close-game",
            "--sleep",
            "--dry-run",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["Label"] == paths.LAUNCH_AGENT_LABEL
    assert "--close-game" in out["ProgramArguments"]
    assert "--sleep" in out["ProgramArguments"]
    assert "--show-terminal" in out["ProgramArguments"]
    assert len(out["StartCalendarInterval"]) == 4

    rc_silent = cli.main(
        [
            "schedule",
            "set",
            "--time",
            "05:00",
            "--no-show-terminal",
            "--dry-run",
        ]
    )
    assert rc_silent == 0
    out_silent = json.loads(capsys.readouterr().out)
    assert "--no-show-terminal" in out_silent["ProgramArguments"]

from __future__ import annotations

import plistlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

from zzz_mac.paths import (
    get_bridge_dylib_path,
    get_config_dir,
    get_data_dir,
    get_default_upstream_dir,
    get_source_repo_root,
)

SUPPORTED_BUNDLE_IDS: tuple[str, ...] = (
    "com.miHoYo.Nap",
    "com.HoYoverse.Nap",
)

PLAYCOVER_CONTAINER = Path.home() / "Library" / "Containers" / "io.playcover.PlayCover"


def get_project_root() -> Path:
    """返回源码仓库根目录；打包为 .app 运行时回退到可写数据根目录。"""
    return get_source_repo_root() or get_data_dir()


def get_config_path() -> Path:
    """返回 macOS 适配层配置文件路径（独立于 upstream/）。"""
    return get_config_dir() / "mac_bridge.yml"


def playcover_app_path(bundle_id: str) -> Path:
    """返回 PlayCover 中指定 Bundle ID 对应的 .app 路径。"""
    return PLAYCOVER_CONTAINER / "Applications" / f"{bundle_id}.app"


def playcover_settings_plist_path(bundle_id: str) -> Path:
    """返回 PlayCover 中指定 Bundle ID 的应用设置 plist 路径。"""
    return PLAYCOVER_CONTAINER / "App Settings" / f"{bundle_id}.plist"


def read_playcover_settings(bundle_id: str) -> dict[str, Any]:
    """读取 PlayCover 应用设置 plist，文件不存在或不可读时返回空字典。"""
    plist_path = playcover_settings_plist_path(bundle_id)
    try:
        if not plist_path.is_file():
            return {}
        with plist_path.open("rb") as fp:
            data = plistlib.load(fp)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def detect_installed_bundle_id() -> str:
    """自动检测 PlayCover 已安装的绝区零 Bundle ID（优先国服）。"""
    for bundle_id in SUPPORTED_BUNDLE_IDS:
        try:
            if playcover_app_path(bundle_id).is_dir():
                return bundle_id
        except OSError:
            continue
    return SUPPORTED_BUNDLE_IDS[0]


def detect_maatools_address(bundle_id: str) -> str:
    """从 PlayCover 应用设置读取 MaaTools 端口，默认 127.0.0.1:1717。"""
    settings = read_playcover_settings(bundle_id)
    port = settings.get("maaToolsPort")
    if isinstance(port, int) and 1 <= port <= 65535:
        return f"127.0.0.1:{port}"
    return "127.0.0.1:1717"


def playcover_user_plugin_path(bundle_id: str) -> Path:
    """返回 PlayCover UserPlugins 存储目录中已安装的桥接插件路径。"""
    return (
        PLAYCOVER_CONTAINER
        / "PlayTools"
        / "UserPlugins"
        / bundle_id
        / "libZZZPlayCoverBridge.dylib"
    )


def playcover_app_plugin_path(bundle_id: str) -> Path:
    """返回 PlayCover 应用包内 Frameworks/UserPlugins 中的桥接插件路径。"""
    return (
        playcover_app_path(bundle_id)
        / "Frameworks"
        / "UserPlugins"
        / "libZZZPlayCoverBridge.dylib"
    )


def discover_bridge_endpoint_path(bundle_id: str) -> Path:
    """返回游戏容器内插件写入的 endpoint.json 路径。"""
    return (
        Path.home()
        / "Library"
        / "Containers"
        / bundle_id
        / "Data"
        / "Library"
        / "Caches"
        / "ZZZPlayCoverBridge"
        / "endpoint.json"
    )


@dataclass
class MacBridgeConfig:
    """macOS PlayCover 适配层配置。"""

    bundle_id: str = ""
    maatools_address: str = ""
    input_mode: str = "pc"
    gamepad_profile: str = "xbox"
    auto_align_window: bool = True
    target_width: int = 1920
    target_height: int = 1080
    resize_mode: str = "physical"
    lock_aspect: bool = True
    lock_size: bool = False
    enable_global_hotkeys: bool = False
    use_coreml_onnx: bool = False
    upstream_dir: str = ""
    config_path: Path | None = field(default=None, repr=False, compare=False)

    def resolve_defaults(self) -> MacBridgeConfig:
        if not self.bundle_id:
            self.bundle_id = detect_installed_bundle_id()
        if not self.maatools_address:
            self.maatools_address = detect_maatools_address(self.bundle_id)
        if self.input_mode not in ("pc", "hybrid", "touch"):
            self.input_mode = "pc"
        if self.gamepad_profile not in ("xbox", "ds4"):
            self.gamepad_profile = "xbox"
        if self.resize_mode not in ("physical", "logical"):
            self.resize_mode = "physical"
        if not self.upstream_dir:
            self.upstream_dir = str(get_default_upstream_dir())
        return self

    @property
    def upstream_path(self) -> Path:
        return Path(self.upstream_dir).expanduser().resolve()

    @property
    def endpoint_path(self) -> Path:
        return discover_bridge_endpoint_path(self.bundle_id)

    @property
    def dylib_build_path(self) -> Path:
        return get_bridge_dylib_path()

    @classmethod
    def load(cls, path: Path | None = None) -> MacBridgeConfig:
        cfg_path = path or get_config_path()
        raw: dict[str, Any] = {}
        if cfg_path.is_file():
            loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        valid_fields = {
            f for f in cls.__dataclass_fields__ if f in raw and f != "config_path"
        }
        cfg = cls(**{k: raw[k] for k in valid_fields}, config_path=cfg_path)
        return cfg.resolve_defaults()

    def save(self, path: Path | None = None) -> Path:
        cfg_path = path or self.config_path or get_config_path()
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {k: v for k, v in asdict(self).items() if k != "config_path"}
        cfg_path.write_text(
            yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
        return cfg_path

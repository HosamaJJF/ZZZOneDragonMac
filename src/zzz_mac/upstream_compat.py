from __future__ import annotations

import ast
import importlib
import inspect
import json
import logging
import re
import sys
import tomllib
import urllib.request
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from packaging.requirements import Requirement
from packaging.version import InvalidVersion, Version

logger = logging.getLogger("zzz_mac.upstream_compat")

# 运行时冻结态（不含 pyproject.toml）默认忽略的 Windows 专属 / dev-only 导入前缀
DEFAULT_IGNORED_IMPORT_PREFIXES: tuple[str, ...] = (
    "win32api",
    "win32clipboard",
    "win32con",
    "win32gui",
    "win32ui",
    "win32process",
    "winreg",
    "pywintypes",
    "pyuac",
    "vgamepad",
    "soundcard",
    "ctypes.wintypes",
    "matplotlib",
    "polib",
    "colorama",
)

UPSTREAM_GITHUB_REPO = "OneDragon-Anything/ZenlessZoneZero-OneDragon"


def normalize_pkg_name(name: str) -> str:
    """按 PEP 503 规范化 Python 分发包名称。"""
    return re.sub(r"[-_.]+", "-", name).strip().lower()


def is_ignored_import(
    module_name: str,
    import_name: str = "",
    ignored_prefixes: Sequence[str] = DEFAULT_IGNORED_IMPORT_PREFIXES,
) -> bool:
    """判断一条 `(module_name, import_name)` 导入是否命中 macOS 忽略前缀（如 Windows/dev 模块）。"""
    candidates = [module_name]
    if import_name:
        candidates.append(f"{module_name}.{import_name}")
    for candidate in candidates:
        for prefix in ignored_prefixes:
            if candidate == prefix or candidate.startswith(f"{prefix}."):
                return True
    return False


def parse_manifest_imports(manifest: bytes | str) -> set[tuple[str, str]]:
    """通过 AST 静态解析 module_manifest.py 中的导入要求（不执行代码，口径对齐上游）。"""
    tree = ast.parse(manifest)
    imports: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update((alias.name, "") for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level or node.module is None or any(alias.name == "*" for alias in node.names):
                raise ValueError("模块清单不支持相对导入或通配符导入")
            if node.module == "__future__":
                continue
            imports.add((node.module, ""))
            imports.update((node.module, alias.name) for alias in node.names)
    return imports


def check_mac_manifest_compatible(
    local_manifest: bytes,
    target_manifest: bytes,
    *,
    ignored_prefixes: Sequence[str] = DEFAULT_IGNORED_IMPORT_PREFIXES,
) -> bool:
    """macOS 冻结运行时兼容性检查：忽略 Windows/dev 导入，实测其余新增导入能否加载。"""
    if local_manifest == target_manifest:
        return True

    try:
        local_imports = parse_manifest_imports(local_manifest)
        target_imports = parse_manifest_imports(target_manifest)
    except (SyntaxError, UnicodeError, ValueError):
        logger.warning("无法解析模块清单", exc_info=True)
        return False

    from zzz_mac.win32_shims import install_win32_shims

    install_win32_shims()

    added_imports = target_imports - local_imports
    for module_name, import_name in sorted(added_imports):
        if is_ignored_import(module_name, import_name, ignored_prefixes):
            continue
        try:
            module = importlib.import_module(module_name)
            if import_name and not hasattr(module, import_name):
                importlib.import_module(f"{module_name}.{import_name}")
        except Exception:
            dependency = f"{module_name}.{import_name}" if import_name else module_name
            logger.warning("当前 macOS 运行时无法导入上游新增依赖: %s", dependency, exc_info=True)
            return False

    return True


@dataclass(frozen=True)
class DependencyOverride:
    """单个上游依赖在 macOS 端的映射与版本偏离策略。"""

    upstream_package: str
    mac_package: str
    policy: str = "exact"  # exact | at_least | pinned
    min_version: str = ""
    pinned_version: str = ""
    upstream_baseline: str = ""
    reason: str = ""


@dataclass(frozen=True)
class UpstreamSyncPolicy:
    """从 pyproject.toml `[tool.zzz-mac.upstream-sync]` 读取的声明式对齐策略。"""

    upstream_commit: str = ""
    ignore_packages: frozenset[str] = frozenset()
    mac_only_packages: frozenset[str] = frozenset()
    ignore_import_prefixes: tuple[str, ...] = DEFAULT_IGNORED_IMPORT_PREFIXES
    overrides: dict[str, DependencyOverride] = field(default_factory=dict)
    watchlist: tuple[str, ...] = ()


@dataclass(frozen=True)
class CompatFinding:
    """单条兼容性检查结果。"""

    category: str  # dependency | manifest | contract | watchlist
    severity: str  # ok | info | warn | error
    target: str
    message: str
    detail: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "category": self.category,
            "severity": self.severity,
            "target": self.target,
            "message": self.message,
            "detail": self.detail,
        }


@dataclass
class CompatReport:
    """上游启动器与适配层兼容性巡检总报告。"""

    upstream_dir: Path
    upstream_head: str = ""
    findings: list[CompatFinding] = field(default_factory=list)

    @property
    def errors(self) -> list[CompatFinding]:
        return [f for f in self.findings if f.severity == "error"]

    @property
    def warnings(self) -> list[CompatFinding]:
        return [f for f in self.findings if f.severity == "warn"]

    @property
    def infos(self) -> list[CompatFinding]:
        return [f for f in self.findings if f.severity == "info"]

    @property
    def has_errors(self) -> bool:
        return len(self.errors) > 0

    @property
    def has_warnings(self) -> bool:
        return len(self.warnings) > 0

    def exit_code(self, *, strict: bool = False) -> int:
        if self.has_errors:
            return 2
        if strict and self.has_warnings:
            return 2
        return 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "upstream_dir": str(self.upstream_dir),
            "upstream_head": self.upstream_head,
            "summary": {
                "errors": len(self.errors),
                "warnings": len(self.warnings),
                "infos": len(self.infos),
                "total": len(self.findings),
                "compatible": not self.has_errors,
            },
            "findings": [f.to_dict() for f in self.findings],
        }

    def format_text(self, *, verbose: bool = False) -> str:
        lines: list[str] = [
            "=== ZZZOneDragonMac 上游启动器与运行时兼容性检查 ===",
            f"上游目录: {self.upstream_dir} (HEAD={self.upstream_head or 'N/A'})",
            f"检查汇总: errors={len(self.errors)}, warnings={len(self.warnings)}, infos={len(self.infos)}",
        ]
        order = {"error": 0, "warn": 1, "info": 2, "ok": 3}
        for item in sorted(self.findings, key=lambda x: (order.get(x.severity, 9), x.category, x.target)):
            if item.severity == "ok" and not verbose:
                continue
            tag = item.severity.upper()
            suffix = f" ({item.detail})" if item.detail else ""
            lines.append(f"[{tag}] [{item.category}] {item.target}: {item.message}{suffix}")
        if not self.has_errors and not self.has_warnings:
            lines.append("[OK] 当前 macOS 启动器依赖、导入清单与运行时补丁契约均与上游兼容。")
        return "\n".join(lines)


def load_sync_policy(pyproject_path: Path) -> UpstreamSyncPolicy:
    """从本仓库 pyproject.toml 读取 `[tool.zzz-mac.upstream-sync]` 策略。"""
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    raw = data.get("tool", {}).get("zzz-mac", {}).get("upstream-sync", {})
    if not isinstance(raw, dict):
        return UpstreamSyncPolicy()

    ignore_packages = frozenset(normalize_pkg_name(p) for p in raw.get("ignore_packages", []))
    mac_only = frozenset(normalize_pkg_name(p) for p in raw.get("mac_only_packages", []))
    raw_prefixes = raw.get("ignore_import_prefixes")
    prefixes = (
        tuple(str(p) for p in raw_prefixes)
        if isinstance(raw_prefixes, list) and raw_prefixes
        else DEFAULT_IGNORED_IMPORT_PREFIXES
    )
    watchlist = tuple(str(w) for w in raw.get("watchlist", []))

    overrides: dict[str, DependencyOverride] = {}
    raw_overrides = raw.get("overrides", {})
    if isinstance(raw_overrides, dict):
        for up_name, cfg in raw_overrides.items():
            if not isinstance(cfg, dict):
                continue
            norm_up = normalize_pkg_name(up_name)
            mac_pkg = normalize_pkg_name(str(cfg.get("mac_package") or up_name))
            overrides[norm_up] = DependencyOverride(
                upstream_package=norm_up,
                mac_package=mac_pkg,
                policy=str(cfg.get("policy", "exact")).strip().lower(),
                min_version=str(cfg.get("min_version", "")).strip(),
                pinned_version=str(cfg.get("pinned_version", "")).strip(),
                upstream_baseline=str(cfg.get("upstream_baseline", "")).strip(),
                reason=str(cfg.get("reason", "")).strip(),
            )

    return UpstreamSyncPolicy(
        upstream_commit=str(raw.get("upstream_commit", "")).strip(),
        ignore_packages=ignore_packages,
        mac_only_packages=mac_only,
        ignore_import_prefixes=prefixes,
        overrides=overrides,
        watchlist=watchlist,
    )


def _parse_requirements(dep_list: Sequence[str]) -> dict[str, Requirement]:
    result: dict[str, Requirement] = {}
    for item in dep_list:
        req = Requirement(item)
        result[normalize_pkg_name(req.name)] = req
    return result


def _extract_exact_version(req: Requirement) -> Version | None:
    for spec in req.specifier:
        if spec.operator == "==":
            try:
                return Version(spec.version)
            except InvalidVersion:
                return None
    return None


def _parse_version_opt(raw: str) -> Version | None:
    if not raw:
        return None
    try:
        return Version(raw)
    except InvalidVersion:
        return None


def check_dependencies(
    upstream_pyproject: Path,
    mac_pyproject: Path,
    policy: UpstreamSyncPolicy,
) -> list[CompatFinding]:
    """按声明式策略比对上游与 macOS 端的 pyproject.toml 依赖及 Python 版本要求。"""
    findings: list[CompatFinding] = []
    up_data = tomllib.loads(upstream_pyproject.read_text(encoding="utf-8"))
    mac_data = tomllib.loads(mac_pyproject.read_text(encoding="utf-8"))

    up_proj = up_data.get("project", {})
    mac_proj = mac_data.get("project", {})

    up_py = str(up_proj.get("requires-python", "")).strip()
    mac_py = str(mac_proj.get("requires-python", "")).strip()
    if up_py and mac_py and up_py != mac_py:
        findings.append(
            CompatFinding(
                category="dependency",
                severity="error",
                target="requires-python",
                message=f"Python 版本约束与上游不一致：上游 `{up_py}`，本仓库 `{mac_py}`",
            )
        )
    else:
        findings.append(
            CompatFinding(
                category="dependency",
                severity="ok",
                target="requires-python",
                message=f"Python 版本约束一致 ({mac_py})",
            )
        )

    up_deps = _parse_requirements(up_proj.get("dependencies", []))
    mac_deps = _parse_requirements(mac_proj.get("dependencies", []))
    covered_mac_pkgs: set[str] = set(policy.mac_only_packages)

    for up_norm, up_req in sorted(up_deps.items()):
        if up_norm in policy.ignore_packages:
            findings.append(
                CompatFinding(
                    category="dependency",
                    severity="ok",
                    target=up_norm,
                    message=f"按 ignore_packages 策略跳过 ({up_req})",
                )
            )
            continue

        override = policy.overrides.get(up_norm)
        mac_norm = override.mac_package if override is not None else up_norm
        mode = override.policy if override is not None else "exact"
        covered_mac_pkgs.add(mac_norm)

        mac_req = mac_deps.get(mac_norm)
        if mac_req is None:
            findings.append(
                CompatFinding(
                    category="dependency",
                    severity="error",
                    target=up_norm,
                    message=f"上游依赖 `{up_req}` 在本仓库 pyproject.toml 中缺失（期望 `{mac_norm}`）",
                )
            )
            continue

        up_ver = _extract_exact_version(up_req)
        mac_ver = _extract_exact_version(mac_req)

        if mode == "exact":
            if str(up_req.specifier) == str(mac_req.specifier):
                findings.append(
                    CompatFinding(
                        category="dependency",
                        severity="ok",
                        target=mac_norm,
                        message=f"与上游版本一致 ({mac_req})",
                    )
                )
            else:
                findings.append(
                    CompatFinding(
                        category="dependency",
                        severity="error",
                        target=mac_norm,
                        message=(
                            f"版本与上游不一致：上游 `{up_req}`，本仓库 `{mac_req}`"
                            "（若属有意偏离请在 [tool.zzz-mac.upstream-sync.overrides] 备案）"
                        ),
                    )
                )
            continue

        if mode == "at_least":
            assert override is not None
            min_ver = _parse_version_opt(override.min_version)
            base_ver = _parse_version_opt(override.upstream_baseline)
            reason = override.reason

            if min_ver is not None and (mac_ver is None or mac_ver < min_ver):
                findings.append(
                    CompatFinding(
                        category="dependency",
                        severity="error",
                        target=mac_norm,
                        message=f"本仓库 `{mac_req}` 低于策略底线 min_version={min_ver}（防止误回退）",
                        detail=reason,
                    )
                )
                continue

            if up_ver is not None and mac_ver is not None:
                if up_ver.major != mac_ver.major:
                    findings.append(
                        CompatFinding(
                            category="dependency",
                            severity="error",
                            target=mac_norm,
                            message=(
                                f"主版本跨度风险：上游 `{up_req}` 与本仓库 `{mac_req}` 主版本不同，需人工评估兼容"
                            ),
                            detail=reason,
                        )
                    )
                    continue
                if up_ver > mac_ver:
                    findings.append(
                        CompatFinding(
                            category="dependency",
                            severity="error",
                            target=mac_norm,
                            message=(
                                f"上游版本已反超 macOS：上游 `{up_req}` > 本仓库 `{mac_req}`，需评估跟升并复测"
                            ),
                            detail=reason,
                        )
                    )
                    continue
                if base_ver is not None and up_ver > base_ver:
                    findings.append(
                        CompatFinding(
                            category="dependency",
                            severity="info",
                            target=mac_norm,
                            message=(
                                f"上游已从基线 {base_ver} 升至 {up_ver}，仍低于/等于本仓库 {mac_ver}；"
                                "确认无破坏性变更后可更新 upstream_baseline"
                            ),
                            detail=reason,
                        )
                    )
                    continue

            findings.append(
                CompatFinding(
                    category="dependency",
                    severity="ok",
                    target=mac_norm,
                    message=f"已备案 at_least 偏离：上游 `{up_req}` -> 本仓库 `{mac_req}`",
                    detail=reason,
                )
            )
            continue

        if mode == "pinned":
            assert override is not None
            pin_ver = _parse_version_opt(override.pinned_version)
            base_ver = _parse_version_opt(override.upstream_baseline)
            reason = override.reason

            if pin_ver is not None and mac_ver != pin_ver:
                findings.append(
                    CompatFinding(
                        category="dependency",
                        severity="error",
                        target=mac_norm,
                        message=f"本仓库 `{mac_req}` 偏离策略锁定版本 pinned_version={pin_ver}",
                        detail=reason,
                    )
                )
                continue
            if up_ver is not None and base_ver is not None and up_ver != base_ver:
                findings.append(
                    CompatFinding(
                        category="dependency",
                        severity="warn",
                        target=mac_norm,
                        message=(
                            f"上游从基线 {base_ver} 变更为 `{up_req}`，而本仓库锁定在 `{mac_req}`，"
                            "请核对上游是否依赖新版 API 后更新 baseline 或解除锁定"
                        ),
                        detail=reason,
                    )
                )
                continue

            findings.append(
                CompatFinding(
                    category="dependency",
                    severity="ok",
                    target=mac_norm,
                    message=f"已备案 pinned 锁定：上游 `{up_req}` -> 本仓库 `{mac_req}`",
                    detail=reason,
                )
            )
            continue

        findings.append(
            CompatFinding(
                category="dependency",
                severity="error",
                target=mac_norm,
                message=f"未知依赖策略 `{mode}`（仅支持 exact / at_least / pinned）",
            )
        )

    for mac_norm, mac_req in sorted(mac_deps.items()):
        if mac_norm not in covered_mac_pkgs:
            findings.append(
                CompatFinding(
                    category="dependency",
                    severity="info",
                    target=mac_norm,
                    message=(
                        f"本仓库额外声明了 `{mac_req}`（未出现在上游主依赖与 mac_only_packages 中），"
                        "若上游已移除可评估清理，否则可列入 mac_only_packages"
                    ),
                )
            )

    return findings


def _resolve_upstream_manifest_path(upstream_dir: Path) -> Path:
    project_yml = upstream_dir / "config" / "project.yml"
    if project_yml.is_file():
        try:
            import yaml

            data = yaml.safe_load(project_yml.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                rel = data.get("manifest_path")
                if isinstance(rel, str) and rel.strip():
                    candidate = (upstream_dir / rel).resolve()
                    if candidate.is_file():
                        return candidate
        except Exception:
            pass
    return upstream_dir / "deploy" / "module_manifest.py"


def check_manifest_imports(
    upstream_dir: Path,
    policy: UpstreamSyncPolicy,
    *,
    mac_runtime_manifest: Path | None = None,
) -> list[CompatFinding]:
    """检查上游 module_manifest.py 的非忽略导入是否可被当前环境加载，且已列入 macOS 打包清单。"""
    from zzz_mac.win32_shims import install_win32_shims

    install_win32_shims()
    findings: list[CompatFinding] = []
    up_manifest_path = _resolve_upstream_manifest_path(upstream_dir)
    if not up_manifest_path.is_file():
        return [
            CompatFinding(
                category="manifest",
                severity="error",
                target=str(up_manifest_path),
                message="未找到上游模块清单文件 deploy/module_manifest.py",
            )
        ]

    up_imports = parse_manifest_imports(up_manifest_path.read_bytes())
    mac_top_modules: set[str] | None = None
    if mac_runtime_manifest is not None and mac_runtime_manifest.is_file():
        mac_imports = parse_manifest_imports(mac_runtime_manifest.read_bytes())
        mac_top_modules = {m.split(".", 1)[0] for m, _ in mac_imports}

    active_imports = sorted(
        (m, n)
        for m, n in up_imports
        if not is_ignored_import(m, n, policy.ignore_import_prefixes)
    )

    missing_runtime: list[str] = []
    missing_in_mac_manifest: set[str] = set()

    for module_name, import_name in active_imports:
        top = module_name.split(".", 1)[0]
        if mac_top_modules is not None and top not in mac_top_modules:
            missing_in_mac_manifest.add(top)

        try:
            mod = importlib.import_module(module_name)
            if import_name and not hasattr(mod, import_name):
                importlib.import_module(f"{module_name}.{import_name}")
        except Exception as exc:
            dep = f"{module_name}.{import_name}" if import_name else module_name
            missing_runtime.append(f"{dep}: {exc}")

    if missing_runtime:
        for item in missing_runtime:
            findings.append(
                CompatFinding(
                    category="manifest",
                    severity="error",
                    target="runtime-import",
                    message=f"当前 macOS 运行时无法导入上游依赖：{item}",
                )
            )
    else:
        findings.append(
            CompatFinding(
                category="manifest",
                severity="ok",
                target="runtime-import",
                message=f"上游 {len(active_imports)} 条非忽略导入在当前 macOS 环境均加载成功",
            )
        )

    for top in sorted(missing_in_mac_manifest):
        findings.append(
            CompatFinding(
                category="manifest",
                severity="error",
                target=f"runtime_manifest:{top}",
                message=(
                    f"packaging/runtime_manifest.py 缺少顶层模块 `{top}`，"
                    "PyInstaller 打包独立 .app 时可能漏打该依赖"
                ),
            )
        )

    # 校验上游是否新引入了 win32_shims.py 尚未覆盖的 Windows 模块
    known_shims = set(sys.modules.keys())
    win_candidates = {
        m.split(".", 1)[0]
        for m, _ in up_imports
        if m.split(".", 1)[0].startswith(("win32", "pywin", "winreg"))
    }
    for win_mod in sorted(win_candidates):
        if win_mod not in known_shims:
            findings.append(
                CompatFinding(
                    category="manifest",
                    severity="warn",
                    target=f"win32_shims:{win_mod}",
                    message=f"上游新引入 Windows 模块 `{win_mod}`，尚未在 win32_shims.py 中注册内存桩",
                )
            )

    return findings


# 1A 运行时补丁与启动/无头入口依赖的上游符号契约：(模块, 属性路径, 必需关键字参数集合或 None)
_UPSTREAM_CONTRACTS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    ("one_dragon.envs.runtime_compatibility", "load_runtime_manifest", ()),
    ("one_dragon.envs.runtime_compatibility", "check_manifest_compatible", ()),
    ("one_dragon.envs.git_service", "GitService.fetch_latest_code", ("progress_callback",)),
    ("one_dragon.envs.git_service", "GitSyncStatus.SUCCESS", ()),
    ("one_dragon.envs.git_service", "GitSyncStatus.UP_TO_DATE", ()),
    ("one_dragon.envs.git_service", "GitSyncStatus.RUNTIME_INCOMPATIBLE", ()),
    ("one_dragon.envs.update_service", "UpdateService.get_launcher_version_info", ()),
    ("one_dragon.envs.update_service", "UpdateService.is_launcher_update_available", ()),
    ("one_dragon.envs.update_service", "UpdateService.detect_installed_launcher_type", ()),
    ("one_dragon.envs.update_service", "UpdateService.is_launcher_installed", ()),
    ("one_dragon.envs.update_service", "UpdateService.apply_staged_launcher_update", ()),
    ("one_dragon.utils.app_utils", "start_one_dragon", ()),
    ("one_dragon.utils.app_utils", "get_exe_version", ()),
    ("one_dragon.utils.app_utils", "get_launcher_version", ()),
    ("one_dragon.utils.cmd_utils", "run_command", ()),
    ("one_dragon.utils.cmd_utils", "sleep_sys", ()),
    ("one_dragon.utils.cmd_utils", "shutdown_sys", ()),
    ("one_dragon.utils.cmd_utils", "cancel_shutdown_sys", ()),
    ("one_dragon.utils.cmd_utils", "hibernate_sys", ()),
    ("one_dragon.utils.i18_utils", "detect_language", ()),
    ("one_dragon.base.controller.pc_clipboard", "PcClipboard.copy_string", ()),
    ("one_dragon.base.controller.pc_clipboard", "PcClipboard.empty_clipboard", ()),
    ("one_dragon.base.controller.pc_clipboard", "PcClipboard.paste_text", ()),
    ("one_dragon.base.controller.pc_button.pc_button_listener", "PcButtonListener.start", ()),
    ("one_dragon.base.controller.pc_button.pc_button_utils", "is_vgamepad_installed", ()),
    ("one_dragon.base.operation.operation", "Operation.execute", ()),
    ("one_dragon.base.operation.operation", "Operation.after_operation_done", ()),
    ("one_dragon.base.operation.operation_node", "OperationNode", ()),
    ("one_dragon.base.operation.one_dragon_finalizer", "AfterDoneRequest", ()),
    ("one_dragon.base.operation.one_dragon_finalizer", "execute_after_done", ()),
    (
        "one_dragon.base.operation.application.application_run_context",
        "ApplicationRunContextStateEventEnum.PAUSE",
        (),
    ),
    (
        "one_dragon.base.operation.application.application_run_context",
        "ApplicationRunContextStateEventEnum.RESUME",
        (),
    ),
    (
        "one_dragon.base.operation.application.application_run_context",
        "ApplicationRunContextStateEventEnum.STOP",
        (),
    ),
    (
        "one_dragon.base.operation.application.application_run_context",
        "ApplicationRunContextStateEventEnum.FINISHED",
        (),
    ),
    ("one_dragon.yolo.onnx_model_loader", "OnnxModelLoader.load_model", ()),
    ("onnxocr.inference_engine", "build_providers", ()),
    ("zzz_od.context.zzz_context", "ZContext.init_controller", ()),
    ("zzz_od.context.zzz_context", "ZContext._get_win_title", ()),
    ("zzz_od.controller.zzz_pc_controller", "ZPcController.click", ()),
    ("zzz_od.controller.zzz_pc_controller", "ZPcController.drag_to", ()),
    ("zzz_od.controller.zzz_pc_controller", "ZPcController.scroll", ()),
    ("zzz_od.controller.zzz_pc_controller", "ZPcController.move_mouse_relative", ()),
    ("zzz_od.operation.enter_game.open_game", "OpenGame.open_game", ()),
    ("zzz_od.operation.enter_game.open_game", "OpenGame.wait_game", ()),
    ("zzz_od.operation.enter_game.auto_hdr", "DisableAutoHDR.disable_auto_hdr", ()),
    ("zzz_od.operation.enter_game.auto_hdr", "EnableAutoHDR.enable_auto_hdr", ()),
    ("zzz_od.auto_battle.auto_battle_dodge_context", "AudioRecorder._record_device_loop", ()),
    ("one_dragon_qt.overlay.utils.win32_utils", "is_windows_build_supported", ()),
    ("one_dragon_qt.overlay.utils.win32_utils", "is_key_pressed", ()),
    ("one_dragon_qt.overlay.utils.win32_utils", "is_ctrl_pressed", ()),
    ("one_dragon_qt.view.one_dragon.one_dragon_run_interface", "OneDragonRunInterface.get_widget_at_top", ()),
    ("one_dragon_qt.view.one_dragon.one_dragon_run_interface", "OneDragonRunInterface.on_interface_shown", ()),
    ("one_dragon_qt.view.resource_management_interface", "ResourceManagementInterface.get_content_widget", ()),
    ("one_dragon_qt.view.setting.setting_custom_interface", "SettingCustomInterface._on_banner_select_clicked", ()),
    ("zzz_od.gui.view.setting.setting_game_interface", "SettingGameInterface.get_content_widget", ()),
    ("zzz_od.gui.app", "AppWindow", ()),
    ("zzz_od.gui.app", "CtxInitRunner", ()),
    ("zzz_od.gui.app", "_init_error", ()),
)


def check_patch_contracts(upstream_dir: Path) -> list[CompatFinding]:
    """核验 1A 猴补丁挂钩的上游类、方法、关键签名及基础运行时能力是否兼容。"""
    from zzz_mac.patches import attach_upstream_path
    from zzz_mac.win32_shims import install_win32_shims

    findings: list[CompatFinding] = []
    install_win32_shims()
    attach_upstream_path(upstream_dir)

    from one_dragon.utils import os_utils

    os_utils.set_work_dir(upstream_dir)

    passed = 0
    for mod_name, attr_path, required_params in _UPSTREAM_CONTRACTS:
        target = f"{mod_name}:{attr_path}"
        try:
            obj: Any = importlib.import_module(mod_name)
            for part in attr_path.split("."):
                obj = getattr(obj, part)
        except Exception as exc:
            findings.append(
                CompatFinding(
                    category="contract",
                    severity="error",
                    target=target,
                    message=f"上游符号缺失或导入失败：{exc}",
                )
            )
            continue

        if attr_path == "_init_error" and obj is not None:
            findings.append(
                CompatFinding(
                    category="contract",
                    severity="error",
                    target=target,
                    message=f"上游 GUI 模块导入异常 (_init_error): {obj}",
                )
            )
            continue

        if required_params:
            try:
                sig = inspect.signature(obj)
                missing = [p for p in required_params if p not in sig.parameters]
                if missing:
                    findings.append(
                        CompatFinding(
                            category="contract",
                            severity="error",
                            target=target,
                            message=f"上游方法签名变更，缺少预期参数：{', '.join(missing)}",
                            detail=str(sig),
                        )
                    )
                    continue
            except (TypeError, ValueError):
                pass

        passed += 1

    # 额外核验 operation_node 装饰器元信息与核心新增库行为（cryptography + onnxruntime）
    try:
        from zzz_od.operation.enter_game import open_game

        for method_name in ("open_game", "wait_game"):
            fn = getattr(open_game.OpenGame, method_name)
            if getattr(fn, "operation_node_annotation", None) is None:
                findings.append(
                    CompatFinding(
                        category="contract",
                        severity="error",
                        target=f"OpenGame.{method_name}",
                        message="缺少 operation_node_annotation，_replace_operation_node 替换将失效",
                    )
                )
    except Exception as exc:
        findings.append(
            CompatFinding(
                category="contract",
                severity="error",
                target="OpenGame.operation_node",
                message=f"检查 OpenGame 节点注解失败：{exc}",
            )
        )

    try:
        import onnxruntime as ort

        providers = ort.get_available_providers()
        opts = ort.SessionOptions()
        opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
        findings.append(
            CompatFinding(
                category="contract",
                severity="ok",
                target="onnxruntime-runtime",
                message=f"ONNX Runtime {ort.__version__} 可用 (providers={providers})",
            )
        )
    except Exception as exc:
        findings.append(
            CompatFinding(
                category="contract",
                severity="error",
                target="onnxruntime-runtime",
                message=f"ONNX Runtime 基础检查失败：{exc}",
            )
        )

    try:
        from one_dragon.mys import mys_signing

        enc = mys_signing.rsa_encrypt("smoke")
        if not enc:
            raise RuntimeError("rsa_encrypt 返回空串")
        findings.append(
            CompatFinding(
                category="contract",
                severity="ok",
                target="mys_signing",
                message="米游社 cryptography RSA 签名冒烟通过",
            )
        )
    except Exception as exc:
        findings.append(
            CompatFinding(
                category="contract",
                severity="error",
                target="mys_signing",
                message=f"上游米游社加密模块冒烟失败：{exc}",
            )
        )

    findings.append(
        CompatFinding(
            category="contract",
            severity="ok",
            target="patch-contracts",
            message=f"已核验 {passed}/{len(_UPSTREAM_CONTRACTS)} 项 1A 猴补丁与启动器契约",
        )
    )
    return findings


def _match_watchlist(file_path: str, watchlist: Sequence[str]) -> bool:
    for entry in watchlist:
        if entry.endswith("/"):
            if file_path.startswith(entry):
                return True
        elif file_path == entry:
            return True
    return False


def _diff_files_via_pygit2(upstream_dir: Path, base_commit: str) -> tuple[str, list[str] | None]:
    import pygit2

    repo = pygit2.Repository(str(upstream_dir))
    head_commit = repo.head.peel(pygit2.Commit)
    head_hex = str(head_commit.id)
    if head_hex.startswith(base_commit) or base_commit.startswith(head_hex):
        return head_hex, []
    try:
        base_obj = repo.revparse_single(base_commit)
        base_tree = base_obj.peel(pygit2.Tree)
        diff = repo.diff(base_tree, head_commit.tree)
        changed = sorted(
            {
                delta.new_file.path or delta.old_file.path
                for delta in diff.deltas
                if (delta.new_file.path or delta.old_file.path)
            }
        )
        return head_hex, changed
    except Exception:
        return head_hex, None


def _diff_files_via_github_api(base_commit: str, head_commit: str) -> list[str] | None:
    url = f"https://api.github.com/repos/{UPSTREAM_GITHUB_REPO}/compare/{base_commit}...{head_commit}"
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ZZZOneDragonMac-UpstreamCompat",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return sorted(
            str(item["filename"])
            for item in data.get("files", [])
            if isinstance(item, dict) and item.get("filename")
        )
    except Exception:
        return None


def check_watchlist_changes(
    upstream_dir: Path,
    policy: UpstreamSyncPolicy,
    *,
    allow_network: bool = False,
) -> tuple[str, list[CompatFinding]]:
    """检查自 upstream_commit 基线以来上游是否触及启动器或补丁敏感文件。"""
    findings: list[CompatFinding] = []
    head_hex = ""
    changed_files: list[str] | None = None

    if (upstream_dir / ".git").exists():
        try:
            head_hex, changed_files = _diff_files_via_pygit2(
                upstream_dir,
                policy.upstream_commit,
            )
        except Exception:
            head_hex = ""
            changed_files = None

    if not policy.upstream_commit:
        return head_hex, findings

    if changed_files is None and allow_network and head_hex:
        changed_files = _diff_files_via_github_api(policy.upstream_commit, head_hex)

    if changed_files is None:
        findings.append(
            CompatFinding(
                category="watchlist",
                severity="info",
                target="git-diff",
                message=(
                    f"本地上游为浅克隆且未包含基线提交 {policy.upstream_commit[:7]}，"
                    "跳过历史文件 diff（仍已完成全量依赖、导入与补丁契约校验；加 --allow-network 可联网比对）"
                ),
            )
        )
        return head_hex, findings

    matched = [f for f in changed_files if _match_watchlist(f, policy.watchlist)]
    if matched:
        findings.append(
            CompatFinding(
                category="watchlist",
                severity="warn",
                target="watchlist",
                message=(
                    f"自基线 {policy.upstream_commit[:7]} 到 {head_hex[:7]} 共有 "
                    f"{len(matched)} 个敏感文件发生变更，建议人工复核后更新 upstream_commit"
                ),
                detail=", ".join(matched),
            )
        )
    else:
        findings.append(
            CompatFinding(
                category="watchlist",
                severity="ok",
                target="watchlist",
                message=f"自基线 {policy.upstream_commit[:7]} 以来未命中敏感文件清单",
            )
        )
    return head_hex, findings


def run_upstream_compatibility_check(
    upstream_dir: Path,
    *,
    repo_root: Path | None = None,
    skip_contracts: bool = False,
    allow_network: bool = False,
) -> CompatReport:
    """运行完整的上游启动器与 macOS 适配层兼容性巡检。"""
    from zzz_mac.paths import get_source_repo_root

    resolved_upstream = Path(upstream_dir).resolve()
    resolved_root = (repo_root or get_source_repo_root())
    if resolved_root is None:
        raise FileNotFoundError("未找到 ZZZOneDragonMac 仓库根目录（缺少 pyproject.toml）")
    resolved_root = resolved_root.resolve()

    mac_pyproject = resolved_root / "pyproject.toml"
    up_pyproject = resolved_upstream / "pyproject.toml"
    mac_manifest = resolved_root / "packaging" / "runtime_manifest.py"

    policy = load_sync_policy(mac_pyproject)
    report = CompatReport(upstream_dir=resolved_upstream)

    if not up_pyproject.is_file():
        report.findings.append(
            CompatFinding(
                category="dependency",
                severity="error",
                target=str(up_pyproject),
                message="未找到上游 pyproject.toml，请先同步上游仓库",
            )
        )
        return report

    report.findings.extend(check_dependencies(up_pyproject, mac_pyproject, policy))
    report.findings.extend(
        check_manifest_imports(
            resolved_upstream,
            policy,
            mac_runtime_manifest=mac_manifest if mac_manifest.is_file() else None,
        )
    )
    if not skip_contracts:
        report.findings.extend(check_patch_contracts(resolved_upstream))

    head_hex, watch_findings = check_watchlist_changes(
        resolved_upstream,
        policy,
        allow_network=allow_network,
    )
    report.upstream_head = head_hex[:7] if head_hex else ""
    report.findings.extend(watch_findings)
    return report

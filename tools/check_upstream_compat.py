#!/usr/bin/env python3
"""上游启动器、依赖策略与 1A 运行时补丁契约兼容性检查脚本（供本地与 GitHub Actions 调用）。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zzz_mac.paths import APP_NAME  # noqa: E402
from zzz_mac.upstream_compat import run_upstream_compatibility_check  # noqa: E402


def _resolve_upstream_dir(explicit: str) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    candidates = (
        REPO_ROOT / "upstream",
        Path.home() / "Library" / "Application Support" / APP_NAME / "upstream",
    )
    for candidate in candidates:
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return candidates[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="检查 ZZZOneDragonMac 与上游 ZenlessZoneZero-OneDragon 的依赖、导入和补丁契约兼容性"
    )
    parser.add_argument("--upstream-dir", default="", help="上游仓库目录（默认自动探测）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式报告")
    parser.add_argument("--verbose", action="store_true", help="输出包含所有通过项的详细报告")
    parser.add_argument("--strict", action="store_true", help="将告警（warn）也视为不兼容")
    parser.add_argument("--skip-contracts", action="store_true", help="跳过上游源码补丁契约检查")
    parser.add_argument("--allow-network", action="store_true", help="浅克隆时允许查询 GitHub Compare API")
    parser.add_argument("--report-file", default="", help="可选：将文本报告同时写入指定文件路径")
    args = parser.parse_args(argv)

    upstream_dir = _resolve_upstream_dir(args.upstream_dir)
    report = run_upstream_compatibility_check(
        upstream_dir,
        repo_root=REPO_ROOT,
        skip_contracts=bool(args.skip_contracts),
        allow_network=bool(args.allow_network),
    )

    text_out = report.format_text(verbose=bool(args.verbose))
    if args.report_file:
        out_path = Path(args.report_file)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text_out + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(text_out)

    return report.exit_code(strict=bool(args.strict))


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import pytest

from zzz_mac.cli import _inspect_macho_platform, _parse_vtool_platform
from zzz_mac.config import get_project_root


def test_parse_vtool_platform_extracts_platform_name() -> None:
    sample_ios = """
build/libZZZPlayCoverBridge.dylib:
Load command 10
      cmd LC_BUILD_VERSION
  cmdsize 32
 platform IOS
    minos 15.0
      sdk 27.2
"""
    sample_catalyst = """
build/libZZZPlayCoverBridge.dylib:
Load command 24
      cmd LC_BUILD_VERSION
  cmdsize 24
 platform MACCATALYST
    minos 15.0
      sdk 18.0
"""
    assert _parse_vtool_platform(sample_ios) == "IOS"
    assert _parse_vtool_platform(sample_catalyst) == "MACCATALYST"
    assert _parse_vtool_platform("") is None


def test_built_plugin_is_maccatalyst() -> None:
    dylib = get_project_root() / "build" / "libZZZPlayCoverBridge.dylib"
    if not dylib.is_file():
        pytest.skip("build/libZZZPlayCoverBridge.dylib 尚未构建")
    assert _inspect_macho_platform(dylib) == "MACCATALYST"

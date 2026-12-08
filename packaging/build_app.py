from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from zzz_mac import __version__  # noqa: E402
from zzz_mac.paths import APP_NAME as DATA_APP_NAME  # noqa: E402
from zzz_mac.paths import AUDIO_TAP_DYLIB_NAME, BRIDGE_DYLIB_NAME  # noqa: E402
from zzz_mac.plugin_sync import inspect_macho_platform  # noqa: E402

APP_NAME = "ZZZOneDragonMac.app"
DIST_DIR = REPO_ROOT / "dist"
BUILD_DIR = REPO_ROOT / "build"
WORK_DIR = BUILD_DIR / "pyinstaller"
SPEC_PATH = REPO_ROOT / "packaging" / "ZZZOneDragonMac.spec"
ICON_ICNS_PATH = BUILD_DIR / "ZZZOneDragonMac.icns"


def _run(cmd: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(cwd or REPO_ROOT), env=env, check=True)


def build_native_libraries(*, run_tests: bool = True) -> None:
    """构建 libZZZPlayCoverBridge.dylib (MACCATALYST) 与 libZZZAudioTap.dylib (arm64)。"""
    cmake = shutil.which("cmake") or "/opt/homebrew/bin/cmake"
    ctest = shutil.which("ctest") or "/opt/homebrew/bin/ctest"
    _run([cmake, "-S", str(REPO_ROOT), "-B", str(BUILD_DIR), "-G", "Ninja", "-DCMAKE_BUILD_TYPE=RelWithDebInfo"])
    _run([cmake, "--build", str(BUILD_DIR)])
    if run_tests:
        _run([ctest, "--test-dir", str(BUILD_DIR), "--output-on-failure"])

    bridge = BUILD_DIR / BRIDGE_DYLIB_NAME
    audio = BUILD_DIR / AUDIO_TAP_DYLIB_NAME
    if not bridge.is_file() or not audio.is_file():
        raise FileNotFoundError(f"缺少原生构建产物: bridge={bridge.is_file()}, audio={audio.is_file()}")
    plat = inspect_macho_platform(bridge)
    if plat and plat != "MACCATALYST":
        raise RuntimeError(f"{bridge} Mach-O 平台为 {plat}，期望 MACCATALYST")


def generate_icns(source_icon: Path, output_icns: Path) -> Path | None:
    """将上游 logo.ico 转为标准多分辨率 macOS .icns 图标。"""
    if not source_icon.is_file():
        print(f"[WARN] 未找到图标源文件 {source_icon}，跳过 .icns 生成")
        return None

    from PIL import Image

    output_icns.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(source_icon) as img:
        base = img.convert("RGBA")
        # 放大到 1024×1024 以便 Pillow ICNS 编码器生成完整高分图元
        if base.size != (1024, 1024):
            base = base.resize((1024, 1024), Image.Resampling.LANCZOS)
        base.save(
            output_icns,
            format="ICNS",
            sizes=[
                (16, 16),
                (32, 32),
                (64, 64),
                (128, 128),
                (256, 256),
                (512, 512),
                (1024, 1024),
            ],
        )
    print(f"已生成应用图标: {output_icns} ({output_icns.stat().st_size} bytes)")
    return output_icns


def build_pyinstaller_app() -> Path:
    """调用 PyInstaller 构建 dist/ZZZOneDragonMac.app。"""
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env.setdefault("PYINSTALLER_CONFIG_DIR", str(BUILD_DIR / "pyinstaller_cache"))
    xcode_bin = Path(
        "/Applications/Xcode.app/Contents/Developer/Toolchains/XcodeDefault.xctoolchain/usr/bin"
    )
    if xcode_bin.is_dir():
        env["PATH"] = f"{xcode_bin}:{env.get('PATH', '')}"
    _run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(DIST_DIR),
            "--workpath",
            str(WORK_DIR),
            str(SPEC_PATH),
        ],
        env=env,
    )
    app_path = DIST_DIR / APP_NAME
    if not app_path.is_dir():
        raise RuntimeError(f"PyInstaller 未生成预期应用包: {app_path}")
    return app_path


def _parse_openssl_version(dylib_path: Path) -> tuple[int, int, int]:
    """从 libcrypto.3.dylib 二进制中解析 OpenSSL 3.x 版本号。"""
    try:
        data = dylib_path.read_bytes()
    except OSError:
        return (0, 0, 0)
    matches = re.findall(rb"OpenSSL (3)\.(\d+)\.(\d+)", data)
    if not matches:
        return (0, 0, 0)
    return max((int(a), int(b), int(c)) for a, b, c in matches)


def unify_openssl_dylibs(app_path: Path) -> None:
    """统一 .app 内所有 OpenSSL 3.x (libcrypto.3 / libssl.3) 副本到最高 ABI 兼容版本。

    macOS dyld 按 `@rpath/libcrypto.3.dylib` 去重加载：若 pygit2 先加载旧版 OpenSSL 3.5.4，
    随后 cv2 加载依赖 `_CRYPTO_calloc` 的 OpenSSL 3.6.0 `libssl.3.dylib` 会报符号缺失。
    统一到同主版本最高 OpenSSL 3.x 后，Python _ssl / pygit2 / cv2 无论加载顺序均可共存。
    """
    crypto_files = [
        p
        for p in app_path.rglob("libcrypto.3.dylib")
        if p.is_file() and not p.is_symlink()
    ]
    if len(crypto_files) <= 1:
        return

    ranked = sorted(
        ((_parse_openssl_version(p), p) for p in crypto_files),
        key=lambda item: item[0],
        reverse=True,
    )
    best_ver, best_crypto = ranked[0]
    best_ssl = best_crypto.with_name("libssl.3.dylib")
    if best_ver == (0, 0, 0) or not best_ssl.is_file():
        return

    replaced = 0
    for target in crypto_files:
        if target.resolve() != best_crypto.resolve():
            shutil.copy2(best_crypto, target)
            replaced += 1
    for target in app_path.rglob("libssl.3.dylib"):
        if target.is_file() and not target.is_symlink() and target.resolve() != best_ssl.resolve():
            shutil.copy2(best_ssl, target)
            replaced += 1

    if replaced:
        ver_str = ".".join(str(v) for v in best_ver)
        print(f"已统一 OpenSSL 3.x 动态库至 {ver_str}（更新 {replaced} 个旧副本）")


def embed_native_libraries_and_sign(app_path: Path, identity: str = "-") -> None:
    """将两个原生 dylib 嵌入 .app、统一 OpenSSL 3.x 并完成去隔离与签名校验。

    - libZZZAudioTap.dylib (macOS arm64) 放入 Contents/Frameworks/
    - libZZZPlayCoverBridge.dylib (MACCATALYST，用于安装到 PlayCover) 放入 Contents/Resources/，
      避免 macOS 主包 Contents/Frameworks/ 混入 Catalyst Mach-O 引起 codesign --deep 告警。
    """
    unify_openssl_dylibs(app_path)

    audio_dst = app_path / "Contents" / "Frameworks" / AUDIO_TAP_DYLIB_NAME
    bridge_dst = app_path / "Contents" / "Resources" / BRIDGE_DYLIB_NAME
    audio_dst.parent.mkdir(parents=True, exist_ok=True)
    bridge_dst.parent.mkdir(parents=True, exist_ok=True)

    shutil.copy2(BUILD_DIR / AUDIO_TAP_DYLIB_NAME, audio_dst)
    shutil.copy2(BUILD_DIR / BRIDGE_DYLIB_NAME, bridge_dst)

    subprocess.run(
        ["/usr/bin/xattr", "-cr", str(app_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )

    # 先单独签名嵌入的原生动态库，再对整个 .app 签名
    _run(["/usr/bin/codesign", "--force", "--sign", identity, str(audio_dst)])
    _run(["/usr/bin/codesign", "--force", "--sign", identity, str(bridge_dst)])
    _run(["/usr/bin/codesign", "--force", "--deep", "--sign", identity, str(app_path)])
    _run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "--verbose=2", str(app_path)])


def _resolve_upstream_dir() -> Path | None:
    """优先使用仓库内 upstream/，若不存在则回退到 ~/Library/Application Support 下的 upstream/。"""
    candidates = (
        REPO_ROOT / "upstream",
        Path.home() / "Library" / "Application Support" / DATA_APP_NAME / "upstream",
    )
    for candidate in candidates:
        if (candidate / "src").is_dir():
            return candidate
    return None


def smoke_test_app(app_path: Path) -> None:
    """对真实打包的 ZZZOneDragonMac.app 执行版本、doctor 路径与离屏 GUI 冒烟验证。"""
    exe = app_path / "Contents" / "MacOS" / "ZZZOneDragonMac"
    if not exe.is_file():
        raise RuntimeError(f"未找到 .app 主可执行文件: {exe}")

    manifest_in_app = app_path / "Contents" / "Frameworks" / "module_manifest.py"
    if not manifest_in_app.is_file():
        raise RuntimeError(f"应用包内缺少运行时基准清单: {manifest_in_app}")
    print(f"[SMOKE OK] 包内运行时清单就绪: {manifest_in_app}")

    ver = subprocess.run([str(exe), "-v"], capture_output=True, text=True, check=True)
    expected_ver = f"ZZZOneDragonMac mac-{__version__}"
    if expected_ver not in ver.stdout:
        raise RuntimeError(f"版本输出异常: {ver.stdout!r}")
    print(f"[SMOKE OK] -v -> {ver.stdout.strip()}")

    with tempfile.TemporaryDirectory(prefix="zzz_app_smoke_") as tmp:
        data_dir = Path(tmp) / "data"
        data_dir.mkdir(parents=True)
        local_upstream = _resolve_upstream_dir()
        if local_upstream is not None:
            os.symlink(local_upstream, data_dir / "upstream")

        env = os.environ.copy()
        env["ZZZ_MAC_DATA_DIR"] = str(data_dir)
        env["QT_QPA_PLATFORM"] = "offscreen"

        doc = subprocess.run([str(exe), "doctor"], capture_output=True, text=True, env=env, check=True)
        if "mode=app" not in doc.stdout or "CoreAudio Process Tap 就绪" not in doc.stdout:
            raise RuntimeError(f"doctor 输出未达预期:\n{doc.stdout}\n{doc.stderr}")
        if str(app_path / "Contents" / "Resources" / BRIDGE_DYLIB_NAME) not in doc.stdout:
            raise RuntimeError(f"doctor 未定位包内桥接插件:\n{doc.stdout}")
        print("[SMOKE OK] doctor 识别为 mode=app 且包内双 dylib 就绪")

        if local_upstream is not None:
            gui_env = env.copy()
            gui_env["ZZZ_MAC_GUI_SMOKE_EXIT"] = "1"
            gui = subprocess.run(
                [str(exe), "launch", "--no-auto-update"],
                capture_output=True,
                text=True,
                env=gui_env,
                timeout=60,
                check=False,
            )
            if gui.returncode != 0:
                raise RuntimeError(
                    f"离屏 GUI 启动冒烟失败 (exit={gui.returncode}):\nSTDOUT:\n{gui.stdout}\nSTDERR:\n{gui.stderr}"
                )
            print("[SMOKE OK] 离屏启动完整上游 PySide6 AppWindow 成功")


def export_standalone_playcover_plugin(app_path: Path) -> Path:
    """将包内已签名转换好的 PlayCover 插件单独导出到 dist/，便于手动导入与附带发布。"""
    src_plugin = app_path / "Contents" / "Resources" / BRIDGE_DYLIB_NAME
    if not src_plugin.is_file():
        raise FileNotFoundError(f"应用包内缺少 PlayCover 插件: {src_plugin}")
    dst_plugin = DIST_DIR / BRIDGE_DYLIB_NAME
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    if dst_plugin.exists():
        dst_plugin.unlink()
    _run(["/usr/bin/ditto", str(src_plugin), str(dst_plugin)])
    return dst_plugin


def build_dmg(app_path: Path) -> Path:
    """将 dist/ZZZOneDragonMac.app 与 PlayCover 插件一并封装为标准 macOS DMG。"""
    dmg_path = DIST_DIR / f"ZZZOneDragonMac-mac-{__version__}-arm64.dmg"
    if dmg_path.exists():
        dmg_path.unlink()

    plugin_src = app_path / "Contents" / "Resources" / BRIDGE_DYLIB_NAME
    if not plugin_src.is_file():
        raise FileNotFoundError(f"应用包内缺少 PlayCover 插件: {plugin_src}")

    with tempfile.TemporaryDirectory(prefix="zzz_dmg_stage_") as tmp:
        stage = Path(tmp) / "stage"
        stage.mkdir()
        # 使用 ditto 保留符号链接与代码签名元数据
        _run(["/usr/bin/ditto", str(app_path), str(stage / APP_NAME)])
        _run(["/usr/bin/ditto", str(plugin_src), str(stage / BRIDGE_DYLIB_NAME)])
        os.symlink("/Applications", stage / "Applications")
        _run(
            [
                "/usr/bin/hdiutil",
                "create",
                "-volname",
                f"绝区零 一条龙 mac-{__version__}",
                "-srcfolder",
                str(stage),
                "-ov",
                "-format",
                "UDZO",
                str(dmg_path),
            ]
        )
    print(f"已生成 DMG 安装镜像: {dmg_path}（含 {APP_NAME} 与 {BRIDGE_DYLIB_NAME}）")
    return dmg_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="构建开箱即用的 ZZZOneDragonMac.app 与可选 DMG")
    parser.add_argument("--skip-cmake", action="store_true", help="跳过 CMake 原生 dylib 编译")
    parser.add_argument("--skip-pyinstaller", action="store_true", help="复用已有 dist/ZZZOneDragonMac.app，仅重新嵌入/签名/冒烟")
    parser.add_argument("--skip-smoke", action="store_true", help="跳过打包后冒烟测试")
    parser.add_argument("--dmg", action="store_true", help="额外生成 .dmg 安装镜像")
    parser.add_argument("--dmg-only", action="store_true", help="仅从已构建好的 dist/ZZZOneDragonMac.app 生成 .dmg")
    parser.add_argument("--sign-identity", default="-", help="codesign 签名身份（默认 ad-hoc `-`）")
    args = parser.parse_args(argv)

    if args.dmg_only:
        app_path = DIST_DIR / APP_NAME
        if not app_path.is_dir():
            raise FileNotFoundError(f"未找到已构建的应用包: {app_path}")
        export_standalone_playcover_plugin(app_path)
        build_dmg(app_path)
        return 0

    if not args.skip_cmake:
        build_native_libraries(run_tests=True)

    upstream_dir = _resolve_upstream_dir()
    icon_src = (
        upstream_dir / "assets" / "ui" / "logo.ico"
        if upstream_dir is not None
        else REPO_ROOT / "upstream" / "assets" / "ui" / "logo.ico"
    )
    generate_icns(icon_src, ICON_ICNS_PATH)

    app_path = (DIST_DIR / APP_NAME) if args.skip_pyinstaller else build_pyinstaller_app()
    embed_native_libraries_and_sign(app_path, identity=args.sign_identity)
    export_standalone_playcover_plugin(app_path)

    if not args.skip_smoke:
        smoke_test_app(app_path)

    if args.dmg:
        build_dmg(app_path)

    print(f"\n打包完成: {app_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

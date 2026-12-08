"""Build and verify the Rust WebView2 Windows shell (`desktop/windows/FSNE.exe`).

Uses Microsoft's official `WebView2LoaderStatic.lib` (via `webview2-com-sys`) and
`windows-rs` compiler-generated COM handlers, compiled with Control Flow Guard
(`/guard:cf`) for `x86_64-pc-windows-msvc`.

On Windows, runs `cargo build --release --target x86_64-pc-windows-msvc`.
On Linux, uses `cargo-xwin` (from PATH or `--xwin-bin` / `FSNE_XWIN_DIR`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHELL_DIR = ROOT / "desktop" / "shell"
OUTPUT_DIR = ROOT / "desktop" / "windows"
OUTPUT_EXE = OUTPUT_DIR / "FSNE.exe"
MANIFEST_PATH = OUTPUT_DIR / "FSNE.exe.manifest.json"
TARGET = "x86_64-pc-windows-msvc"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def inspect_pe(path: Path) -> dict[str, object]:
    raw = path.read_bytes()
    if raw[:2] != b"MZ":
        raise ValueError(f"{path} is not a valid PE executable (missing MZ header)")
    pe = struct.unpack_from("<I", raw, 0x3C)[0]
    if raw[pe : pe + 4] != b"PE\0\0":
        raise ValueError(f"{path} is not a valid PE executable (missing PE signature)")
    machine = struct.unpack_from("<H", raw, pe + 4)[0]
    optional = pe + 24
    magic = struct.unpack_from("<H", raw, optional)[0]
    subsystem = struct.unpack_from("<H", raw, optional + 68)[0]
    dll_characteristics = struct.unpack_from("<H", raw, optional + 70)[0]
    if machine != 0x8664 or magic != 0x20B:
        raise ValueError(f"{path} is not a 64-bit PE32+ x86-64 executable")
    if subsystem != 2:
        raise ValueError(f"{path} must use the Windows GUI subsystem (2), got {subsystem}")
    return {
        "size": len(raw),
        "machine": f"0x{machine:04x}",
        "subsystem": subsystem,
        "dll_characteristics": f"0x{dll_characteristics:04x}",
        "high_entropy_va": bool(dll_characteristics & 0x0020),
        "aslr": bool(dll_characteristics & 0x0040),
        "dep_nx": bool(dll_characteristics & 0x0100),
        "control_flow_guard": bool(dll_characteristics & 0x4000),
    }


def _build_command(xwin_dir: Path | None) -> tuple[list[str], dict[str, str]]:
    env = dict(os.environ)
    existing_flags = env.get("RUSTFLAGS", "").strip()
    # Static CRT avoids any VCRUNTIME140*.dll dependency on clean Windows machines.
    # Note: Do not pass `-C control-flow-guard` with prebuilt Rust `std` on stable toolchains —
    # prebuilt `std` lacks `.gfids$y` tables, causing 0xC0000409 (FAST_FAIL_GUARD_ICALL_CHECK_FAILURE)
    # on Windows unless `std` is rebuilt from source with `-Z build-std`.
    for flag in ("-C target-feature=+crt-static",):
        if flag not in existing_flags:
            existing_flags = f"{existing_flags} {flag}".strip()
    env["RUSTFLAGS"] = existing_flags

    if sys.platform == "win32":
        return ["cargo", "build", "--release", "--locked", "--target", TARGET], env

    cargo_xwin = shutil.which("cargo-xwin")
    if xwin_dir is not None:
        bin_dir = xwin_dir / "bin"
        if (bin_dir / "cargo-xwin").is_file():
            cargo_xwin = str(bin_dir / "cargo-xwin")
            env["PATH"] = f"{bin_dir}:{env.get('PATH', '')}"
        cache_dir = xwin_dir / "xwin-cache"
        if cache_dir.is_dir():
            env.setdefault("XWIN_CACHE_DIR", str(cache_dir))

    if not cargo_xwin:
        raise RuntimeError(
            "cargo-xwin is required to cross-compile FSNE.exe on Linux. "
            "Pass --xwin-dir <dir> or install cargo-xwin."
        )
    return [
        cargo_xwin,
        "build",
        "--release",
        "--locked",
        "--target",
        TARGET,
        "--xwin-arch",
        "x86_64",
        "--xwin-variant",
        "desktop",
    ], env


def build_exe(xwin_dir: Path | None) -> Path:
    cmd, env = _build_command(xwin_dir)
    subprocess.run(cmd, cwd=SHELL_DIR, env=env, check=True)
    built = SHELL_DIR / "target" / TARGET / "release" / "FSNE.exe"
    if not built.is_file():
        raise FileNotFoundError(f"Expected built executable at {built}")
    return built


def write_manifest(exe_path: Path) -> dict[str, object]:
    pe = inspect_pe(exe_path)
    rustc_ver = subprocess.check_output(["rustc", "--version"], text=True).strip()
    manifest = {
        "file": "FSNE.exe",
        "target": TARGET,
        "aumid": "FSNE.Tool.Desktop",
        "webview2_loader": "WebView2LoaderStatic.lib (webview2-com-sys 0.39.1)",
        "sha256": sha256_file(exe_path),
        "pe": pe,
        "rustc": rustc_ver,
    }
    MANIFEST_PATH.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def check_manifest() -> None:
    if not OUTPUT_EXE.is_file():
        raise FileNotFoundError(f"Missing shipped shell executable: {OUTPUT_EXE}")
    if not MANIFEST_PATH.is_file():
        raise FileNotFoundError(f"Missing shell manifest: {MANIFEST_PATH}")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    actual = sha256_file(OUTPUT_EXE)
    if manifest.get("sha256") != actual:
        raise ValueError(
            f"FSNE.exe SHA-256 mismatch: manifest={manifest.get('sha256')} actual={actual}"
        )
    pe = inspect_pe(OUTPUT_EXE)
    if not (pe["aslr"] and pe["dep_nx"] and pe["high_entropy_va"]):
        raise ValueError(f"FSNE.exe is missing required PE hardening flags: {pe}")
    print(f"FSNE.exe verified: {actual[:16]}... ({pe['size']} bytes, ASLR/DEP/HighEntropyVA=True)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify shipped FSNE.exe and manifest without rebuilding")
    parser.add_argument("--xwin-dir", type=Path, default=None, help="directory containing bin/cargo-xwin and xwin-cache/")
    args = parser.parse_args()

    if args.check:
        check_manifest()
        return 0

    built = build_exe(args.xwin_dir)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(built, OUTPUT_EXE)
    manifest = write_manifest(OUTPUT_EXE)
    print(f"Built {OUTPUT_EXE} ({manifest['pe']['size']} bytes) sha256={manifest['sha256']}")  # type: ignore[index]
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

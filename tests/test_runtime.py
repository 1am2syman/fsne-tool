"""Integrity checks for the bundled Windows x64 Python runtime and start.py."""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import start
from desktop.contracts import ChildResult
from desktop.instance import runtime_config

ROOT = Path(__file__).resolve().parent.parent
RUNTIME = ROOT / "runtime" / "windows-x64"
MANIFEST = ROOT / "runtime" / "windows-x64.manifest.json"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _pe_image(raw: bytes):
    """Read PE headers/sections independently of the branding build tool."""
    pe = struct.unpack_from("<I", raw, 0x3C)[0]
    count = struct.unpack_from("<H", raw, pe + 6)[0]
    optional_size = struct.unpack_from("<H", raw, pe + 20)[0]
    optional = pe + 24
    sections = {}
    for index in range(count):
        entry = optional + optional_size + index * 40
        name = raw[entry:entry + 8].rstrip(b"\0").decode("ascii")
        _, address, size, offset = struct.unpack_from("<IIII", raw, entry + 8)
        sections[name] = (address, raw[offset:offset + size], offset)
    return optional, sections


def _pe_resources(raw: bytes) -> dict[tuple[int, ...], bytes]:
    optional, sections = _pe_image(raw)

    def file_offset(address):
        for base, content, offset in sections.values():
            if base <= address < base + len(content):
                return offset + address - base
        raise ValueError(f"Unmapped resource address: {address}")

    resource_address = struct.unpack_from("<I", raw, optional + 112 + 2 * 8)[0]
    root = file_offset(resource_address)
    result = {}

    def walk(relative, path):
        directory = root + relative
        named, ids = struct.unpack_from("<HH", raw, directory + 12)
        for index in range(named + ids):
            identifier, target = struct.unpack_from("<II", raw, directory + 16 + index * 8)
            key = (*path, identifier)
            if target & 0x80000000:
                walk(target & 0x7FFFFFFF, key)
            else:
                address, size = struct.unpack_from("<II", raw, root + target)
                offset = file_offset(address)
                result[key] = raw[offset:offset + size]

    walk(0, ())
    return result


def _version_string(raw: bytes, key: str) -> str:
    encoded = (key + "\0").encode("utf-16-le")
    offset = raw.index(encoded)
    length, kind = struct.unpack_from("<HH", raw, offset - 4)
    if kind != 1:
        raise ValueError(f"Not a VERSIONINFO string: {key}")
    start = (offset + len(encoded) + 3) & ~3
    return raw[start:start + length * 2].decode("utf-16-le").rstrip("\0")


class BundledRuntimeTests(unittest.TestCase):
    def test_all_runtime_files_match_checksums(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        files = manifest["files"]
        self.assertTrue(files)
        actual = {p.name for p in RUNTIME.iterdir() if p.is_file()}
        self.assertEqual(actual, set(files))
        for name, expected in files.items():
            with self.subTest(file=name):
                self.assertEqual(Path(name).name, name)
                self.assertRegex(expected, r"^[0-9a-f]{64}$")
                self.assertEqual(_sha256(RUNTIME / name), expected)

    def test_provenance_matches_upstream_sbom(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        sbom_path = ROOT / "runtime" / f"python-{manifest['version']}-embed-amd64.spdx.json"
        sbom = json.loads(sbom_path.read_text(encoding="utf-8"))
        package = next(p for p in sbom["packages"] if p["name"] == "CPython")
        self.assertEqual(manifest["platform"], "windows-x64")
        self.assertEqual(manifest["version"], package["versionInfo"])
        self.assertEqual(manifest["source"], package["downloadLocation"])
        self.assertEqual(
            manifest["source"],
            f"https://www.python.org/ftp/python/{manifest['version']}/python-{manifest['version']}-embed-amd64.zip",
        )
        self.assertIn({"algorithm": "SHA256", "checksumValue": manifest["archive_sha256"]}, package["checksums"])
        self.assertIn("PYTHON SOFTWARE FOUNDATION LICENSE", (RUNTIME / "LICENSE.txt").read_text(encoding="utf-8"))

    def test_fsne_executable_brands_resources_and_preserves_interpreter(self):
        original = (RUNTIME / "python.exe").read_bytes()
        branded = (RUNTIME / "fsne.exe").read_bytes()
        original_optional, original_sections = _pe_image(original)
        optional, sections = _pe_image(branded)
        self.assertEqual(set(sections), set(original_sections))
        for name, (address, content, _) in original_sections.items():
            if name != ".rsrc":
                with self.subTest(section=name):
                    self.assertEqual(sections[name][:2], (address, content))
        # Entry point, subsystem, and all non-resource/signature directories stay intact.
        self.assertEqual(branded[optional + 16:optional + 20], original[original_optional + 16:original_optional + 20])
        self.assertEqual(branded[optional + 68:optional + 72], original[original_optional + 68:original_optional + 72])
        for index in range(16):
            if index not in (2, 4):
                self.assertEqual(branded[optional + 112 + index * 8:optional + 120 + index * 8],
                                 original[original_optional + 112 + index * 8:original_optional + 120 + index * 8])
        self.assertEqual(struct.unpack_from("<II", branded, optional + 112 + 4 * 8), (0, 0))
        resources = _pe_resources(branded)
        upstream_resources = _pe_resources(original)
        version = resources[(16, 1, 1033)]
        for key, value in {"FileDescription": "FSNE Server", "ProductName": "FSNE",
                           "InternalName": "fsne", "OriginalFilename": "fsne.exe"}.items():
            self.assertEqual(_version_string(version, key), value)
        for key in ("FileVersion", "ProductVersion", "CompanyName", "LegalCopyright"):
            self.assertEqual(_version_string(version, key), _version_string(upstream_resources[(16, 1, 1033)], key))
        self.assertEqual(resources[(24, 1, 1033)], upstream_resources[(24, 1, 1033)])

        icon = (ROOT / "desktop/assets/fsne.ico").read_bytes()
        _, _, count = struct.unpack_from("<HHH", icon)
        group = resources[(14, 1, 1033)]
        self.assertEqual(struct.unpack_from("<HHH", group), (0, 1, count))
        self.assertEqual(len([key for key in resources if key[0] == 3]), count)
        for index in range(count):
            size, offset = struct.unpack_from("<II", icon, 6 + index * 16 + 8)
            identifier = struct.unpack_from("<H", group, 6 + index * 14 + 12)[0]
            self.assertEqual(group[6 + index * 14:6 + index * 14 + 12], icon[6 + index * 16:6 + index * 16 + 12])
            self.assertEqual(resources[(3, identifier, 1033)], icon[offset:offset + size])

    def test_desktop_shell_executable_matches_manifest_and_hardening(self):
        shell_exe = ROOT / "desktop" / "windows" / "FSNE.exe"
        shell_manifest = ROOT / "desktop" / "windows" / "FSNE.exe.manifest.json"
        self.assertTrue(shell_exe.is_file(), "Missing desktop/windows/FSNE.exe")
        self.assertTrue(shell_manifest.is_file(), "Missing desktop/windows/FSNE.exe.manifest.json")
        meta = json.loads(shell_manifest.read_text(encoding="utf-8"))
        self.assertEqual(_sha256(shell_exe), meta["sha256"])
        self.assertEqual(meta["aumid"], "FSNE.Tool.Desktop")

        raw = shell_exe.read_bytes()
        optional, _ = _pe_image(raw)
        pe_offset = struct.unpack_from("<I", raw, 0x3C)[0]
        self.assertEqual(struct.unpack_from("<H", raw, pe_offset + 4)[0], 0x8664)
        self.assertEqual(struct.unpack_from("<H", raw, optional + 68)[0], 2)  # GUI subsystem
        dll_chars = struct.unpack_from("<H", raw, optional + 70)[0]
        self.assertTrue(dll_chars & 0x0020, "HighEntropyVA required")
        self.assertTrue(dll_chars & 0x0040, "ASLR required")
        self.assertTrue(dll_chars & 0x0100, "DEP/NX required")

        resources = _pe_resources(raw)
        version = resources[(16, 1, 1033)]
        for key, value in {"FileDescription": "FSNE", "ProductName": "FSNE",
                           "InternalName": "FSNE", "OriginalFilename": "FSNE.exe"}.items():
            self.assertEqual(_version_string(version, key), value)
        manifest_xml = resources[(24, 1, 1033)].decode("utf-8")
        self.assertIn("FSNE.Tool.Desktop", manifest_xml)
        self.assertIn("PerMonitorV2", manifest_xml)
        self.assertIn("longPathAware", manifest_xml)
        icon = (ROOT / "desktop/assets/fsne.ico").read_bytes()
        _, _, count = struct.unpack_from("<HHH", icon)
        self.assertEqual(len([key for key in resources if key[0] == 3]), count)

    def test_windows_runtime_config_selects_fsne_for_both_backend_modes(self):
        with patch("desktop.instance.os", SimpleNamespace(name="nt", path=os.path)):
            for mode in ("desktop", "server"):
                config = runtime_config(ROOT, mode, state_dir=ROOT / "state")
                self.assertEqual(config.python, RUNTIME / "fsne.exe")
                self.assertEqual(config.pythonw, RUNTIME / "pythonw.exe")

    def test_legacy_start_command_replaces_python_with_fsne_before_starting_server(self):
        argv = [str(ROOT / "start.py"), "--port", "8771", "--state-dir", str(ROOT / "state with spaces")]
        with (patch("start.sys.platform", "win32"),
              patch("start.sys.executable", str(RUNTIME / "python.exe")),
              patch("start.sys.argv", argv),
              patch("start.os.execv", side_effect=RuntimeError("interpreter replaced")) as execute,
              self.assertRaisesRegex(RuntimeError, "interpreter replaced")):
            start.main()
        execute.assert_called_once_with(str(RUNTIME / "fsne.exe"),
                                        [str(RUNTIME / "fsne.exe"), "-B", str(ROOT / "start.py"), *argv[1:]])

    def test_branded_start_does_not_reexec_and_still_provisions_packages(self):
        with (patch("start.sys.platform", "win32"),
              patch("start.sys.executable", str(RUNTIME / "fsne.exe")),
              patch("start.os.execv") as execute,
              patch("server.__main__.main") as server_main):
            start.main()
        execute.assert_not_called()
        server_main.assert_called_once_with(provision=True)

    def test_native_files_are_windows_x64(self):
        self.assertTrue((RUNTIME / "python.exe").is_file())
        self.assertTrue((RUNTIME / "_ctypes.pyd").is_file())
        self.assertTrue((RUNTIME / "_socket.pyd").is_file())
        for path in RUNTIME.iterdir():
            if path.suffix not in {".exe", ".dll", ".pyd"}:
                continue
            with self.subTest(file=path.name):
                raw = path.read_bytes()
                self.assertEqual(raw[:2], b"MZ")
                offset = struct.unpack_from("<I", raw, 0x3C)[0]
                self.assertEqual(raw[offset : offset + 4], b"PE\0\0")
                self.assertEqual(struct.unpack_from("<H", raw, offset + 4)[0], 0x8664)

    def test_isolated_pth_and_standard_library(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        major, minor, _ = manifest["version"].split(".")
        stem = f"python{major}{minor}"
        paths = (RUNTIME / f"{stem}._pth").read_text(encoding="utf-8").splitlines()
        active = [p for p in paths if p and not p.startswith("#")]
        self.assertEqual(active, [f"{stem}.zip", ".", r"..\..", r"..\..\.fsne-packages"])
        self.assertNotIn("import site", active)
        with zipfile.ZipFile(RUNTIME / f"{stem}.zip") as library:
            self.assertIsNone(library.testzip())
            for module in (
                "argparse.pyc",
                "ctypes/__init__.pyc",
                "encodings/__init__.pyc",
                "http/server.pyc",
                "pathlib/__init__.pyc",
                "webbrowser.pyc",
                "zipfile/__init__.pyc",
            ):
                self.assertIn(module, library.namelist())

    def test_ensure_packages_caches_resyncs_and_requires_uv(self):
        with tempfile.TemporaryDirectory() as temp_str:
            temp = Path(temp_str)
            lock_file = temp / "uv.lock"
            packages_dir = temp / ".fsne-packages"
            lock_file.write_text("version = 1\n", encoding="utf-8")

            calls: list[list[str]] = []

            def fake_run(spec, **kwargs):
                cmd = spec.argv
                calls.append(cmd)
                self.assertEqual(spec.env["UV_PYTHON_DOWNLOADS"], "never")
                self.assertEqual(spec.env["UV_LINK_MODE"], "copy")
                if cmd[1] == "export":
                    Path(cmd[cmd.index("--output-file") + 1]).write_text("demo==1.0\n", encoding="utf-8")
                elif cmd[1] == "pip":
                    # A bundled interpreter is not necessarily discoverable by uv.
                    self.assertIn("--python", cmd)
                    self.assertEqual(cmd[cmd.index("--python") + 1], sys.executable)
                    self.assertEqual(cmd[cmd.index("--python-version") + 1], "3.14")
                    self.assertEqual(cmd[cmd.index("--python-platform") + 1], "x86_64-pc-windows-msvc")
                    self.assertEqual(cmd[cmd.index("--link-mode") + 1], "copy")
                    target = Path(cmd[cmd.index("--target") + 1])
                    (target / "demo").mkdir(parents=True, exist_ok=True)
                    (target / "demo" / "__init__.py").write_text(lock_file.read_text(encoding="utf-8"), encoding="utf-8")
                return ChildResult(0)

            owner = SimpleNamespace(run=fake_run)
            with patch("start.shutil.which", return_value="/usr/bin/uv"):
                start.ensure_packages(lock_file, packages_dir, python_version="3.14", child_owner=owner)
                self.assertEqual(len(calls), 2)
                self.assertEqual((packages_dir / "demo" / "__init__.py").read_text(encoding="utf-8"), "version = 1\n")

                # Second call with unchanged lock file skips uv completely.
                start.ensure_packages(lock_file, packages_dir, python_version="3.14", child_owner=owner)
                self.assertEqual(len(calls), 2)

                # Changing uv.lock triggers atomic re-install.
                lock_file.write_text("version = 2\n", encoding="utf-8")
                start.ensure_packages(lock_file, packages_dir, python_version="3.14", child_owner=owner)
                self.assertEqual(len(calls), 4)
                self.assertEqual((packages_dir / "demo" / "__init__.py").read_text(encoding="utf-8"), "version = 2\n")

            # A failed install preserves the previous installation and removes staging.
            lock_file.write_text("version = 3\n", encoding="utf-8")
            def failing_run(spec, **kwargs):
                if spec.argv[1] == "export":
                    return fake_run(spec, **kwargs)
                return ChildResult(1, b"", b"offline")
            with patch("start.shutil.which", return_value="/usr/bin/uv"), self.assertRaisesRegex(RuntimeError, "offline"):
                start.ensure_packages(lock_file, packages_dir, python_version="3.14",
                                      child_owner=SimpleNamespace(run=failing_run))
            self.assertEqual((packages_dir / "demo" / "__init__.py").read_text(encoding="utf-8"), "version = 2\n")
            self.assertFalse(list(temp.glob(".fsne-packages-new-*")))

            # Missing uv fails cleanly without clobbering existing packages.
            with patch("start.shutil.which", return_value=None), self.assertRaisesRegex(RuntimeError, "uv is required"):
                start.ensure_packages(lock_file, packages_dir, python_version="3.14", child_owner=owner)
            self.assertEqual((packages_dir / "demo" / "__init__.py").read_text(encoding="utf-8"), "version = 2\n")

    def test_failed_install_and_failed_restore_retains_last_good_packages(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock_file = root / "uv.lock"
            lock_file.write_text("new lock")
            packages = root / ".fsne-packages"
            packages.mkdir()
            (packages / "known-good").write_text("preserve")
            rename = Path.rename

            def fail_publish_and_restore(path, target):
                if path.name.startswith((".fsne-packages-new-", ".fsne-packages-old-")):
                    raise PermissionError("injected rename failure")
                return rename(path, target)

            def run(spec, **kwargs):
                if spec.argv[1] == "export":
                    Path(spec.argv[spec.argv.index("--output-file") + 1]).write_text("test")
                return ChildResult(0)

            with (patch("start.shutil.which", return_value="uv"), patch.object(Path, "rename", fail_publish_and_restore),
                  self.assertRaisesRegex(PermissionError, "injected rename failure")):
                start.ensure_packages(lock_file, packages, python_version="3.14", child_owner=SimpleNamespace(run=run))
            retained = list(root.glob(".fsne-packages-old-*"))
            self.assertEqual(len(retained), 1)
            self.assertEqual((retained[0] / "known-good").read_text(), "preserve")

    @unittest.skipUnless(sys.platform == "win32", "Executing the Windows interpreter requires Windows")
    def test_bundled_interpreter_runs_start_py_and_imports_dependencies(self):
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="FSNE runtime test ") as work:
            version = subprocess.run(
                [str(RUNTIME / "fsne.exe"), "--version"], check=False, cwd=work, capture_output=True, text=True, timeout=15
            )
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertEqual(version.stdout.strip(), f"Python {manifest['version']}")
            help_res = subprocess.run(
                [str(RUNTIME / "fsne.exe"), "-B", str(ROOT / "start.py"), "--help"],
                check=False, cwd=work, capture_output=True, text=True, timeout=180,
            )
            self.assertEqual(help_res.returncode, 0, help_res.stderr)
            self.assertIn("--port", help_res.stdout)
            self.assertIn("--open-browser", help_res.stdout)
            imports = subprocess.run(
                [
                    str(RUNTIME / "fsne.exe"), "-B", "-c",
                    "import polars, fastexcel, openpyxl, xlsxwriter, src.report, server.runs; print(polars.__version__)",
                ],
                check=False, cwd=work, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(imports.returncode, 0, imports.stderr)
            self.assertTrue(imports.stdout.strip())
            # Verify the exact child-subprocess shapes used by server/runs.py and server/action_plans.py.
            src_cli = subprocess.run(
                [str(RUNTIME / "fsne.exe"), "-B", "-m", "src", "--help"],
                check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(src_cli.returncode, 0, src_cli.stderr)
            self.assertIn("report", src_cli.stdout)
            ui_build = subprocess.run(
                [str(RUNTIME / "fsne.exe"), "-B", "ui/build.py", "--help"],
                check=False, cwd=ROOT, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(ui_build.returncode, 0, ui_build.stderr)
            self.assertIn("--history-dir", ui_build.stdout)


if __name__ == "__main__":
    unittest.main()

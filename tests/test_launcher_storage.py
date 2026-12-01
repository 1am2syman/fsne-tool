"""Tests for Windows launcher/updater contracts, shortcut registration, and external storage defaults."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from desktop import registration
from desktop.contracts import ContractError, RuntimeConfig, ShortcutSpec
from desktop.instance import create_locks
from desktop.processes import create_child_owner
from server.action_plans import commit_history
from server.runs import Store, default_data_dir, default_history_dir, default_runs_dir

ROOT = Path(__file__).resolve().parent.parent


class _FakeLinkBackend:
    """In-memory shortcut store for portable registration/repair/unregister checks."""

    def __init__(self, root: Path):
        self.desk = root / "Desktop"
        self.progs = root / "Programs"
        self.pinned = root / "UserPinned"
        for folder in (self.desk, self.progs, self.pinned):
            folder.mkdir(parents=True, exist_ok=True)
        self.links: dict[Path, registration.LinkInfo] = {}

    def desktop_dir(self) -> Path:
        return self.desk

    def programs_dir(self) -> Path:
        return self.progs

    def pinned_taskbar_dir(self) -> Path:
        return self.pinned

    def read(self, path: Path) -> registration.LinkInfo:
        if not path.is_file() or path not in self.links:
            raise FileNotFoundError(path)
        return self.links[path]

    def write(self, path: Path, *, target: Path, arguments: str, working_dir: Path,
              icon: Path, description: str, app_id: str = "") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(description, encoding="utf-8")
        self.links[path] = registration.LinkInfo(
            path=path,
            target=str(target),
            arguments=arguments,
            working_dir=str(working_dir),
            icon=str(icon),
            app_id=app_id,
        )

    def write_app_id(self, path: Path, app_id: str) -> None:
        current = self.read(path)
        self.links[path] = registration.LinkInfo(
            path=current.path,
            target=current.target,
            arguments=current.arguments,
            working_dir=current.working_dir,
            icon=current.icon,
            app_id=app_id,
        )


class ExternalStorageDefaultsTests(unittest.TestCase):
    def test_defaults_resolve_outside_repository_and_respect_env_overrides(self):
        with tempfile.TemporaryDirectory() as home_str:
            home = Path(home_str)
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FSNE_RUNS_DIR", None)
                os.environ.pop("FSNE_HISTORY_DIR", None)
                with patch("server.runs.sys.platform", "linux"), patch("server.runs.Path.home", return_value=home):
                    self.assertEqual(default_data_dir(), home / "Documents" / "FSNE")
                    self.assertEqual(default_runs_dir(), home / "Documents" / "FSNE" / "runs")
                    self.assertEqual(default_history_dir(), home / "Documents" / "FSNE" / "history")
            custom_runs = home / "custom-runs"
            custom_history = home / "custom-history"
            with patch.dict(os.environ, {"FSNE_RUNS_DIR": str(custom_runs), "FSNE_HISTORY_DIR": str(custom_history)}):
                self.assertEqual(default_runs_dir(), custom_runs)
                self.assertEqual(default_history_dir(), custom_history)

    def test_default_store_seeds_external_history_once_from_bundled_snapshots(self):
        with tempfile.TemporaryDirectory() as temp_str:
            temp = Path(temp_str)
            data_dir = temp / "Documents" / "FSNE"
            bundled = temp / "bundled-history"
            bundled.mkdir()
            (bundled / "2026_02_03.xlsx").write_bytes(b"feb")
            (bundled / "2026_03_03.xlsx").write_bytes(b"mar")
            (bundled / "notes.txt").write_text("ignored")

            with patch.dict(os.environ, {"FSNE_SETTINGS_PATH": str(data_dir / "settings.json")}, clear=False):
                os.environ.pop("FSNE_RUNS_DIR", None)
                os.environ.pop("FSNE_HISTORY_DIR", None)
                with patch("server.runs.default_data_dir", return_value=data_dir), \
                     patch("server.ownership._default_data_dir", return_value=data_dir), \
                     patch("server.runs.BUNDLED_HISTORY", bundled):
                    with Store(start_worker=False) as store:
                        self.assertEqual(store.dir, (data_dir / "runs").resolve())
                        self.assertEqual(store.history_dir, (data_dir / "history").resolve())
                        self.assertEqual(
                            sorted(p.name for p in store.history_dir.iterdir()),
                            ["2026_02_03.xlsx", "2026_03_03.xlsx"],
                        )
                        # Removing a file after initial seeding must not be undone on restart.
                        (store.history_dir / "2026_02_03.xlsx").unlink()
                    with Store(start_worker=False) as restarted:
                        self.assertEqual(sorted(p.name for p in restarted.history_dir.iterdir()), ["2026_03_03.xlsx"])

    def test_explicit_or_env_history_dir_is_not_auto_seeded(self):
        with tempfile.TemporaryDirectory() as temp_str:
            temp = Path(temp_str)
            bundled = temp / "bundled-history"
            bundled.mkdir()
            (bundled / "2026_02_03.xlsx").write_bytes(b"feb")

            explicit_history = temp / "explicit-history"
            with patch("server.runs.BUNDLED_HISTORY", bundled), \
                 Store(temp / "runs", explicit_history, start_worker=False):
                self.assertFalse(explicit_history.exists())

            env_history = temp / "env-history"
            with patch.dict(
                os.environ,
                {
                    "FSNE_RUNS_DIR": str(temp / "env-runs"),
                    "FSNE_HISTORY_DIR": str(env_history),
                    "FSNE_SETTINGS_PATH": str(temp / "settings.json"),
                },
            ), patch("server.runs.BUNDLED_HISTORY", bundled), Store(start_worker=False):
                self.assertFalse(env_history.exists())

    def test_commit_history_skips_cleanly_outside_git_repo_and_reports_failures_inside_git_repo(self):
        owner = create_child_owner()
        self.addCleanup(owner.close)
        cancel = threading.Event()
        with tempfile.TemporaryDirectory() as temp_str:
            temp = Path(temp_str)
            outside = temp / "external-history"
            outside.mkdir()
            snapshot = outside / "2026_10_31.xlsx"
            snapshot.write_bytes(b"xlsx")
            result = commit_history(outside, [snapshot], "Settle 2026-10 (RUN-0001)", owner=owner, cancel_event=cancel)
            self.assertTrue(result["ok"])
            self.assertTrue(result.get("skipped"))

            repo = temp / "repo"
            (repo / ".git").mkdir(parents=True)
            inside = repo / "history"
            inside.mkdir()
            inside_file = inside / "2026_10_31.xlsx"
            inside_file.write_bytes(b"xlsx")
            with patch("server.action_plans.shutil.which", return_value=None):
                failed = commit_history(inside, [inside_file], "Settle 2026-10 (RUN-0001)", owner=owner, cancel_event=cancel)
            self.assertFalse(failed["ok"])
            self.assertIn("git", failed["error"].lower())


class BatchScriptContractTests(unittest.TestCase):
    def test_start_fsne_bat_invokes_bundled_runtime_directly(self):
        text = (ROOT / "start-fsne.bat").read_text(encoding="utf-8")
        self.assertIn('"runtime\\windows-x64\\fsne.exe" -B "start.py" --port 8770 --open-browser %*', text)
        register = '"runtime\\windows-x64\\python.exe" -B -m desktop.registration --register >nul 2>&1'
        self.assertIn(register, text)
        self.assertLess(text.index(register), text.index('"start.py"'))
        self.assertIn('if not exist "runtime\\windows-x64\\python.exe"', text)
        self.assertIn('if not exist "runtime\\windows-x64\\fsne.exe"', text)
        for forbidden in ("where uv", "Expand-Archive", "uv sync", "uv run"):
            self.assertNotIn(forbidden, text)

    def test_register_fsne_bat_invokes_bundled_registration(self):
        text = (ROOT / "register-fsne.bat").read_text(encoding="utf-8")
        self.assertIn('"runtime\\windows-x64\\python.exe" -B -m desktop.registration --register', text)
        self.assertIn('"runtime\\windows-x64\\python.exe" -B -m desktop.registration %*', text)

    def test_shipped_batch_files_contain_no_powershell(self):
        for name in ("start-fsne.bat", "register-fsne.bat", "update.bat", "server/update_helper.bat"):
            text = (ROOT / name).read_text(encoding="utf-8").lower()
            self.assertNotIn("powershell", text, f"{name} must not call PowerShell")
            self.assertNotIn("pwsh", text, f"{name} must not call pwsh")
        self.assertFalse((ROOT / "server/update_helper.ps1").exists())

    def test_update_bat_uses_cmd_lock_append_probe_before_client_and_restricts_clean(self):
        text = (ROOT / "update.bat").read_text(encoding="utf-8")
        for required in (
            '9>>".fsne-maintenance.lock"',
            'set "FSNE_LOCK_HELD=1"',
            'set "FSNE_IMG_BUSY="',
            'set "FSNE_STEP_OK=1"',
            "if not defined FSNE_LOCK_HELD (",
            '(type nul>>"runtime\\windows-x64\\python.exe") 2>nul || set "FSNE_IMG_BUSY=python.exe"',
            '(type nul>>"runtime\\windows-x64\\fsne.exe") 2>nul || set "FSNE_IMG_BUSY=fsne.exe"',
            '(type nul>>"runtime\\windows-x64\\pythonw.exe") 2>nul || set "FSNE_IMG_BUSY=pythonw.exe"',
            '(type nul>>"runtime\\windows-x64\\python314.dll") 2>nul || set "FSNE_IMG_BUSY=python314.dll"',
            "if defined FSNE_IMG_BUSY (",
            "--check-update-safe",
            '.git\\index.lock',
            "-c \"gc.auto=0\" -c \"maintenance.auto=false\" -c \"core.fsmonitor=false\"",
            "Could not inspect repository status.",
            "Could not verify repository status after update.",
            "fetch --prune",
            "rev-parse --git-path info/exclude",
            'check-ignore -q "vendor/"',
            'check-ignore -q ".fsne-maintenance.lock"',
            'check-ignore -q ".fsne-provisioning.lock"',
            "Could not configure local Git excludes. Nothing was changed.",
            'stash push --include-untracked --quiet -m "Set aside by update.bat"',
            'set "FSNE_TARGET=@{u}"',
            'reset --hard --quiet "%FSNE_TARGET%"',
            'clean -fdxq -e "__pycache__/" -e "*.py[oc]" -- src server ui desktop',
        ):
            self.assertIn(required, text)
        # Never pass explicit :(top,exclude) pathspecs for ignored paths to git stash push.
        self.assertNotIn(":(top,exclude)", text)
        # Image probes must precede --check-update-safe, which must precede .git\index.lock.
        self.assertLess(text.index("fsne.exe"), text.index("--check-update-safe"))
        self.assertLess(text.index("python314.dll"), text.index("--check-update-safe"))
        self.assertLess(text.index("--check-update-safe"), text.index(".git\\index.lock"))
        # N1: pause and exit /b must occur AFTER the 9>> lock block closes, never inside it.
        lock_close = text.index(') 9>>".fsne-maintenance.lock"')
        outer_start = text.index("(\r\n    (") if "(\r\n    (" in text else text.index("(\n    (")
        inner_block = text[outer_start:lock_close]
        self.assertNotIn("pause", inner_block.lower())
        self.assertNotIn("exit /b", inner_block.lower())
        # Must not use unquoted -c key=value (cmd for /f splits on '=').
        self.assertNotRegex(text, r"-c\s+[A-Za-z0-9_.]+=")
        # Must not use rename-to-self or copy /b probes.
        self.assertNotRegex(text, r"(?im)\b(ren|rename)\b")
        self.assertNotIn("copy /b", text.lower())
        # Only fixed update inputs may expand when cmd parses the outer block.
        match = re.search(
            r"^\(\r?\n(?P<block>.*?)^\)\r?$",
            text,
            flags=re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(match, "Expected outer parenthesized update block")
        assert match is not None
        block = match.group("block")
        self.assertNotRegex(block, r"(?im)^\s*(goto\b|:)")
        self.assertEqual(set(re.findall(r"(?<!%)%([A-Za-z_][A-Za-z0-9_]*)%", block)),
                         {"FSNE_TARGET", "FSNE_UPDATE_HEAD", "FSNE_UPDATE_BACKUP", "FSNE_UPDATE_RESULT"})


@unittest.skipUnless(shutil.which("git"), "Updater regression tests require Git")
class UpdaterGitTests(unittest.TestCase):
    def _extract_git_command(self, needle: str) -> list[str]:
        text = (ROOT / "update.bat").read_text(encoding="utf-8")
        line = next(
            raw.strip()
            for raw in text.splitlines()
            if needle in raw and not raw.strip().lower().startswith("rem ")
        )
        if line.startswith("for /f"):
            inner = re.search(r"'([^']+)'", line)
            assert inner is not None, f"Could not extract git command from for /f line: {line}"
            return shlex.split(inner.group(1))
        line = re.sub(r"\s+>nul(\s+2>&1)?(\s*\|\|\s*\()?\s*$", "", line)
        line = re.sub(r"\s+<nul\s*$", "", line)
        return shlex.split(line)

    def test_cleanup_preserves_python_caches_and_locks_but_removes_obsolete_code(self):
        command = self._extract_git_command("clean -fdxq")
        with tempfile.TemporaryDirectory(prefix="FSNE updater cleanup ") as temp_str:
            repo = Path(temp_str)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=15)
            (repo / ".gitignore").write_bytes((ROOT / ".gitignore").read_bytes())
            for folder in ("src", "server", "ui", "desktop"):
                (repo / folder).mkdir()
                (repo / folder / "published.py").write_text("published\n", encoding="utf-8")
            subprocess.run(["git", "add", "."], cwd=repo, check=True, timeout=15)
            preserved = {
                "src/__pycache__/published.cpython-311.pyc": b"source cache",
                "server/__pycache__/published.cpython-311.pyc": b"server cache",
                "ui/__pycache__/published.cpython-311.pyc": b"UI cache",
                "desktop/__pycache__/published.cpython-311.pyc": b"desktop cache",
                "server/retired/__pycache__/old.cpython-311.pyc": b"nested cache",
                "src/legacy.pyc": b"legacy bytecode",
                "server/legacy.pyo": b"legacy optimized bytecode",
                ".fsne-packages/installed.txt": b"installed dependency",
                ".fsne-maintenance.lock": b"",
                ".fsne-provisioning.lock": b"",
                ".cache/history.parquet": b"parsed history",
                "runs/RUN-0001/result.html": b"saved run",
                "history/2026_03_03.xlsx": b"settled history",
            }
            removed = ("src/obsolete.py", "server/retired/obsolete.py", "ui/obsolete.js", "ui/index.html", "desktop/obsolete.py")
            for relative, content in preserved.items():
                path = repo / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(content)
            for relative in removed:
                (repo / relative).write_text("obsolete\n", encoding="utf-8")

            result = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            for relative, content in preserved.items():
                path = repo / relative
                self.assertTrue(path.is_file(), f"Updater deleted {relative}")
                self.assertEqual(path.read_bytes(), content)
            for relative in removed:
                self.assertFalse((repo / relative).exists(), f"Updater left obsolete file {relative}")
            for folder in ("src", "server", "ui", "desktop"):
                self.assertEqual((repo / folder / "published.py").read_text(encoding="utf-8"), "published\n")

    def _apply_updater_info_exclude_guard(self, repo: Path) -> None:
        rev_cmd = self._extract_git_command("rev-parse --git-path info/exclude")
        excl_rel = subprocess.run(rev_cmd, cwd=repo, capture_output=True, text=True, check=True, timeout=15).stdout.strip()
        excl_path = (repo / excl_rel).resolve()
        for probe, pattern in (
            ("vendor/", "/vendor/"),
            (".fsne-maintenance.lock", "/.fsne-maintenance.lock"),
            (".fsne-provisioning.lock", "/.fsne-provisioning.lock"),
        ):
            check_cmd = self._extract_git_command(f'check-ignore -q "{probe}"')
            # Strip trailing '|| (' from batch line extraction.
            if "||" in check_cmd:
                check_cmd = check_cmd[:check_cmd.index("||")]
            check = subprocess.run(check_cmd, cwd=repo, capture_output=True, text=True, check=False, timeout=15)
            if check.returncode != 0:
                excl_path.parent.mkdir(parents=True, exist_ok=True)
                with excl_path.open("a", encoding="utf-8") as handle:
                    handle.write(f"\n{pattern}\n")

    def test_stash_preserves_ignored_vendor_and_locks_with_current_gitignore(self):
        command = self._extract_git_command("stash push ")
        status_cmd = self._extract_git_command("status --porcelain")
        with tempfile.TemporaryDirectory(prefix="FSNE updater current ") as temp_str:
            repo = Path(temp_str)

            def git(*args):
                return subprocess.run(
                    ["git", "-c", "user.name=Updater test", "-c", "user.email=test@localhost", *args],
                    cwd=repo, capture_output=True, text=True, check=True, timeout=15,
                )

            git("init", "-q")
            (repo / ".gitignore").write_bytes((ROOT / ".gitignore").read_bytes())
            (repo / "start.py").write_text("published\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "Published version")

            (repo / "start.py").write_text("local edit\n", encoding="utf-8")
            (repo / "untracked_note.txt").write_text("local untracked\n", encoding="utf-8")
            vendor = repo / "vendor" / "leftover.txt"
            vendor.parent.mkdir()
            vendor.write_bytes(b"old runtime")
            maint_lock = repo / ".fsne-maintenance.lock"
            prov_lock = repo / ".fsne-provisioning.lock"
            maint_lock.write_bytes(b"held")
            prov_lock.write_bytes(b"held")

            self._apply_updater_info_exclude_guard(repo)
            before_status = subprocess.run(status_cmd, cwd=repo, capture_output=True, text=True, check=True, timeout=15)
            self.assertIn("start.py", before_status.stdout)
            self.assertIn("untracked_note.txt", before_status.stdout)
            self.assertNotIn("vendor", before_status.stdout)
            self.assertNotIn(".fsne-maintenance.lock", before_status.stdout)

            result = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(vendor.is_file())
            self.assertEqual(vendor.read_bytes(), b"old runtime")
            self.assertTrue(maint_lock.is_file())
            self.assertEqual(maint_lock.read_bytes(), b"held")
            self.assertTrue(prov_lock.is_file())
            self.assertEqual(prov_lock.read_bytes(), b"held")
            self.assertEqual((repo / "start.py").read_text(encoding="utf-8"), "published\n")
            self.assertFalse((repo / "untracked_note.txt").exists())
            self.assertIn("Set aside by update.bat", git("stash", "list").stdout)
            self.assertEqual(git("show", "stash@{0}:start.py").stdout, "local edit\n")
            self.assertEqual(git("show", "stash@{0}^3:untracked_note.txt").stdout, "local untracked\n")
            after_status = subprocess.run(status_cmd, cwd=repo, capture_output=True, text=True, check=True, timeout=15)
            self.assertEqual(after_status.stdout.strip(), "")

    def test_stash_preserves_legacy_vendor_and_locks_even_before_ignore_rules_are_updated(self):
        command = self._extract_git_command("stash push ")
        status_cmd = self._extract_git_command("status --porcelain")
        with tempfile.TemporaryDirectory(prefix="FSNE updater test ") as temp_str:
            repo = Path(temp_str)

            def git(*args):
                return subprocess.run(
                    ["git", "-c", "user.name=Updater test", "-c", "user.email=test@localhost", *args],
                    cwd=repo, capture_output=True, text=True, check=True, timeout=15,
                )

            git("init", "-q")
            # Simulate an older checkout whose .gitignore does not ignore vendor/ or lock files.
            (repo / ".gitignore").write_text(".fsne-packages/\n", encoding="utf-8")
            (repo / "start.py").write_text("published\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-qm", "Published version")
            (repo / "start.py").write_text("local edit\n", encoding="utf-8")
            git("add", "start.py")
            (repo / "start.py").write_text("local unstaged edit\n", encoding="utf-8")
            vendor = repo / "vendor" / "leftover.txt"
            vendor.parent.mkdir()
            vendor.write_bytes(b"old runtime")
            maint_lock = repo / ".fsne-maintenance.lock"
            prov_lock = repo / ".fsne-provisioning.lock"
            maint_lock.write_bytes(b"held")
            prov_lock.write_bytes(b"held")
            packages = repo / ".fsne-packages" / "installed.txt"
            packages.parent.mkdir()
            packages.write_bytes(b"installed dependency")
            stray_name = "neProcessId = (Get-NetTCPConnection -LocalPort 8770 -State Listen"
            (repo / stray_name).write_text("stray command file\n", encoding="utf-8")

            self._apply_updater_info_exclude_guard(repo)
            result = subprocess.run(command, cwd=repo, capture_output=True, text=True, check=False, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue(vendor.is_file(), "The updater must leave the retired runtime folder in place")
            self.assertEqual(vendor.read_bytes(), b"old runtime")
            self.assertTrue(maint_lock.is_file(), "The updater must not stash/remove .fsne-maintenance.lock")
            self.assertTrue(prov_lock.is_file(), "The updater must not stash/remove .fsne-provisioning.lock")
            self.assertEqual(packages.read_bytes(), b"installed dependency")
            self.assertEqual((repo / "start.py").read_text(encoding="utf-8"), "published\n")
            self.assertFalse((repo / stray_name).exists())
            self.assertEqual(git("show", "stash@{0}:start.py").stdout, "local unstaged edit\n")
            self.assertEqual(git("show", "stash@{0}^2:start.py").stdout, "local edit\n")
            self.assertEqual(git("show", f"stash@{{0}}^3:{stray_name}").stdout, "stray command file\n")
            # Status command must report clean even with old .gitignore and lock files present.
            after_status = subprocess.run(status_cmd, cwd=repo, capture_output=True, text=True, check=True, timeout=15)
            self.assertEqual(after_status.stdout.strip(), "")

    def test_current_ignore_rules_exclude_only_root_vendor_and_locks(self):
        result = subprocess.run(
            [
                "git", "check-ignore", "--no-index",
                "vendor/leftover.txt", "src/vendor/module.py",
                ".fsne-maintenance.lock", "src/.fsne-maintenance.lock",
                ".fsne-provisioning.lock", "src/.fsne-provisioning.lock",
            ],
            cwd=ROOT, capture_output=True, text=True, check=False, timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            ["vendor/leftover.txt", ".fsne-maintenance.lock", ".fsne-provisioning.lock"],
        )


class RegistrationAndUpdaterClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="FSNE checkout Ω ")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.checkout = root / "checkout Ω"
        (self.checkout / "desktop" / "assets").mkdir(parents=True)
        (self.checkout / "desktop" / "assets" / "fsne.ico").write_bytes(
            (ROOT / "desktop" / "assets" / "fsne.ico").read_bytes()
        )
        self.pythonw = self.checkout / "pythonw.exe"
        self.pythonw.write_bytes(b"stub")
        self.config = RuntimeConfig(
            "FSNE", "install-id", self.checkout, self.checkout / "python.exe",
            self.pythonw, root / "state", root / "state" / "logs" / "backend.log",
            "desktop", port=18790,
        )
        self.backend = _FakeLinkBackend(root / "shell")

    def test_ico_asset_is_valid_multi_size_png_icon(self):
        raw = (ROOT / "desktop" / "assets" / "fsne.ico").read_bytes()
        reserved, icon_type, count = struct.unpack_from("<HHH", raw, 0)
        self.assertEqual((reserved, icon_type, count), (0, 1, 4))
        dims = []
        for idx in range(count):
            w, h, _, _, _, bpp, size, offset = struct.unpack_from("<BBBBHHII", raw, 6 + idx * 16)
            dims.append(256 if w == 0 else w)
            self.assertEqual(w, h)
            self.assertEqual(bpp, 32)
            self.assertTrue(raw[offset:offset + 8].startswith(b"\x89PNG\r\n\x1a\n"))
            self.assertGreater(size, 64)
        self.assertEqual(dims, [16, 32, 48, 256])

    def test_register_repair_and_idempotent_unregister_preserve_foreign_links(self):
        result = registration.register_shortcuts(self.config, backend=self.backend)
        self.assertEqual(len(result["registered"]), 3)  # type: ignore[arg-type]
        desk_open = self.backend.desk / "FSNE.lnk"
        start_open = self.backend.progs / "FSNE.lnk"
        start_quit = self.backend.progs / "Quit FSNE.lnk"
        self.assertTrue(desk_open.is_file() and start_open.is_file() and start_quit.is_file())
        self.assertEqual(self.backend.read(desk_open).app_id, "")

        # Simulate a user-pinned copy of our owned Open link + a foreign Norm pin.
        pinned_owned = self.backend.pinned / "FSNE.lnk"
        self.backend.write(
            pinned_owned,
            target=self.pythonw,
            arguments=self.backend.read(desk_open).arguments,
            working_dir=self.checkout,
            icon=registration.icon_path(self.config),
            description="Pinned FSNE",
            app_id="MSEdge.127.0.0.1_/fsne/.OldProfile",
        )
        pinned_foreign = self.backend.pinned / "Norm.lnk"
        self.backend.write(
            pinned_foreign,
            target=Path("/other/pythonw.exe"),
            arguments="-B /other/norm.py",
            working_dir=Path("/other"),
            icon=Path("/other/norm.ico"),
            description="Foreign Norm",
            app_id="MSEdge.norm",
        )

        # C6 repair updates owned Desktop/Start + owned TaskBar pin in-place, never foreign pin or Quit.
        spec = ShortcutSpec(
            self.pythonw,
            registration.open_arguments(self.config),
            self.checkout,
            registration.icon_path(self.config),
            "MSEdge.127.0.0.1_/fsne/.Profile2",
        )
        registration.repair_shortcuts(self.config, spec, backend=self.backend)
        self.assertEqual(self.backend.read(desk_open).app_id, "MSEdge.127.0.0.1_/fsne/.Profile2")
        self.assertEqual(self.backend.read(start_open).app_id, "MSEdge.127.0.0.1_/fsne/.Profile2")
        self.assertEqual(self.backend.read(pinned_owned).app_id, "MSEdge.127.0.0.1_/fsne/.Profile2")
        self.assertEqual(self.backend.read(start_quit).app_id, "")
        self.assertEqual(self.backend.read(pinned_foreign).app_id, "MSEdge.norm")

        # Repeat registration preserves observed AUMID.
        registration.register_shortcuts(self.config, backend=self.backend)
        self.assertEqual(self.backend.read(desk_open).app_id, "MSEdge.127.0.0.1_/fsne/.Profile2")

        # Unregister removes owned Desktop/Start links and is idempotent.
        unreg1 = registration.unregister_shortcuts(self.config, backend=self.backend)
        self.assertEqual(len(unreg1["removed"]), 3)  # type: ignore[arg-type]
        unreg2 = registration.unregister_shortcuts(self.config, backend=self.backend)
        self.assertEqual(unreg2["removed"], [])
        self.assertEqual(len(unreg2["missing"]), 3)  # type: ignore[arg-type]

        # Repair never creates missing links; foreign links are never overwritten or removed.
        registration.repair_shortcuts(self.config, spec, backend=self.backend)
        self.assertFalse(desk_open.exists())
        self.backend.write(
            desk_open,
            target=Path("/foreign/app.exe"),
            arguments="--foreign",
            working_dir=Path("/foreign"),
            icon=Path("/foreign/app.ico"),
            description="Foreign",
        )
        with self.assertRaises(ContractError):
            registration.register_shortcuts(self.config, backend=self.backend)
        unreg3 = registration.unregister_shortcuts(self.config, backend=self.backend)
        self.assertTrue(desk_open.is_file())
        self.assertIn(str(desk_open), unreg3["skipped_foreign"])  # type: ignore[operator]

    def test_repair_rejects_fabricated_aumid(self):
        spec = ShortcutSpec(self.pythonw, registration.open_arguments(self.config), self.checkout,
                            registration.icon_path(self.config), "FSNE.CustomGuess")
        with self.assertRaises(ContractError):
            registration.repair_shortcuts(self.config, spec, backend=self.backend)

    def test_repair_retries_transient_sharing_violation_and_reports_persistent_lock(self):
        registration.register_shortcuts(self.config, backend=self.backend)
        desk_open = self.backend.desk / "FSNE.lnk"
        original_write = self.backend.write_app_id
        attempts = {"count": 0}

        def flaky_write(path: Path, app_id: str) -> None:
            if path == desk_open and attempts["count"] < 2:
                attempts["count"] += 1
                raise OSError("Cannot open shortcut property store: HRESULT 0x80070020")
            original_write(path, app_id)

        self.backend.write_app_id = flaky_write  # type: ignore[method-assign]
        spec = ShortcutSpec(
            self.pythonw,
            registration.open_arguments(self.config),
            self.checkout,
            registration.icon_path(self.config),
            "MSEdge.127.0.0.1_/fsne/",
        )
        with patch.object(registration.time, "sleep"):
            registration.repair_shortcuts(self.config, spec, backend=self.backend)
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(self.backend.read(desk_open).app_id, "MSEdge.127.0.0.1_/fsne/")

        # Persistent sharing violation raises a clear ContractError after bounded retry.
        def always_locked(path: Path, app_id: str) -> None:
            raise OSError("Cannot open shortcut property store: HRESULT 0x80070005")

        self.backend.write_app_id = always_locked  # type: ignore[method-assign]
        spec2 = ShortcutSpec(
            self.pythonw,
            registration.open_arguments(self.config),
            self.checkout,
            registration.icon_path(self.config),
            "MSEdge.127.0.0.1_/fsne/.Profile2",
        )
        clock = [0.0]
        with patch.object(registration.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(registration.time, "sleep", side_effect=lambda d: clock.__setitem__(0, clock[0] + d)), \
             self.assertRaises(ContractError) as err:
            registration.repair_shortcuts(self.config, spec2, backend=self.backend)
        self.assertIn("remained locked", str(err.exception))

    def test_repair_is_name_agnostic_and_validates_spec_target(self):
        # H1: register under a custom name, then invoke repair_shortcuts(config, spec)
        # exactly as C6 does (no link_name parameter).
        registration.register_shortcuts(
            self.config,
            backend=self.backend,
            link_name="FSNE C7 Custom",
            quit_name="Quit FSNE C7 Custom",
        )
        desk_custom = self.backend.desk / "FSNE C7 Custom.lnk"
        start_custom = self.backend.progs / "FSNE C7 Custom.lnk"
        quit_custom = self.backend.progs / "Quit FSNE C7 Custom.lnk"
        spec = ShortcutSpec(
            self.pythonw,
            registration.open_arguments(self.config),
            self.checkout,
            registration.icon_path(self.config),
            "MSEdge.127.0.0.1_/fsne/.CustomProfile",
        )
        registration.repair_shortcuts(self.config, spec, backend=self.backend)
        self.assertEqual(self.backend.read(desk_custom).app_id, "MSEdge.127.0.0.1_/fsne/.CustomProfile")
        self.assertEqual(self.backend.read(start_custom).app_id, "MSEdge.127.0.0.1_/fsne/.CustomProfile")
        self.assertEqual(self.backend.read(quit_custom).app_id, "")

        # L5: spec target mismatch fails loudly.
        bad_spec = ShortcutSpec(
            Path("/wrong/pythonw.exe"),
            registration.open_arguments(self.config),
            self.checkout,
            registration.icon_path(self.config),
            "MSEdge.127.0.0.1_/fsne/",
        )
        with self.assertRaises(ContractError):
            registration.repair_shortcuts(self.config, bad_spec, backend=self.backend)

    def test_check_update_safe_handles_absent_running_stopped_provisioning_and_uncertain(self):
        # Absent: locate returns None, status raises stale_instance, provisioning lock free -> 0.
        client = MagicMock()
        client.request.side_effect = ContractError("stale_instance", "no pipe")
        with patch.object(registration.control, "locate_force_target", return_value=None), \
             patch.object(registration.control, "connect", return_value=client):
            code, _ = registration.check_update_safe(self.config)
        self.assertEqual(code, 0)

        # Live target -> 2.
        target = MagicMock(pid=99)
        with patch.object(registration.control, "locate_force_target", return_value=target):
            code, _ = registration.check_update_safe(self.config)
        self.assertEqual(code, 2)
        target.close.assert_called_once()

        # Responding pipe (even STOPPED!) -> 2 (STOPPED != exited).
        client_stopped = MagicMock()
        client_stopped.request.return_value = {"pid": 99, "state": "stopped"}
        with patch.object(registration.control, "locate_force_target", return_value=None), \
             patch.object(registration.control, "connect", return_value=client_stopped):
            code, _ = registration.check_update_safe(self.config)
        self.assertEqual(code, 2)

        # Uncertain detection (foreign_instance / force_refused / timeout) -> 3 (refuse).
        for err_code in ("foreign_instance", "force_refused", "timeout"):
            with self.subTest(err_code=err_code):
                with patch.object(registration.control, "locate_force_target",
                                  side_effect=ContractError(err_code, "uncertain")):  # type: ignore[arg-type]
                    code, _ = registration.check_update_safe(self.config)
                self.assertEqual(code, 3)

        # Provisioning lock held -> 2.
        with create_locks(self.config).provisioning(0), \
             patch.object(registration.control, "locate_force_target", return_value=None), \
             patch.object(registration.control, "connect", return_value=client):
            code, _ = registration.check_update_safe(self.config)
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()

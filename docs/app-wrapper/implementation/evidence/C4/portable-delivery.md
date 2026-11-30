# C4 delivery snapshot (FINAL R2-1 — v1.4 atomic runtime ACL + F1–F12 + R2-1)

Status: **C4 STABLE (post-R2-1)** (Linux unittest + Linux/Windows Pyright clean; ready for parent's single native rerun + reviewer `t1cs` focused re-review of the R2-1 record-validator fix). Frozen dependency `desktop/contracts.py` (C0-v1.4) is unchanged (`8ea7334862f77690ef278b45bea19034e9bcbb580213fa1f9ce667850bb640a1`).

## Summary of C4 iteration and v1.4 fixes

- **v1.4 atomic creation, owner/DACL readback, legacy repair, and contention (`desktop/windows_pipe.py`, `desktop/instance.py`):**
  - Persistent `runtime/` directory is created atomically via `CreateDirectoryW` with `SECURITY_ATTRIBUTES` carrying protected current-user-SID DACL `D:P(A;OICI;FA;;;{user_sid})`, followed by owner + DACL + type + non-reparse readback without unconditional rewrite.
  - Persistent runtime files (`startup.lock`, `instance.lock`, `instance.json`) are created atomically via `CreateFileW` with `SECURITY_ATTRIBUTES` carrying protected current-user-SID DACL `D:P(A;;FA;;;{user_sid})`, followed by owner + DACL + type + non-reparse readback; `instance.json` is truncated and written directly through the verified handle (`_write_runtime_file`).
  - Legacy logon-only repair (`repair_runtime`) runs before `startup.lock` and `instance.lock`, verifies `directory.name == "runtime"`, ordinary file/directory type, no reparse point/symlink (`GetFileAttributesW` before and after + `FILE_OPEN_REPARSE_POINT` / `FILE_FLAG_OPEN_REPARSE_POINT` + `GetFileInformationByHandle`), and `owner == current user SID` (never takes ownership). Handles legacy foreign-logon DACLs that deny `FILE_READ_ATTRIBUTES`/`SYNCHRONIZE` (implicitly added by `CreateFileW`) via `ntdll!NtOpenFile` with strictly `READ_CONTROL | WRITE_DAC` (`0x00060000`, no `SYNCHRONIZE`) and `FILE_OPEN_REPARSE_POINT | FILE_OPEN_FOR_BACKUP_INTENT | (FILE_DIRECTORY_FILE | FILE_NON_DIRECTORY_FILE)` (`0x00204001` / `0x00204040`), mapping any non-zero `NTSTATUS` via `_map_ntstatus` + `RtlNtStatusToDosError`, rewrites DACL in place via `SetSecurityInfo` without deleting/replacing held lock files, rechecks attributes, and reopens with `CreateFileW` to verify owner + non-reparse + protected user-SID DACL readback.
  - Transient named pipes remain restricted to the current logon SID (`D:P(A;;FA;;;{logon_sid})`) with `FILE_FLAG_FIRST_PIPE_INSTANCE`, `PIPE_REJECT_REMOTE_CLIENTS`, `SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION`, and explicit peer user + logon SID token checks.
  - Session contention fails closed with actionable errors and never kills: `_WindowsServer.start()` maps held `instance.lock` (WinError 32/33) to `foreign_instance`, `_WindowsClient.request()` maps pipe access denial / token-image mismatch / missing pipe with held `instance.lock` to `foreign_instance`, and `locate_force_target()` maps held lock + missing/denied logon pipe to `force_refused` explaining another Windows session may hold the lock.
  - `_WindowsServer._handle` checks `self._closed` during idle `_recv` so a retained `ForceTarget` pipe does not stall `server.close()` for 5 seconds; `test_graceful_stopped_and_actual_process_exit` retains a 10-second `target.wait(10)` margin.
- **POSIX F2/F3/F5/F8/F10/F11/F12 (`desktop/control.py`, `server/lifecycle.py`, `desktop/instance.py`, `tests/test_desktop_lifecycle.py`):**
  - Stale owned sockets in private `/tmp/fsne-control-<uid>/<sha256>.sock` (< 107 bytes `sun_path`) are removed only while holding exclusive `instance.lock` `flock`; non-sockets are refused with `foreign_instance`; unlocked record reports `locate_force_target() is None`.
  - Fatal listener failures log ERROR, close listeners, and call `lifecycle.request_stop(confirm_active=True)`.
  - Desktop endpoints must match configured `config.host` and `config.port` and `/fsne/`; desktop port overrides require an explicit isolated `state_dir`.
  - Control status uses the single atomic `Lifecycle.snapshot()` call; `_Server.start()` and `_WindowsServer.start()` retry briefly (100 ms) on `instance.lock` contention to avoid transient locator probe races.
  - Added cross-platform `_map_ntstatus` and `_dacl_matches` helpers with Linux regression test `test_ntstatus_mapping_and_dacl_matching`.
  - Platform guards and non-None SDDL/SID checks eliminate all Pyright errors across Linux and Windows targets.

- **R2-1 record-validator boundary fix (`desktop/control.py`, `desktop/windows_pipe.py`, `tests/test_desktop_lifecycle.py`):**
  - Both `_verify_posix` and `_locked_record` now require `process_created` and `executable` to be non-empty `str` (raising `ValueError`, mapped to `ContractError("force_refused", ...)` instead of leaking raw `TypeError` on `Path(data["executable"])`).
  - Added regression assertions in `test_force_verifies_retained_process_and_rejects_tampered_record` tampering `executable` and `process_created` to `123` and `""`, verifying `force_refused` and that the child process remains alive.

## Verified Linux checks (executed by fallback worker `t1cm`)

- **Focused unittest (`G1`):**
  - Command: `UV_NO_SYNC=1 /home/acer_vps/.local/bin/uv run --frozen python -m unittest tests.test_desktop_lifecycle -v`
  - Result: exit `0`, `Ran 23 tests in 2.989s`, `OK (skipped=2)` (the 2 skips are `WindowsControlTests`, which require native Windows and are not certified by this Linux run).
- **Pyright (Python 3.11, standard mode, all 7 owned source/test/probe files):**
  - Command (`Linux`): `PATH="/home/acer_vps/.local/share/mise/installs/node/26.7.0/bin:$PATH" /tmp/c3-review-pyright/node_modules/.bin/pyright --pythonversion 3.11 --pythonplatform Linux server/lifecycle.py desktop/control.py desktop/instance.py desktop/windows_pipe.py tests/test_desktop_lifecycle.py docs/app-wrapper/implementation/evidence/C4/native_probe.py docs/app-wrapper/implementation/evidence/C4/native_followup.py`
  - Result: `0 errors, 0 warnings, 0 informations`.
  - Command (`Windows`): same invocation with `--pythonplatform Windows`
  - Result: `0 errors, 0 warnings, 0 informations`.

## Honest native iteration record (executed by parent `t19y` via Windows MCP)

This fallback worker (`t1cm`) had **no Windows MCP access** and ran only Linux checks. Native Windows runs executed by parent `t19y` exposed three real defects that Linux/Pyright did not catch:
1. **v1 stale `._pth` checkout path:** the bundled embedded runtime's `python314._pth` hardcoded the prior `C4\checkout` path when running in a subdirectory (`C4\final`). Fixed by documenting runtime copy + `python*._pth` rewrite in `native-procedure.md` and automating it in `run_native.ps1`.
2. **v1/v2 `CreateFileW` implicit access bits (`WinError 5`):** `kernelbase!CreateFileW` implicitly ORs `FILE_READ_ATTRIBUTES (0x80) | SYNCHRONIZE (0x00100000)` into `DesiredAccess`, which fails with `ERROR_ACCESS_DENIED` against a legacy foreign-logon DACL where the owner holds only implicit `READ_CONTROL | WRITE_DAC (0x00060000)`. Fixed via `ntdll!NtOpenFile`.
3. **v2 `ctypes.byref` vs `ctypes.pointer` `TypeError`:** `_ObjectAttributes.object_name` is a struct pointer field requiring a real `LP__UnicodeString` (`ctypes.pointer(nt_name)`), not `ctypes.byref(nt_name)`. Fixed directly by parent `t19y` at `desktop/windows_pipe.py:385` (`3a81fdfe...`) and verified cleanly in `native-transcript-final-verified.txt` (`2f0ef02f...`, `Ran 23 tests, OK (skipped=12)`, `SUMMARY unittest=0 native_probe=0 native_followup=0`, `C4_NATIVE_RUNNER_EXIT=0`).

## Final SHA-256 snapshot (post-R2-1)

```text
9ade03db1903e801f6b9e01f1050c33e2224a0ed53f85c77f72bebce3b9600ce  desktop/__init__.py
8ea7334862f77690ef278b45bea19034e9bcbb580213fa1f9ce667850bb640a1  desktop/contracts.py
319705f39c1e8209ba31b5aec762dd842abdf92522c9df066100ef51bf995f6a  desktop/control.py
ad8ca97615ca769fa6dd6fd999502cf9e4ee7aed8c3c1f4d9579f188139168d6  desktop/instance.py
c1ca26a45483f930a2f67a91820cb50dfb220637c77d67ed4d9b1b2bbdf78e7f  desktop/windows_pipe.py
e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  server/__init__.py
f8c08631dc753675ce941a510c774da495ff6fee21aaaf0e6b8fd975d2154e7d  server/lifecycle.py
f718e401e6eabb10a5bb4832d1fd47360a7d90b22908cab9e8a9a4c88421966a  tests/test_desktop_lifecycle.py
12f8c6a4bd9981c5aa4fac91f9d2897a8be65fefcb3a6226a31054d15f3ff177  docs/app-wrapper/implementation/evidence/C4/native_probe.py
7bb9b1cfc785405818dc1e77ad911d28008192b48ff81be9cd9a1ec3a80e3087  docs/app-wrapper/implementation/evidence/C4/native_followup.py
9fce18e1e79ded3742f5ce5feeb603ffb6706596fea911c46813e3637d92ac2e  docs/app-wrapper/implementation/evidence/C4/run_native.ps1
b87292790c894727f4d79e02a682953077dbbd469ff28f85da101cc089e8819f  /tmp/fsne-c4-transfer/c4.zip
```

## Gate state and unresolved limits

- **G1:** PASS on Linux (`23` run, `21` passed, `2` Windows-only skipped) + Pyright 3.11 clean on both Linux and Windows platforms.
- **G2a / G3:** Single-host Windows checks passed in `native-transcript-final-verified.txt` (`2f0ef02f...`); updated R2-1 bundle `c4.zip` (`b8729279...`) and `run_native.ps1` (`9fce18e1...`) are republished on `http://100.75.179.120:39471/` (`hc t1cp`) for parent's single rerun on the final R2-1 hashes.
- **G2b unproven environment limits (remain explicit, not certified):** real second Windows logon/user session, real remote pipe client over an independent remote host, and genuine sign-out/sign-in persistence. Ordinary-HTTP credential audit remains in `C5:G6` / `C8`.

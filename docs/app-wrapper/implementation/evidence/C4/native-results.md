# C4 Windows native observations (FINAL)

## Provenance and honesty note

Fallback worker `t1cm` had **no Windows MCP access** (`mcp__windows__PowerShell` was absent in that runtime) and ran only Linux tests and Linux/Windows Pyright. All native Windows runs below were executed by parent `t19y` via Windows MCP inside the parent-reserved sandbox `C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C4`.

## Native iteration failures found by parent runs (honest record)

Three real defects were caught only by native Windows execution (not by Linux tests or Pyright):
1. **v1 stale `._pth` checkout path:** running in a clean subdirectory (`C4\final`) initially imported from the old `C4\checkout` because the bundled runtime's `python314._pth` hardcoded the previous path. Fixed by documenting runtime copying + `python*._pth` rewriting in `native-procedure.md` and automating it in `run_native.ps1`.
2. **v1/v2 `CreateFileW` implicit `FILE_READ_ATTRIBUTES | SYNCHRONIZE` (`WinError 5`):** `kernelbase!CreateFileW` unconditionally ORs `FILE_READ_ATTRIBUTES (0x80)` and `SYNCHRONIZE (0x00100000)` into `DesiredAccess`, so opening a legacy foreign-logon-DACL runtime directory/file (`D:P(A;OICI;FA;;;S-1-5-5-0-999999)`) failed with `ERROR_ACCESS_DENIED` even when requesting `0x00060000`, because the owner only gets implicit `READ_CONTROL | WRITE_DAC`. Fixed via `ntdll!NtOpenFile` with strictly `DesiredAccess = 0x00060000` and `OpenOptions = FILE_OPEN_REPARSE_POINT | FILE_OPEN_FOR_BACKUP_INTENT | (FILE_DIRECTORY_FILE | FILE_NON_DIRECTORY_FILE)`.
3. **v2 `ctypes.byref` vs `ctypes.pointer` (`TypeError`):** `_ObjectAttributes.object_name` is a `POINTER(_UnicodeString)` struct field that requires `ctypes.pointer(nt_name)`, not `ctypes.byref(nt_name)`. Fixed directly by parent `t19y` at `desktop/windows_pipe.py:385` (resulting in verified SHA-256 `3a81fdfe4b4e0aea11faf6436eb4f3ffb0e043014556288b7c3cd8b4a02cdf78`).

## Parent native verification (pre-R2-1 decisive transcript + R2-1 rerun ready)

Parent `t19y` executed the decisive pre-R2-1 native Windows run on Windows 10 (bundled Python 3.14.10, SHA-256 `d718435b892db4ad5b547d12fec61be7baa7faf7a58d857ea58053be24c7a000`) inside `C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C4\final-verified`, recorded in full in `docs/app-wrapper/implementation/evidence/C4/native-transcript-final-verified.txt` (SHA-256 `2f0ef02f93867bc3058b545d7652042c1a5ae88bdeeb0e9d02b53ab1076c3d58`, `SUMMARY unittest=0 native_probe=0 native_followup=0`, `C4_NATIVE_RUNNER_EXIT=0`). Earlier `native-transcript-final-v4.txt` (`fdd43445...`, broken aggregate on superseded `94c518f9`) is superseded and non-decisive.

Results in `native-transcript-final-verified.txt` (on `desktop/windows_pipe.py` `3a81fdfe...`):
- **Focused Windows unittest (`test_desktop_lifecycle.py`):** `Ran 23 tests`, `OK (skipped=12)` (`EXIT=0`; the 12 skips are the POSIX `ControlTests`; both Windows tests `test_graceful_stopped_and_actual_process_exit` with `target.wait(10)` and `test_native_control_and_retained_force` covering 6 suspended-backend status timeouts, retained-handle force termination, exhausted spare-instance refusal `force_refused`, anonymous impersonation denial, and oversize frame recovery passed, plus `test_ntstatus_mapping_and_dacl_matching`).
- **`native_probe.py`:** `EXIT=0`, all checks passed (malformed/incompatible protocol controls, 5s partial-frame deadline alongside concurrent valid status, 25 rapid spare-pipe kernel PID probes in 0.087s + status, startup Quit active-work confirmation, localhost UNC error 5 logged as inconclusive for remote locality, Python shared vs PowerShell exclusive maintenance lock).
- **`native_followup.py`:** `EXIT=0`, all checks passed:
  - Fresh atomic `CreateDirectoryW`/`CreateFileW` creation with protected user-SID DACL (`D:P(A;OICI;FA;;;{user})` / `D:P(A;;FA;;;{user})`) + owner/DACL readback;
  - Exit and restart record reopen;
  - Synthetic legacy foreign-logon (`S-1-5-5-0-999999`) DACL repair of `runtime`, `future-hint`, `instance.json`, `instance.lock`, and `startup.lock` before startup locking;
  - Named pipe logon-SID DACL readback (`D:P(A;;FA;;;S-1-5-5-0-421342)`) + restart status + force-target identity;
  - Reparse point (directory junction) refusal inside `runtime/`;
  - Session contention fail-closed (`foreign_instance` on `start()` and `connect()`, `force_refused` on `locate_force_target()`, holder never killed);
  - Process-death release of `maintenance_shared`, `startup`, and `provisioning` locks;
  - Overlapping shared maintenance handoff;
  - Reverse PowerShell-exclusive vs Python-shared `maintenance_locked` conflict.

After the narrow R2-1 fix (`process_created` and `executable` non-empty `str` validation in both record validators + G1 regression test), the final hash-locked bundle for parent's single rerun is republished (with identical `run_native.ps1` both standalone and inside `c4.zip`):
- `/tmp/fsne-c4-transfer/c4.zip`: `b87292790c894727f4d79e02a682953077dbbd469ff28f85da101cc089e8819f`
- `docs/app-wrapper/implementation/evidence/C4/run_native.ps1`: `9fce18e1e79ded3742f5ce5feeb603ffb6706596fea911c46813e3637d92ac2e`
- Served by `hc t1cp` at `http://100.75.179.120:39471/{run_native.ps1,c4.zip}`.

## Unproven environment gaps (explicit residual limits — NOT certified)

- **Real second Windows logon session / different enabled user account:** this single-user host exposes only one enabled user and active logon session. Local anonymous impersonation token denial is a separate deny-path control, not proof of cross-logon denial.
- **Real remote pipe client transport rejection:** no independent remote host is provisioned; localhost UNC error 5 does not distinguish `PIPE_REJECT_REMOTE_CLIENTS` from redirector/DACL rejection.
- **Ordinary-HTTP credential/control audit:** moved by parent ledger amendment to `C5:G6` and `C8` (requires the integrated HTTP server; not waived).

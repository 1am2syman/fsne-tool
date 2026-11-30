# C4 handoff (FINAL — v1.4)

C4 source is **C4 STABLE FINAL** for independent review and parent ledger synchronization. The C4 native Windows slot is released to parent `t19y`. Permitted native sandbox: `C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C4` (and run-owned subdirectories such as `C4\final`). No commits or subagents. Exact ownership and isolation rules are in `.unlazy/fsne-browser/briefs/common.md` and `c4.md`.

## Verification summary

- **Linux focused tests (`G1`):** `UV_NO_SYNC=1 /home/acer_vps/.local/bin/uv run --frozen python -m unittest tests.test_desktop_lifecycle -v` exited `0` (`Ran 23 tests in 2.989s`, `OK (skipped=2 Windows-only)`), including the R2-1 tampered-record regression (`executable`/`process_created` int and empty string -> `force_refused`, child alive).
- **Platform-aware Pyright (Python 3.11, standard mode, all 7 owned Python files):** `0 errors, 0 warnings, 0 informations` on both `--pythonplatform Linux` and `--pythonplatform Windows`.
- **Native Windows (executed by parent `t19y` via Windows MCP; worker `t1cm` had no Windows access):** decisive pre-R2-1 transcript `native-transcript-final-verified.txt` (`2f0ef02f93867bc3058b545d7652042c1a5ae88bdeeb0e9d02b53ab1076c3d58`) passed all single-host checks (`Ran 23 tests, OK (skipped=12)`, `SUMMARY unittest=0 native_probe=0 native_followup=0`, `C4_NATIVE_RUNNER_EXIT=0`). Republished R2-1 bundle below is ready for parent's single rerun + reviewer `t1cs` focused re-review.
- **C6/C7 carry-forward notes:** write only flat regular files under `runtime/` (subdirectories/reparse points intentionally fail startup closed); against a *responsive* control thread, a retained `ForceTarget` pipe disconnects after 5 s, so C6 must re-call `locate_force_target` after user confirmation if needed.
- **Explicit unproven environment limits (must remain open/recorded, not certified):** real second Windows logon/user session; real remote pipe client over an independent remote host; genuine sign-out/sign-in persistence. Ordinary-HTTP credential/control audit moved to `C5:G6` and `C8`.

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

## Re-run commands

Linux focused recheck from worktree root:

```sh
UV_NO_SYNC=1 /home/acer_vps/.local/bin/uv run --frozen python -m unittest tests.test_desktop_lifecycle -v
```

Self-contained Windows native runner (served on `http://100.75.179.120:39471/` by `hc t1cp`, writes raw transcript to `$Sandbox\c4-native-transcript.txt`, rewrites embedded runtime `python*._pth`, enforces 120s child deadlines, emits `C4_NATIVE_RUNNER_EXIT=0`):

```powershell
Invoke-WebRequest -UseBasicParsing -Uri 'http://100.75.179.120:39471/run_native.ps1' -OutFile 'C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C4\run_native.ps1'
powershell.exe -NoProfile -ExecutionPolicy Bypass -File 'C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C4\run_native.ps1' -Sandbox 'C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C4\final' -ZipUrl 'http://100.75.179.120:39471/c4.zip'
```

`desktop.control.current_process_created()` is the parent-approved creation-identity helper. Checkout locks `.fsne-maintenance.lock` and `.fsne-provisioning.lock` remain C7 update-cleanup exclusions.

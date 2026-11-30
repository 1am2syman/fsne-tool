# C8 probe follow-up after first parent native run

This supersedes the probe identity in `c8-fix-handoff.md`; the application bundle, manifest and watcher remain unchanged. Parent reported G1-unit PASS after supplying `FSNE_C4_SANDBOX`, G2 PASS after launching the watcher through a junction, and G3 failure at 3.1 without diagnostic values. Those are parent-reported results for the previous probe, not native results for this new probe.

## Frozen identities

- Current `native-c8-probes.py`: **0217fddccab79ca23410a1bdf110c4a7ec1987a4ed7c7a39d2c69f2c3773d3d4**.
- Byte-identical archive: `native-c8-probes-0217fddccab79ca23410a1bdf110c4a7ec1987a4ed7c7a39d2c69f2c3773d3d4.py`.
- Application `native-source.zip`: unchanged **d777bae326471a6dc39ee5a99c408d964a413b6537c0590267d7a30573fa6243**.
- `native-manifest.json`: unchanged **2b0df7b6b77442d23df802ea4fdf2fe30afdd648767d68a7f850d119fff718ef**.
- `c8-watch.ps1`: unchanged **ee3f4691ce0e60e48485f8250ad5fbda7071cbb53dc916251e64dca74369c816**.

All artifacts are beside this document. Previous full-SHA archives and results are preserved. This update edits the probe and evidence only; no application or C0–C4 source changed.

## Diagnosis and changes

`sandbox_survivors` returned only the first 240 characters of each command line. 3.1 then tried to classify the truncated string by the presence of both `start.py` and `--desktop`. Reconstructing the product spawn argv using the supplied parent sandbox path gives a 250-character command with `start.py` at offset 231 and **`--desktop` at offset 241** (before optional state/port arguments). The prior classifier therefore loses `--desktop` and produces an empty backend list even while the real backend is running. The standalone portable reproduction returned `backend_detected=false` before this fix and `true` afterward.

- A portable parsing helper now retains the full command line. Backend classification uses this complete string, with case-insensitive filename/flag matching. The single-backend and single-listener requirements remain intact.
- The same helper excludes records whose command line contains `c8-watch`, as requested, so the run-scoped validation watcher is not a product survivor. A portable regression retains an ordinary helper as a survivor while excluding the watcher.
- `run_g1_unit` creates `g1-unit-run/c4-unit` and supplies it as `FSNE_C4_SANDBOX` to the suites, overriding any inherited value. Separate C4 scripts still receive their dedicated `c4-native` directory.
- Before checking the 3.1 conditions, `g3-3.1-duplicate-launch-diagnostics` records every condition boolean, each launcher return code, open count, the final HWND-to-PID map, full backend records and PID list, full sandbox process snapshot, listener PIDs and expected `pid_a`. Failure text now names the failing conditions and this event.
- The 3.1 step also records registration stdout and whether the presumed Desktop link exists before launch; diagnostics record existence afterward and repair errors. The reported 0x80070002 repair error is preserved for investigation. It is not itself one of the 3.1 failure conditions. Link absence after cleanup does not establish whether it existed before launch. No registration or product behavior was changed.

## Verification

Both runnable follow-up gates exited 0 and matched their expected outputs:

- Portable workflow PASS, now **25 events**, including the long-command/watcher regression and both real rebuild cancellation/retry checks.
- Ruff passed; Pyright targeting Linux and Windows reported **0 errors, 0 warnings**.
- All 147 application bundle members still match the manifest and current worktree, and the probe still pins the unchanged bundle/manifest.
- The original `sandbox_survivors` wrapper was also exercised with mocked Windows process output: a 335-character backend command remains 335 characters, the backend is detected, and the watcher is excluded. This is portable fixture execution, not a Windows run.

Evidence: `c8-probe-fix2-linux-gates.log`, `c8-probe-fix2-portable/events.json`, and that result directory's `probe-identity.json` plus full-SHA probe/watcher copies. The aggregate checker initially returns 1 only because the manual parent-delivery gate is pending; both runnable gates passed. The earlier 54-test result applies to unchanged application code and was not rerun for this probe-only update.

## Parent next native run

Use the same extracted application/runtime/packages. Copy the new probe beside the unchanged watcher, verify the full SHA, and preserve the previous run directories. Use fresh sandbox directories, for example `g3-r2`, `g1-r2` and `g2-r2` beneath the existing authorized C8 base.

For G3, start the unchanged watcher with the actual path, without the junction workaround:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File $watcher -RunRoot "$base\g3-r2\g3-run"
```

Then in the probe terminal:

```powershell
& $python -B $probe --g3 --skip-oper --sandbox "$base\g3-r2" --checkout $checkout --bundle-zip $zip --bundle-manifest $manifest
```

Create `g3-r2` before launching the probe; the watcher tolerates its `g3-run` subdirectory not existing yet. If 3.1 still fails, the new diagnostic event identifies the failing condition and includes the untruncated process evidence. Retain that event and the backend/launcher logs. To verify the two harness setup fixes natively, G1 can use `g1-r2` without an external `FSNE_C4_SANDBOX` setting; G2 can use `g2-r2` with its watcher at the actual `g2-r2/g2-run` path. The prior handoff's platform/release limits still apply.

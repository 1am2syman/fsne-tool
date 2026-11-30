# Parent C6 native observations, runs 3 and 4

Status: partial native evidence, **C6 is not VERIFIED**. All three C6 gates remain open for their remaining literal scenarios and independent source review. Requested Opus 5.5 high sessions t1gm and t1gb both returned provider `You have hit your ChatGPT usage limit` before a review response. No review approval is inferred.

Environment: authorized Windows sandbox `C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C6`, Windows 10, installed user Edge, bundled Python 3.14.10. Ports 18770 (backend), 18771 (other-port control), 18773 (failure fixture). Existing personal profiles, live Documents/FSNE and unrelated processes were not modified. Desktop and Start links were the named `FSNE Wrapper Test.lnk` fixtures. No pin was created or tested in these runs.

Source ZIP SHA-256: `b7faac493966932970bb9471ff411167a6ce0e0693ef3e760701dc132c0cbe3d`; source manifest: `5a460b20435b533f2953b7f112c6c270aeb9d27bc505eb7c5257a19219a5e0b1`. Pristine runtime ZIP: `7e145d65b39e3ff2dfe91317bc3b17d3285488f2f53f107c4f0854695e3d9cd2`. Runner checks runtime file hashes and pristine `_pth` before launch. Run 3 runner `e3d8b514e0425175f87075ba939f4f05cac0122ad9fefc483a3c96fe37d3a5fd`; run 4 standalone revised runner `374e5efdebf992d12669a79836a12f6bfc468833129b33acd8fa622f5c272f82`. Production/package source did not change between these runs.

## Joined launch and Quit

Run 3: cold desktop shortcut launch reached ready with backend PID 14492 / creation `134404390012455799`; cold and warm launchers exited 0. Warm launch retained that exact backend identity. Newly observed Edge HWNDs 3540650 and 2426180 belonged to PID 16556 / creation `134404389962185296`, with observed AUMID `MSEdge.127.0.0.1_/fsne/`. Real `--quit` observed actual backend exit, both browser windows survived, and Quit launcher exited 0. Unique revalidated test-window cleanup reported no leftovers. Taskbar screenshot was captured and inspected before recording the grouping marker; it shows one active globe group. The screenshot alone does not prove pin behavior, distinct-profile behavior or real Norm coexistence.

Run 4 repeated the same source: backend PID 16612 / creation `134404393052713696`, unchanged through warm launch; Edge PID 14256 / creation `134404393003218444`, HWNDs 1116098 and 1247074, same observed AUMID. Both launchers and Quit launcher exited 0. Actual backend exit preceded the browser-survival check. Joined and control window cleanup reported no leftovers. Screenshot again shows one active globe group before the marker.

## Other-port foreground observations and runner correction

Run 3's outer runner failed at `Other-port control failed` despite empty helper stderr and a completed result with `control_survived=true`. The old runner did not record the actual process exit code. A null/missing process exit code was suspected, but the old result cannot establish that cause. Minimal PowerShell 5.1.19041.6456 delayed-wait probes returned exit code 0 both with and without deliberate handle retention; they did not reproduce the failure.

The revised runner retains the helper process handle, waits, refreshes and records exit status explicitly. Run 4 recorded helper PID 5232, `hasExited=true`, `exitCode=0`, `statusError=null`, then proceeded to the failure probe. This validates the corrected status path for this actual run; it does not prove the hypothesized cause of run 3.

Both foreground traces sampled at 50 ms. Run 4 control returns were: 5704.942 (32 ms after shell environment preflight completed, previous HWND 1836720 not identified); 5708.306 (previous HWND 1967792 matches the startup dialog seen at 5705.746); and 5743.495 (201 ms after probe-complete, previous HWND 1247074 matches the warm app window being cleaned up). Epoch values are seconds since Unix epoch with leading `179596` omitted in this paragraph only. No sampled control return occurred during the warm-launch interval 1795965718.567–1795965721.320. Dialog-watch logs its IDNO/IDOK completion after a 300 ms delay, so a return preceding that logged completion does not prove the watcher caused it. Focus restoration after dialog/window closure is consistent with these observations. They do not establish absence of a briefer activation or causation for unidentified HWNDs.

## Failure candidate

After run 3's outer runner failure, parent invoked the exact packaged `native-failure-stub.py` separately with the same checkout and sandbox. The fixture copies desktop/runtime into a task-owned checkout and substitutes a `start.py` that writes its PID and sleeps 150 seconds before exiting. It is not the real backend. Dialog watcher declined the wait prompt and dismissed the final error. The probe reported `C6_STUB_LAUNCHER_EXITED_CANDIDATE_ALIVE_EXCLUSIVE_OK pid=2036`, then `C6_STUB_CANDIDATE_NATURAL_EXIT`. No process was killed. The exclusive maintenance check succeeds while that deliberately pre-maintenance candidate is alive; C7 still owes its image-in-use preflight for update safety.

Run 4 completed the same fixture through the full corrected runner: `C6_STUB_LAUNCHER_EXITED_CANDIDATE_ALIVE_EXCLUSIVE_OK pid=4128`, `C6_STUB_CANDIDATE_NATURAL_EXIT`, then `C6_NATIVE_PROBES_COMPLETE`. Final native stderr was empty. After stopping the watcher, a process-command-line inspection found no process under the C6 sandbox and no named test shortcut in Desktop or Start Programs. Both joined and control cleanup reported no leftover windows. Source, manifest and revised runner hashes were rechecked on Windows and matched the values above.

## Remaining proof

G1 still needs concurrent launch/STARTING/STOPPING/maintenance behavior at the launcher callsite, a spaced Unicode checkout and unrelated cwd, and warm import/provision/Store traces. G2 still needs dynamic-title reopen, browser close while accepted owned work continues, child ownership and browser-policy failure. G3 still needs active cancellation confirmation/cancel, STARTING/STOPPING and repeated Quit, stalled prompt refusal/confirmation, mismatch refusal and proven force targeting. C2/C4/C5 helper results are supporting evidence, not substitutes for C6 callsite proof. C7 pin/update obligations and C8 genuine cross-session/remote, real Norm and advertised-platform evidence remain open.

Raw run 3 artifacts are in `C6-native-run3/`; completed run 4 artifacts are preserved in `C6-native-run4/`. Full desktop screenshots remain in the authorized sandbox; only taskbar crops are copied into the repository to avoid exposing unrelated desktop content.

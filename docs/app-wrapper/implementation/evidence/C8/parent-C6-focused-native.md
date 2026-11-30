# Parent C6 focused native observation

Status: partial native evidence; all C6 gates remain open. The helper is `evidence/C6/native-focused-joined.py`, SHA-256 `cce08f1466f996e17825d8f30376ef9668669e0d79ffb228ca9168734c428448`. It independently verifies the frozen C6 archive/manifest (`b7faac49…` / `5a460b20…`) and every archived checkout member before executing. Production source is unchanged from runs 3/4. Environment and authorized sandbox are described in `parent-C6-native-runs3-4.md`.

## Concurrent launch and maintenance

Three actual bundled PythonW launcher invocations ran from `focused-joined/unrelated working directory Ω` while the supervisor initially held the actual startup lock. After release, authenticated observations showed backend PID 18992 / creation `134404398502175935` moving STARTING to READY. All three launcher processes (7956, 4356, 14332) exited 0. The probe's sampled observations contained one backend identity. This is not a lossless process trace and does not exclude a short-lived losing candidate or independently prove one Store construction.

Exclusive maintenance correctly refused while the actual backend was alive. Real `--quit` exited that backend and the Quit launcher exited 0; the supervisor then acquired exclusive maintenance. This proves lifetime exclusion in this sequence, not both updater-race orders or pre-maintenance runtime-image exclusion.

Two new Edge windows (853972 and 919512, PID 6864 / creation `134404398518558164`) remained after the backend exited. The helper did not assume ownership from their simultaneous appearance or close them. Parent subsequently captured each candidate window and visually inspected the FSNE caption/page. Before closing, the cleanup probe independently revalidated visible Edge class, exact executable, PID/creation and observed AUMID `MSEdge.127.0.0.1_/fsne/`. It posted WM_CLOSE to those two HWNDs only and verified neither remained. No browser process was killed.

## Controlled active operation and Quit dialogs

A second actual C5 backend (PID 7512 / creation `134404398874136316`, port 18777) used a disclosed in-memory fixture hook: immediately after lifecycle readiness, it admitted one synthetic operation. Cancellation delayed release for 15 seconds to expose STOPPING. Production checkout files and C6 launcher/control/native-dialog/process-handle code remained unchanged. This is synthetic lifecycle admission, not accepted user work, an actual calculation, an owned child, or publication proof.

The parent-supervised dialog watcher only acted on FSNE dialogs whose process command line referred to the authorized C6 sandbox. It sent No to questions by default, and Yes only for the exact PID logged by the helper's `quit-confirm-launched` event. Thus the watcher exercised real native dialogs with controlled answers; it did not replace the launcher message function.

- Quit launcher PID 11156 received No. It exited 0, and authenticated status retained the same READY backend with its active synthetic operation.
- Quit launcher PID 17156 received Yes. The authenticated backend entered STOPPING.
- Quit launcher PID 7032 ran while STOPPING and received No at its question. It exited 0. This records the observed cancelled repeated-Quit behavior; it is not a second affirmative cancellation result.
- The confirmed Quit and fixture backend both exited 0. A retained verified process handle observed actual backend exit.
- Quit launcher PID 19060 ran after backend exit, reported no backend, and exited 0 after its informational dialog was closed.

The initial watcher attempted WM_COMMAND 1 for informational dialogs. The actual completed-quit dialog's visible OK button had control ID 2, so that attempt did not close it. Parent inspected that known fixture dialog and sent WM_CLOSE; the watcher then used WM_CLOSE for informational dialogs. Native question IDs 7 (No) and 6 (Yes) successfully drove the intended paths. Dialog records include send timestamps; they are not exact dismissal-completion timestamps.

The helper reached `focused-cases-complete`, and final inspection after stopping the watcher found no process with a C6 sandbox command line. No forced termination was used.

## Evidence and limits

Raw stdout/stderr, epoch event JSONL, dialog sends, candidate screenshots and cleanup JSON are in `C6-focused-native/`. Native helper stderr was empty. The Unicode test is an unrelated working directory; the checkout path itself does not yet contain spaces/Unicode.

Still outstanding: real accepted work and child ownership across browser close, dynamic report-title reopen, import/provision/Store instrumentation, controlled STARTING Quit, stalled prompt refusal and separately confirmed force, mismatch refusal, policy-blocked browser behavior, required pin/update integration and independent full C6 source review. The requested Opus provider still returns a usage-limit error before a response. These observations do not close the literal G1–G3 gates.

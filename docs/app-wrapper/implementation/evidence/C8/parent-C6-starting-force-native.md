# Parent C6 startup-Quit, mismatch and force native observation

Status: partial C6 evidence; literal G1–G3 gates and independent source review remain open. Helper `evidence/C6/native-starting-force.py` SHA-256 `8439d16890826d26ea3f52d3fa44c7b79a2ccc0ed19a85d63ff5d953db8b1628` (worker-corrected from `68aa7bfa…`: startup pipe-gap retry, atomic markers, handle cleanup, child image check, sandbox check). Same frozen `b7faac49…`/`5a460b20…` bundle, authorized C6 sandbox, production unchanged. Parent verified the Windows hash before launch. Backends are real C5 backends with disclosed in-memory fixtures (controlled startup provisioning child; stalled status responder with an owner-registered child). The helper contains no kill calls; only the production `--quit` force path can terminate a target.

Parent watcher (`sf-watch.ps1.txt`) acted only on `#32770` dialogs named FSNE / FSNE controlled mismatch whose process command line referred to the C6 sandbox: info dialogs WM_CLOSE, questions No (ID 7), and Yes (ID 6) only for the PID in the `force-confirm-launcher-started` event. Sends are in `sf-dialogs.jsonl`.

Observed:
- STARTING fixture PID 14432 (creation 134404440733653859) with owned provisioning child 10148. Controlled mismatch launcher (15960; real handle retained, creation string altered in memory) refused with `force_refused` ("The backend changed while preparing to quit. Try again."), dialog closed, backend and child alive afterwards.
- Real Quit during STARTING (launcher 20368) exited 0; backend exit 0, owned child exited, no force.
- Stalled READY fixture PID 4516 (creation 134404440769603679), child 4948 registered in the owner. Force prompt launcher 6952 received No (7): exit 0, backend and child alive afterwards.
- Force prompt launcher 12800 received Yes (6) then info dialog closed: exit 0, backend exit 1 (forced), child exited. Only the retained authenticated target was affected.
- Helper reached `starting-force-probe-complete`; stderr empty; no C6 sandbox process remained after watcher stop.

Limits: info dialog wording not captured by the watcher beyond worker-read source; fixtures are synthetic; real stalled Python runtime and real user work are not exercised. Remaining: warm import/provision/Store trace, spaced Unicode checkout, dynamic report title reopen, policy-blocked/missing Edge, STOPPING-while-launch, C7 pin/update, Opus review.

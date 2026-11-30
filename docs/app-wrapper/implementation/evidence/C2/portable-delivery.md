# C2 portable delivery

Status: revised source submitted for independent review. Current native observations are recorded in [review2-native.md](review2-native.md); earlier observations in native-results.md use superseded hashes. C0 was released by t19y; the coordinator approved an outer children-only job plus nested per-child jobs for independent subtree cancellation. Browser launches are ordinary uncontained OS launches by C6 and must never use this owner.

Linux, worktree `/home/acer_vps/.herdr/worktrees/fsne-tool/worktree-app-wrapper`, `/bin/sh`: the runtime ledger's G1 was reverified using:

```
UV_NO_SYNC=1 /home/acer_vps/.local/bin/uv run --frozen python -m unittest discover -s tests -p test_desktop_processes.py
```

Exit 0; `Ran 34 tests in 7.738s`, `OK (skipped=20)`. Fourteen portable cases ran, including a synchronization-controlled regression for reader completion after termination. They cover capture draining and nonzero exit, file/discard, explicit environment and noninteractive Git settings, invalid and failed starts, cancellation and timeout, multi-child cleanup with injected error, cancellation racing wait, timeout reaping, descendant and sibling behavior, SIGTERM-resistant descendant escalation, natural leader exit, bounded inherited-pipe wait and run cleanup. Twenty Windows-only cases were skipped on Linux and provide no Windows evidence. The OS process scan treats zombies as dead, not as writers. POSIX descendants that create a new session escape containment; process group ID recycling after a group becomes empty is a residual risk if an owned child is not closed promptly.

`wait()` raises `TimeoutError` without cancellation if a captured pipe remains open past a bounded grace after the direct child exits; `run()` applies cancellation and drains in that case. `cancel_all()` cleans its current snapshot, not future starts: lifecycle admission must stop first. `close()` fences starts. Windows tree cancellation is immediate and can leave interrupted Git's `index.lock`; callers must report or handle it. The noninteractive Git helper leaves `GIT_SSH_COMMAND`, `GIT_SSH`, and `core.sshCommand` unchanged; custom SSH commands must avoid prompting. User-configured Git signing may still invoke pinentry.

Final SHA-256 hashes:

```
3cf166e1c6edce08063df0e5559edf815740c27fb7a26f99f038df59544b1427  desktop/processes.py
639aa44868f53dd4e109e6167fae59853b6f848891328f394131de389b942791  desktop/windows_jobs.py
fa76f4d5c033e36061a4f2f378873348ee83c1e3262ace1d356f1cea9fd58aaa  tests/test_desktop_processes.py
```

LSP did not start reliably and did not supply a clean type check. G2/G3 remain open for independent evidence review; in particular, a single desktop screenshot does not establish the absence of a transient console flash.

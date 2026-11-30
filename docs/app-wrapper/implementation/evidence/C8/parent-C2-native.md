# Parent independent C2 native reproduction

Windows MCP PowerShell, Windows 10 interactive session 1 / Default desktop, existing authorized C2 sandbox. This is helper verification, not joined FSNE app certification. Ran only after C3 released the native slot, before releasing it to C1. No unrelated task/process access.

Verified native SHA-256 before execution:

- desktop/processes.py 3cf166e1c6edce08063df0e5559edf815740c27fb7a26f99f038df59544b1427
- desktop/windows_jobs.py 639aa44868f53dd4e109e6167fae59853b6f848891328f394131de389b942791
- tests/test_desktop_processes.py fa76f4d5c033e36061a4f2f378873348ee83c1e3262ace1d356f1cea9fd58aaa
- no_flash_probe.py 94a8a3b0658e20f3688519a9d3c437356dced22cbf868264ee8a63a53d440bf4

Set TEMP/TMP to C2 sandbox and PYTHONDONTWRITEBYTECODE=1; from C2 executed bundled runtime/windows-x64/python.exe -B -m unittest discover -s tests -p test_desktop_processes.py -v; required LASTEXITCODE=0 and printed PARENT_C2_SUITE_PASSED. Then executed bundled python.exe -B no_flash_probe.py; required LASTEXITCODE=0 and printed PARENT_C2_FLASH_PASSED. Tool status 0, output below. Tool did not include unittest stderr text; case counts are evidenced by worker's durable native-unittest-review2.txt, not inferred from this parent's sentinel. Probe source was read in full before execution. The native probe overwrote its native results file; worker's earlier reviewed raw result is preserved separately in repository evidence.

```text
HASH desktop\processes.py 3cf166e1c6edce08063df0e5559edf815740c27fb7a26f99f038df59544b1427
HASH no_flash_probe.py 94a8a3b0658e20f3688519a9d3c437356dced22cbf868264ee8a63a53d440bf4
HASH desktop\windows_jobs.py 639aa44868f53dd4e109e6167fae59853b6f848891328f394131de389b942791
HASH tests\test_desktop_processes.py fa76f4d5c033e36061a4f2f378873348ee83c1e3262ace1d356f1cea9fd58aaa
PARENT_C2_SUITE_PASSED
NO_FLASH_PROBE_PASSED
PARENT_C2_FLASH_PASSED
{
  "observer_session": 1,
  "sanity_session": 1,
  "observer_desktop": "Default",
  "sanity_visible_count": 1,
  "control_hits": [1, 1, 1, 1, 1],
  "unclassified_show_count": 0,
  "unresolved": [],
  "test_show_count": 0
}
```

Parent also independently reran final portable revision with UV_NO_SYNC=1 uv run --frozen python -m unittest discover -s tests -p test_desktop_processes.py from task worktree: exit0, Ran34tests7.690s, OK(skipped=20), 14 portable cases executed. Completion-port/WinEvent delivery is not proven lossless; matched controls are bounded empirical detector validation. Opus final focused review (reviews/C2-review-3.md) accepted the source and qualified the console evidence, requiring this parent JSON readback and retained raw owner-death evidence. Parent subsequently read the native result: native SHA-256 e8a49e2e9831d3ff04025e1a46f7f501a01d66dd40b5f1c635d139d848f670bd, exactly 130 job identities and 10 task console events, five control hits of 1, no unresolved/unclassified/test events. Saved the parsed raw JSON as parent-C2-no-flash-results.json (transport newline normalization means its local byte hash need not equal the native hash). Parent subsequently ran the tracked owner-death probe and retained raw evidence in parent-C2-owner-death.ps1, parent-C2-owner-death-output.txt and parent-C2-death-ready.json. Exact source hashes matched; both specific outer/inner memberships were true, child/grandchild creation identities matched retained handles, both waits returned0 after forced owner death, observed conhosts15876/10644 disappeared, and unrelated control14900 remained alive. Opus review3 addendum closed R1-R3. Later C5/C8 must prove actual callsites and launch topology.

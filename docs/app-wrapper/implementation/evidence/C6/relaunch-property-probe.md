# C6 Edge relaunch-property probe

On Windows 10, with the parent's exclusive native slot, two task-owned light test pages were served at `http://127.0.0.1:18771/fsne/` and `http://127.0.0.1:18772/fsne/`. Edge was launched with only the respective `--app=` URL and no profile flags. Candidate windows were newly visible `Chrome_WidgetWin_1` HWNDs from the installed Edge executable; no window title or unrelated page URL was read.

A task-owned WinForms window had `System.AppUserModel.RelaunchCommand` (property key `{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}`, PID 2) explicitly set and read back as `C6-POSITIVE-CONTROL --app=http://127.0.0.1:18771/fsne/`. Both Edge window properties were read after three seconds.

| URL port | HWND | Edge PID | process creation FILETIME | Observed app ID (PID 5) | Relaunch property (PID 2) |
| --- | --- | --- | --- | --- | --- |
| 18771 | 1312664 | 16712 | 134404281106953673 | `MSEdge.127.0.0.1_/fsne/` | `VT_EMPTY` |
| 18772 | 395146 | 16712 | 134404281106953673 | `MSEdge.127.0.0.1_/fsne/` | `VT_EMPTY` |

Executable for both: `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`. The raw Windows JSON was saved at `C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C6\relaunch-results.json`. The PowerShell command timed out after printing and saving the results while stopping its listener jobs. A subsequent native check confirmed both HWNDs were gone; a further check confirmed neither port had a listening socket. Only the validated test windows were sent `WM_CLOSE`; no browser was killed. The Windows result is limited to this Edge version and configuration. It does not prove that a distinct property or accessibility mechanism cannot identify the exact URL.

The tool transcript contained the PowerShell/C# source inline; it was not saved as a standalone script and no source hash was captured at execution. The adjacent `relaunch-results.json` reproduces the printed JSON with normalized line endings; its bytes were not checked against the Windows file. The timeout and cleanup checks are recorded above rather than represented as a successful script exit. The positive control passed, so `VT_EMPTY` is the observed Edge property value, not a failed-reader claim.

The two AUMIDs match and the relaunch properties cannot distinguish ports, so this observation does not authorize activating a window or repairing a shortcut based on that identity alone. C6 uses the exact-URL open fallback pending a separately verified binding.

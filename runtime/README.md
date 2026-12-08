# Bundled Windows Python runtime

`windows-x64/` contains the **CPython 3.14.10 Windows x64 embeddable distribution** from the Python Software Foundation, with `python314._pth` configured to keep the interpreter isolated while adding the repository root (`..\..`) and installed packages (`..\..\.fsne-packages`) to `sys.path` for both `start.py` and pipeline subprocesses.

Third-party packages (`polars`, `fastexcel`, `openpyxl`, `xlsxwriter`) are **not** vendored in Git. On first launch (or whenever `uv.lock` changes after `update.bat`), `start.py` uses the user's installed `uv` (with `UV_PYTHON_DOWNLOADS=never`) to install the hash-verified dependencies from `uv.lock` into the ignored `.fsne-packages/` directory. It passes the running bundled interpreter explicitly with `--python`, so no separate Python installation, PATH entry, or registry registration is needed. Subsequent launches with an unchanged `uv.lock` skip `uv` and start offline; if a dependency-change reinstall fails, the previous working `.fsne-packages/` directory is preserved.

- Desktop shortcuts (`register-fsne.bat`) target `desktop/windows/FSNE.exe` (Rust Win32 + official static `WebView2LoaderStatic.lib` desktop shell with static AppUserModelID `FSNE.Tool.Desktop`) for **FSNE** and `windows-x64/pythonw.exe -B desktop/__main__.py --quit` for **Quit FSNE**. The shell starts `windows-x64/fsne.exe`; `start-fsne.bat` uses `windows-x64/fsne.exe -B start.py --port 8770 --open-browser %*` for the console/browser route. Task Manager can identify the backend as **fsne.exe**, with the description **FSNE Server** and the FSNE icon. Pipeline children launched through `sys.executable` share that name. Development commands using a system Python retain that interpreter's name.
- Target runtime: **64-bit Windows 10/11 (Intel/AMD x64)** with **Microsoft Edge WebView2 Runtime (Evergreen)** (pre-installed on Windows 11 and modern Windows 10; console/browser mode via `start-fsne.bat` remains available without WebView2). Not native ARM64 or 32-bit.
- Upstream release: <https://www.python.org/downloads/release/python-31410/>
- Original archive: <https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip>
- Archive SHA-256: `90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159`
- License and bundled notices: [windows-x64/LICENSE.txt](windows-x64/LICENSE.txt)
- Upstream SBOM: [python-3.14.10-embed-amd64.spdx.json](python-3.14.10-embed-amd64.spdx.json)
- Extracted runtime checksums: [windows-x64.manifest.json](windows-x64.manifest.json)

## Rebuild the branded executable

`windows-x64/fsne.exe` is a resource-branded derivative of the bundled `python.exe`: its interpreter code, imports, execution settings and application manifest are preserved. Only the icon, product/name strings and PE metadata change. CPython versions, copyright, license and company attribution remain intact. The derivative is unsigned; the original PSF-signed `python.exe` remains intact for registration and maintenance commands. The upstream SBOM describes the original archive; the local manifest additionally records the derived executable's SHA-256.

From the repository root, rebuild after replacing the bundled runtime or `desktop/assets/fsne.ico`:

```bash
uv run --no-project runtime/brand_server.py
uv run --no-project runtime/brand_server.py --check
```

The build script pins its build-only LIEF dependency inline. App startup needs no LIEF installation or branding step. Both backend launch modes and automatic console restarts select `fsne.exe`; an older updater that restarts `python.exe -B start.py` is redirected to the branded interpreter before backend initialization. Quit the previous FSNE instance before updating and reopening the app.

## Verify

On Linux, run the portable regression suites and reproducibility check:

```bash
uv run python -m unittest tests.test_runtime tests.test_launcher_storage tests.test_desktop_lifecycle tests.test_updater -v
uv run --no-project runtime/brand_server.py --check
```

The runtime tests check every bundled file hash, Windows x64 PE headers, standard-library ZIP integrity, isolation settings in `python314._pth`, and SBOM provenance. They independently read the executable's resources, compare non-resource sections with `python.exe`, and verify every embedded FSNE icon size. On Windows they also run `runtime\windows-x64\fsne.exe -B start.py --help`, verify dependency imports from `.fsne-packages/`, and exercise child subprocesses (`-m src --help` and `ui/build.py --help`). Launcher, lifecycle and updater tests cover the executable selection, legacy restart redirect, private control and maintenance safeguards.

For the native runtime and control checks, first prepare `.fsne-packages/` by starting and quitting FSNE. In PowerShell at the repository root, use an isolated temporary control-test directory:

```powershell
$fsneTestSandbox = Join-Path $env:TEMP ('fsne-control-' + [guid]::NewGuid())
New-Item -ItemType Directory $fsneTestSandbox | Out-Null
$env:FSNE_C4_SANDBOX = $fsneTestSandbox
try {
    & .\runtime\windows-x64\fsne.exe -B -m unittest tests.test_runtime tests.test_desktop_lifecycle.WindowsControlTests -v
} finally {
    Remove-Item Env:FSNE_C4_SANDBOX
    Remove-Item -LiteralPath $fsneTestSandbox -Recurse -Force
}
```

The branded runtime was validated on Windows 10 x64 (build 19045): all 13 native runtime/control tests passed without skips, and Task Manager displayed **FSNE Server** with the FSNE icon. Isolated console, desktop backend and legacy restart launches reached HTTP readiness and exited through Quit. The live-backend preflight and both the maintenance-lock and `fsne.exe` write-probe refusal paths were verified. This validation did not install a published update or change the user's registered shortcuts. Windows 11 remains unverified.

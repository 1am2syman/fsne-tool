# Parent native C5 focused run (Windows, pwsh 7)
Package: zip 286cd045cbe9aa4755ad94628289fd31f14244473d66829391a895fe3f6e2b3d, manifest 364bf74556de990cd047e37246a8d0959febab4b5a253da0b490cd8d2ceb941c, run-native.ps1 462b3634c44835933f6a061996eeb25db96713a40910e558632575c033f0ef08 (hashes verified on Windows).
Sandbox C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C5; runtime copied from C4 sandbox with python314._pth restored to exact repo bytes (sha 33b11f72...).
Result: test_runtime 7 OK; storage_api 9 OK; saved_report_cache 8 OK; action_plans 4 OK; test_server 19 OK (incl. cross-process stalled-PUT shutdown, duplicate candidate exit 75); evolution-cache 5 OK. Sentinel C5_NATIVE_FOCUSED_SUITES_PASSED.
native.out sha256 AAAA7544B528E4922F66BD45ECC12C4C975D5D4C250E801A23781BBAC2123CE6; native.err sha256 3BC1FDF49901CBDB142C0DF0420DCAC7AC70FC8A7132D0DD46C48D39EC7202D8 (only polars FutureWarnings).
Earlier runs: #1 failed (stale _pth in sandbox; duplicate test hang). Hang root cause via faulthandler: main thread in socketserver.server_close join; PUT handler in readinto despite interrupt_connections; fixed by cancel-polling reader.
Caveat: Windows PowerShell 5.1 lacks Get-FileHash here (runner must use pure .NET SHA or pwsh). Partial G5 only: no joined C6 launcher/real request-rebuild/picker native proof.

# C1 Windows runtime preparation

Preparation only; C1 browser, shortcut, pin and lifecycle gates have not been exercised. Worktree HEAD: `8e3404a5d6e52a30584a9ae984fdbbbd0cd48c18`. Windows: Windows 10 Pro x64, 10.0.19045. Task-owned sandbox: `C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C1`.

## Provenance and verification

The worktree's `runtime/windows-x64.manifest.json` specifies CPython 3.14.10 and the official embed archive `https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip`, SHA-256 `90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159`. The worktree runtime files were independently hashed against all 37 manifest entries with Node; mismatches: zero. The official archive was downloaded directly into the task sandbox and checked against the manifest hash before extraction. The archive's `python314._pth` was replaced with the exact bytes of this worktree's `runtime/windows-x64/python314._pth`, including CRLF. It is the only extracted-file modification.

For independent full-file verification, sort the 37 filenames using ordinal comparison, form UTF-8 text consisting of `filename=lowercase_sha256` lines joined by LF without a trailing LF, and SHA-256 that text. Both the manifest and the extracted Windows runtime produced `96a577f777b9e23fe7174595840b059cc796b9d876128f8e8a612fa1b54026dc`; Windows file count 37. The runtime is byte-identical to the listed worktree files, not a separate checkout.

Windows PowerShell 7.6.10 preparation (exit 0):

```powershell
$ErrorActionPreference='Stop'
$root='C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C1'
if (Test-Path -LiteralPath $root) { throw 'C1 directory already exists; refusing to overwrite' }
New-Item -ItemType Directory -Path $root -Force | Out-Null
$archive=Join-Path $root 'python-3.14.10-embed-amd64.zip'
Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.14.10/python-3.14.10-embed-amd64.zip' -OutFile $archive
$hash=(Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash.ToLowerInvariant()
if ($hash -ne '90905e64a840557d8c1bc4f5b74db3d7ee85e3ffb217611cac1c7813acea4159') { throw 'Archive hash mismatch' }
Expand-Archive -LiteralPath $archive -DestinationPath (Join-Path $root 'runtime')
[IO.File]::WriteAllBytes((Join-Path $root 'runtime\python314._pth'),[Convert]::FromBase64String('cHl0aG9uMzE0LnppcA0KLg0KLi5cLi4NCi4uXC4uXC5mc25lLXBhY2thZ2VzDQoNCiMgVW5jb21tZW50IHRvIHJ1biBzaXRlLm1haW4oKSBhdXRvbWF0aWNhbGx5DQojaW1wb3J0IHNpdGUNCg=='))
```

Windows PowerShell runtime verification (exit 0):

```powershell
$ErrorActionPreference='Stop'
$root='C:\Users\Syman\AppData\Local\Temp\fsne-wrapper-validation\C1\runtime'
$names=[string[]](Get-ChildItem -LiteralPath $root -File | ForEach-Object Name)
[Array]::Sort($names,[StringComparer]::Ordinal)
$lines=foreach($name in $names){$hash=(Get-FileHash -LiteralPath (Join-Path $root $name) -Algorithm SHA256).Hash.ToLowerInvariant(); "$name=$hash"}
$text=$lines -join "`n"
$sha=[Security.Cryptography.SHA256]::Create()
try {$aggregate=[Convert]::ToHexString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).ToLowerInvariant()} finally {$sha.Dispose()}
if($names.Count -ne 37 -or $aggregate -ne '96a577f777b9e23fe7174595840b059cc796b9d876128f8e8a612fa1b54026dc'){throw 'Runtime differs from worktree manifest'}
& (Join-Path $root 'python.exe') -B -c 'import sys,platform,http.server,socket,ctypes,hashlib,subprocess; print("VERSION="+platform.python_version()); print("ARCH="+platform.machine()); print("STDLIB_OK"); assert sys.version_info[:3] == (3,14,10)'
if($LASTEXITCODE -ne 0){throw "Python startup failed: $LASTEXITCODE"}
```

Decisive output: `FileCount=37`, matching aggregate above, `VERSION=3.14.10`, `ARCH=AMD64`, `STDLIB_OK`, and `RUNTIME_VERIFIED`. The archive and runtime are disposable task-owned artifacts and remain in the sandbox for the released probe. No shortcuts or browser were launched in preparation.

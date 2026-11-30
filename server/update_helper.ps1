# Private copy outside the checkout: the bundled Python runtime must exit first.
$ErrorActionPreference = 'Stop'
$job = $PSScriptRoot
$lease = $null
$batch = $null
$updated = $false
function Write-Result($status, $message) {
    @{status=$status; message=$message} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $job 'result.json') -Encoding UTF8
}
try {
    $config = Get-Content -LiteralPath (Join-Path $job 'config.json') -Raw | ConvertFrom-Json
    $lease = [IO.File]::Open((Join-Path (Split-Path $job) 'update.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    $parentProcess = [Diagnostics.Process]::GetProcessById([int]$config.parent)
    # Retain the process handle so PID reuse cannot satisfy the wait.
    $null = $parentProcess.Handle
    Set-Content -LiteralPath (Join-Path $job 'ready') -Value $PID
    if (-not $parentProcess.WaitForExit(120000)) {
        throw 'FSNE did not close within two minutes. Wait for publication to finish, then run update.bat.'
    }
    $env:FSNE_UPDATE_ROOT = $config.repo
    $env:FSNE_UPDATE_TARGET = $config.target
    $env:FSNE_UPDATE_HEAD = $config.head
    $env:FSNE_UPDATE_STATE = $config.state
    $env:FSNE_UPDATE_BACKUP = if ($config.backup) { '1' } else { '' }
    $env:FSNE_UPDATE_RESULT = Join-Path $job 'installed'
    $env:FSNE_NO_PAUSE = '1'
    $env:GIT_TERMINAL_PROMPT = '0'
    $env:GCM_INTERACTIVE = 'never'
    $batch = Start-Process -FilePath $env:ComSpec -ArgumentList '/d /c call update.bat --automatic' -WorkingDirectory $job -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $job 'update.log') -RedirectStandardError (Join-Path $job 'update-errors.log')
    # Windows PowerShell 5.1 needs a retained handle for a reliable ExitCode.
    $null = $batch.Handle
    if (-not $batch.WaitForExit(120000)) {
        throw 'The update is taking longer than expected. Check the update logs before trying again.'
    }
    if ($batch.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $env:FSNE_UPDATE_RESULT)) {
        throw 'The update did not finish. Close programs using the FSNE folder, then run update.bat again.'
    }
    $updated = $true
    Write-Result 'installed' 'Update installed. Restarting FSNE...'
    Get-ChildItem Env:FSNE_UPDATE_* | Remove-Item
    Remove-Item Env:FSNE_NO_PAUSE -ErrorAction SilentlyContinue
    # Inherit explicit storage overrides; otherwise reload live choices from settings.json.
    $runtime = if ($config.desktop) { 'runtime\windows-x64\pythonw.exe' } else { 'runtime\windows-x64\python.exe' }
    $python = Join-Path $config.repo $runtime
    Start-Process -FilePath $python -ArgumentList $config.commandLine -WorkingDirectory $config.repo -WindowStyle Hidden -RedirectStandardOutput (Join-Path $job 'restart.log') -RedirectStandardError (Join-Path $job 'restart-errors.log') | Out-Null
    $deadline = [DateTime]::UtcNow.AddSeconds(90)
    while ([DateTime]::UtcNow -lt $deadline) {
        try {
            $health = Invoke-RestMethod -Uri ('http://' + $config.host + ':' + $config.port + '/fsne/api/app') -TimeoutSec 2
            if ($health.app -eq 'fsne' -and $health.build -eq $config.target -and $health.instance -ne $config.instance -and $health.state -eq 'ready' -and $health.storage.runs_dir -eq $config.runsDir -and $health.storage.history_dir -eq $config.historyDir -and (-not $config.desktop -or $health.desktop_ready)) {
                Write-Result 'success' 'FSNE updated and restarted successfully.'
                exit 0
            }
        } catch { # Startup can briefly refuse connections.
        }
        Start-Sleep -Milliseconds 250
    }
    throw 'The update was installed, but FSNE did not confirm a successful restart. Open FSNE from its shortcut or run start-fsne.bat.'
} catch {
    $message = $_.Exception.Message
    Write-Result 'failed' $message
    if ([Environment]::UserInteractive) {
        Add-Type -AssemblyName System.Windows.Forms
        $title = if ($updated) { 'FSNE restart needs attention' } else { 'FSNE update needs attention' }
        [Windows.Forms.MessageBox]::Show(($message + "`n`nUpdate logs: " + $job), $title, 'OK', 'Warning') | Out-Null
    }
    exit 1
} finally {
    # Never kill Git mid-write or admit another helper while it still runs.
    if ($batch -and -not $batch.HasExited) { $batch.WaitForExit() }
    if ($lease) { $lease.Dispose() }
}

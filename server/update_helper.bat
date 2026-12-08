@echo off
setlocal DisableDelayedExpansion
rem Private copy outside the checkout: the bundled Python runtime must exit first.
rem Uses plain cmd.exe and standard Windows System32 tools only.
if defined SystemRoot set "PATH=%SystemRoot%\System32;%PATH%"

set "FSNE_JOB=%~dp0"
set "FSNE_LEASE_HELD="
set "FSNE_UPDATED="
set "FSNE_FAIL_REASON="

if not defined FSNE_UPDATE_ROOT (
    set "FSNE_FAIL_REASON=missing_config"
    goto finish_failed
)
if not defined FSNE_UPDATE_PARENT (
    set "FSNE_FAIL_REASON=missing_config"
    goto finish_failed
)
if not defined FSNE_UPDATE_RESULT set "FSNE_UPDATE_RESULT=%FSNE_JOB%installed"

rem Hold exclusive write access to ..\update.lock across parent wait and update.bat.
rem Release handle 9 before restarting FSNE so the new backend never inherits the lock.
(
    set "FSNE_LEASE_HELD=1"
    call :locked_update
) 9>>"%FSNE_JOB%..\update.lock"

if not defined FSNE_LEASE_HELD (
    echo Could not acquire update.lock; another update may already be running.
    exit /b 1
)

if defined FSNE_UPDATED goto finish_restart
goto finish_failed

:locked_update
>"%FSNE_JOB%ready" echo ready
set "FSNE_WAIT_OK="
for /L %%n in (1,1,120) do (
    if not defined FSNE_WAIT_OK (
        call :check_parent_gone
        if not errorlevel 1 (
            set "FSNE_WAIT_OK=1"
        ) else (
            ping -n 2 127.0.0.1 >nul
        )
    )
)
if not defined FSNE_WAIT_OK (
    set "FSNE_FAIL_REASON=parent_timeout"
    exit /b 1
)

set "FSNE_NO_PAUSE=1"
set "GIT_TERMINAL_PROMPT=0"
set "GCM_INTERACTIVE=never"
call "%FSNE_JOB%update.bat" --automatic >"%FSNE_JOB%update.log" 2>"%FSNE_JOB%update-errors.log"
if errorlevel 1 (
    set "FSNE_FAIL_REASON=update_failed"
    exit /b 1
)
if not exist "%FSNE_UPDATE_RESULT%" (
    set "FSNE_FAIL_REASON=update_failed"
    exit /b 1
)
set "FSNE_UPDATED=1"
exit /b 0

:check_parent_gone
if defined FSNE_UPDATE_PARENT_IMAGE (
    tasklist /fi "PID eq %FSNE_UPDATE_PARENT%" /fi "IMAGENAME eq %FSNE_UPDATE_PARENT_IMAGE%" /nh /fo csv 2>nul | find ",""%FSNE_UPDATE_PARENT%""," >nul
) else (
    tasklist /fi "PID eq %FSNE_UPDATE_PARENT%" /nh /fo csv 2>nul | find ",""%FSNE_UPDATE_PARENT%""," >nul
)
if not errorlevel 1 exit /b 1
if exist "%FSNE_UPDATE_ROOT%\.fsne-maintenance.lock" (
    (type nul>>"%FSNE_UPDATE_ROOT%\.fsne-maintenance.lock") 2>nul || exit /b 1
)
if exist "%FSNE_UPDATE_ROOT%\runtime\windows-x64\fsne.exe" (
    (type nul>>"%FSNE_UPDATE_ROOT%\runtime\windows-x64\fsne.exe") 2>nul || exit /b 1
)
if exist "%FSNE_UPDATE_ROOT%\runtime\windows-x64\python.exe" (
    (type nul>>"%FSNE_UPDATE_ROOT%\runtime\windows-x64\python.exe") 2>nul || exit /b 1
)
if exist "%FSNE_UPDATE_ROOT%\runtime\windows-x64\pythonw.exe" (
    (type nul>>"%FSNE_UPDATE_ROOT%\runtime\windows-x64\pythonw.exe") 2>nul || exit /b 1
)
if exist "%FSNE_UPDATE_ROOT%\runtime\windows-x64\python314.dll" (
    (type nul>>"%FSNE_UPDATE_ROOT%\runtime\windows-x64\python314.dll") 2>nul || exit /b 1
)
if exist "%FSNE_UPDATE_ROOT%\desktop\windows\FSNE.exe" (
    (type nul>>"%FSNE_UPDATE_ROOT%\desktop\windows\FSNE.exe") 2>nul || exit /b 1
)
exit /b 0

:finish_restart
set "FSNE_PYTHON=%FSNE_UPDATE_ROOT%\runtime\windows-x64\python.exe"
set "FSNE_UPDATE_ROOT="
set "FSNE_UPDATE_PARENT="
set "FSNE_UPDATE_PARENT_IMAGE="
set "FSNE_UPDATE_TARGET="
set "FSNE_UPDATE_HEAD="
set "FSNE_UPDATE_STATE="
set "FSNE_UPDATE_BACKUP="
set "FSNE_UPDATE_RESULT="
set "FSNE_NO_PAUSE="
if not exist "%FSNE_PYTHON%" goto finish_missing_runtime
"%FSNE_PYTHON%" -B "%FSNE_JOB%finish.py"
exit /b %ERRORLEVEL%

:finish_missing_runtime
>"%FSNE_JOB%result.json" echo {"status":"failed","message":"The update was installed, but the bundled Python runtime was not found to restart FSNE. Open FSNE from its shortcut or run start-fsne.bat."}
exit /b 1

:finish_failed
if not defined FSNE_FAIL_REASON set "FSNE_FAIL_REASON=update_failed"
if not defined FSNE_UPDATE_ROOT goto finish_failed_fallback
set "FSNE_PYTHON=%FSNE_UPDATE_ROOT%\runtime\windows-x64\python.exe"
if not exist "%FSNE_PYTHON%" goto finish_failed_fallback
"%FSNE_PYTHON%" -B "%FSNE_JOB%finish.py" --failed "%FSNE_FAIL_REASON%"
if exist "%FSNE_JOB%result.json" exit /b 1

:finish_failed_fallback
>"%FSNE_JOB%result.json" echo {"status":"failed","message":"The update did not finish. Close programs using the FSNE folder, then run update.bat again."}
exit /b 1

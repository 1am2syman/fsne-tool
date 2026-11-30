@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0"
if errorlevel 1 goto folder_error

if not exist "runtime\windows-x64\python.exe" goto runtime_error
if "%~1"=="" (
    "runtime\windows-x64\python.exe" -B -m desktop.registration --register
) else (
    "runtime\windows-x64\python.exe" -B -m desktop.registration %*
)
set "FSNE_EXIT=%errorlevel%"
popd
if "%FSNE_EXIT%"=="0" (
    if "%~1"=="" echo FSNE Desktop and Start Menu shortcuts are ready. Double-click FSNE to launch.
)
if not defined FSNE_NO_PAUSE pause
endlocal & exit /b %FSNE_EXIT%

:runtime_error
echo The bundled Windows Python runtime is missing. Restore the runtime folder
echo from a complete copy of this repository, then run register-fsne.bat again.
popd
if not defined FSNE_NO_PAUSE pause
endlocal & exit /b 1

:folder_error
echo Could not open the FSNE folder. Run register-fsne.bat from your repository folder.
if not defined FSNE_NO_PAUSE pause
endlocal & exit /b 1

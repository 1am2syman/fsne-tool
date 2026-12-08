@echo off
setlocal DisableDelayedExpansion
set "FSNE_AUTOMATIC="
set "FSNE_TARGET=@{u}"
if "%~1"=="--automatic" (
    set "FSNE_AUTOMATIC=1"
    set "FSNE_NO_PAUSE=1"
    set "FSNE_TARGET=%FSNE_UPDATE_TARGET%"
    if not defined FSNE_UPDATE_ROOT goto folder_error
    if not defined FSNE_UPDATE_TARGET goto folder_error
    if not defined FSNE_UPDATE_HEAD goto folder_error
    if not defined FSNE_UPDATE_STATE goto folder_error
    if not defined FSNE_UPDATE_RESULT goto folder_error
    pushd "%FSNE_UPDATE_ROOT%"
) else (
    pushd "%~dp0"
)
if errorlevel 1 goto folder_error

git --version >nul 2>&1
if errorlevel 1 goto git_error
if not exist ".git" goto repo_error

set "FSNE_LOCK_HELD="
set "FSNE_IMG_BUSY="
set "FSNE_STEP_OK="

rem Outer block is parsed completely in memory before Git can replace update.bat.
rem Inner block holds cmd write-redirection lock on .fsne-maintenance.lock without
rem any pause or exit /b inside the redirected block; handle 9 closes before pause
rem and final exit code propagation. No labels or goto below. Percent-expanded
rem update inputs are fixed before this block is parsed; mutable flags use if defined.
(
    (
        set "FSNE_LOCK_HELD=1"
        set "FSNE_STEP_OK=1"
        rem Zero-byte append probe BEFORE running the Python client so the client's
        rem own python.exe image cannot trigger a false refusal.
        if exist "runtime\windows-x64\python.exe" (
            (type nul>>"runtime\windows-x64\python.exe") 2>nul || set "FSNE_IMG_BUSY=python.exe"
        )
        if defined FSNE_IMG_BUSY (
            echo Could not obtain exclusive write access to runtime\windows-x64\python.exe.
            echo Use Quit FSNE or wait for startup to finish, then run update.bat again. Nothing was changed.
            set "FSNE_STEP_OK="
        )
        if defined FSNE_STEP_OK (
            if exist "runtime\windows-x64\fsne.exe" (
                (type nul>>"runtime\windows-x64\fsne.exe") 2>nul || set "FSNE_IMG_BUSY=fsne.exe"
            )
            if defined FSNE_IMG_BUSY (
                echo Could not obtain exclusive write access to runtime\windows-x64\fsne.exe.
                echo Use Quit FSNE or wait for startup to finish, then run update.bat again. Nothing was changed.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            if exist "runtime\windows-x64\pythonw.exe" (
                (type nul>>"runtime\windows-x64\pythonw.exe") 2>nul || set "FSNE_IMG_BUSY=pythonw.exe"
            )
            if defined FSNE_IMG_BUSY (
                echo Could not obtain exclusive write access to runtime\windows-x64\pythonw.exe.
                echo Use Quit FSNE or wait for startup to finish, then run update.bat again. Nothing was changed.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            if exist "runtime\windows-x64\python314.dll" (
                (type nul>>"runtime\windows-x64\python314.dll") 2>nul || set "FSNE_IMG_BUSY=python314.dll"
            )
            if defined FSNE_IMG_BUSY (
                echo Could not obtain exclusive write access to runtime\windows-x64\python314.dll.
                echo Use Quit FSNE or wait for startup to finish, then run update.bat again. Nothing was changed.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            if exist "desktop\windows\FSNE.exe" (
                (type nul>>"desktop\windows\FSNE.exe") 2>nul || set "FSNE_IMG_BUSY=FSNE.exe"
            )
            if defined FSNE_IMG_BUSY (
                echo Could not obtain exclusive write access to desktop\windows\FSNE.exe.
                echo Use Quit FSNE or wait for startup to finish, then run update.bat again. Nothing was changed.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            if exist "runtime\windows-x64\python.exe" (
                if exist "desktop\registration.py" (
                    "runtime\windows-x64\python.exe" -B -m desktop.registration --check-update-safe
                    if errorlevel 1 (
                        echo FSNE could not confirm that the backend has exited. Use Quit FSNE, then run update.bat again. Nothing was changed.
                        set "FSNE_STEP_OK="
                    )
                )
            )
        )
        if defined FSNE_STEP_OK if defined FSNE_AUTOMATIC (
            rem Recheck consent under the maintenance lock before changing files.
            "runtime\windows-x64\python.exe" -B -m server.updater
            if errorlevel 1 set "FSNE_STEP_OK="
            if defined FSNE_STEP_OK (
                git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" cat-file -e "%FSNE_TARGET%^{commit}" >nul 2>&1
                if errorlevel 1 set "FSNE_STEP_OK="
                for /f "delims=" %%i in ('git rev-parse HEAD') do if not "%%i"=="%FSNE_UPDATE_HEAD%" set "FSNE_STEP_OK="
            )
            if not defined FSNE_STEP_OK echo The app files changed since approval. Reopen FSNE and check for updates again.
        )
        if defined FSNE_STEP_OK (
            if exist ".git\index.lock" (
                tasklist /fi "imagename eq git.exe" 2>nul | find /i "git.exe" >nul
                if not errorlevel 1 (
                    echo Another Git command is using this folder. Wait for it to finish, then run update.bat again. Nothing was changed.
                    set "FSNE_STEP_OK="
                ) else (
                    del /f /q ".git\index.lock" >nul 2>&1
                )
            )
        )
        if defined FSNE_STEP_OK (
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" rev-parse --verify --quiet "@{u}" >nul 2>&1
            if errorlevel 1 (
                echo This copy is not following a published branch. Clone the repository again, then run update.bat. Nothing was changed.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK if not defined FSNE_AUTOMATIC (
            echo Checking for updates...
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" fetch --prune
            if errorlevel 1 (
                echo.
                echo Could not download updates. Check the internet connection, then run update.bat again. Nothing was changed.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            rem Ensure retired vendor/ and maintenance/provisioning locks are ignored even on older .gitignore checkouts,
            rem without passing explicit ignored pathspecs to git stash push --include-untracked.
            for /f "delims=" %%e in ('git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" rev-parse --git-path info/exclude') do (
                git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" check-ignore -q "vendor/" >nul 2>&1 || (
                    if not exist "%%~dpe" mkdir "%%~dpe" 2>nul
                    >>"%%~fe" echo.
                    >>"%%~fe" echo /vendor/
                )
                git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" check-ignore -q ".fsne-maintenance.lock" >nul 2>&1 || (
                    if not exist "%%~dpe" mkdir "%%~dpe" 2>nul
                    >>"%%~fe" echo.
                    >>"%%~fe" echo /.fsne-maintenance.lock
                )
                git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" check-ignore -q ".fsne-provisioning.lock" >nul 2>&1 || (
                    if not exist "%%~dpe" mkdir "%%~dpe" 2>nul
                    >>"%%~fe" echo.
                    >>"%%~fe" echo /.fsne-provisioning.lock
                )
            )
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" check-ignore -q ".fsne-maintenance.lock" >nul 2>&1 || set "FSNE_STEP_OK="
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" check-ignore -q ".fsne-provisioning.lock" >nul 2>&1 || set "FSNE_STEP_OK="
            if not defined FSNE_STEP_OK (
                echo Could not configure local Git excludes. Nothing was changed.
            )
        )
        if defined FSNE_STEP_OK (
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" status --porcelain >nul
            if errorlevel 1 (
                echo Could not inspect repository status. Nothing was changed.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            set "FSNE_LOCAL="
            for /f "delims=" %%i in ('git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" status --porcelain') do set "FSNE_LOCAL=1"
            if defined FSNE_AUTOMATIC if defined FSNE_LOCAL if not "%FSNE_UPDATE_BACKUP%"=="1" (
                echo Changed app files need backup approval. Reopen FSNE and check for updates again.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            echo Updating FSNE...
            if defined FSNE_LOCAL (
                git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" -c "user.name=FSNE updater" -c "user.email=fsne-updater@localhost" stash push --include-untracked --quiet -m "Set aside by update.bat" <nul
                if errorlevel 1 (
                    echo.
                    echo Update stopped while setting aside local files. Git may have saved a stash.
                    echo Close programs using files in the FSNE folder, then run update.bat again.
                    echo Use git stash list to inspect any saved local files.
                    set "FSNE_STEP_OK="
                ) else (
                    echo Files that differed from the published version were set aside in Git stash.
                )
            )
        )
        if defined FSNE_STEP_OK (
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" reset --hard --quiet "%FSNE_TARGET%" <nul
            if errorlevel 1 (
                echo.
                echo Update did not finish. Close programs using files in the FSNE folder, then run update.bat again.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" clean -fdxq -e "__pycache__/" -e "*.py[oc]" -- src server ui desktop <nul
            if errorlevel 1 (
                echo.
                echo Update did not finish. Close programs using files in the FSNE folder, then run update.bat again.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" status --porcelain >nul
            if errorlevel 1 (
                echo Could not verify repository status after update.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            set "FSNE_DIRTY="
            for /f "delims=" %%i in ('git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" status --porcelain') do set "FSNE_DIRTY=1"
            if defined FSNE_DIRTY (
                echo.
                echo The FSNE folder still differs from the published version:
                git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" status --short
                echo Close programs using these files, then run update.bat again.
                set "FSNE_STEP_OK="
            )
        )
        if defined FSNE_STEP_OK (
            echo.
            git -c "gc.auto=0" -c "maintenance.auto=false" -c "core.fsmonitor=false" --no-pager log -1 "--format=FSNE is up to date: %%h %%s"
            if defined FSNE_AUTOMATIC >"%FSNE_UPDATE_RESULT%" echo installed
        )
    ) 9>>".fsne-maintenance.lock"
    rem Lock handle 9 is now closed before printing launch guidance, pausing, or exiting.
    if not defined FSNE_LOCK_HELD (
        echo FSNE is still running or another update is active in this folder ^(or .fsne-maintenance.lock is inaccessible^).
        echo Use Quit FSNE, wait for it to exit, then run update.bat again. Nothing was changed.
    ) else (
        if defined FSNE_STEP_OK (
            echo Open FSNE from your shortcut or run start-fsne.bat.
        )
    )
    popd
    if not defined FSNE_NO_PAUSE pause
    if not defined FSNE_LOCK_HELD (
        endlocal
        exit /b 2
    ) else (
        if defined FSNE_STEP_OK (
            endlocal
            exit /b 0
        ) else (
            endlocal
            exit /b 1
        )
    )
)

rem Defensive fallback if the outer block ever falls through pre-Git.
if not defined FSNE_LOCK_HELD (
    echo FSNE is still running or another update is active in this folder ^(or .fsne-maintenance.lock is inaccessible^).
    echo Use Quit FSNE, wait for it to exit, then run update.bat again. Nothing was changed.
)
popd
if not defined FSNE_NO_PAUSE pause
endlocal & exit /b 2

:git_error
echo Git was not found. Install Git for Windows, then run update.bat again.
goto checkout_error

:repo_error
echo This folder is not a Git checkout. Use the cloned repository, not a ZIP download.

:checkout_error
popd
if not defined FSNE_NO_PAUSE pause
endlocal & exit /b 1

:folder_error
echo Could not open the FSNE folder. Run update.bat from your cloned repository.
if not defined FSNE_NO_PAUSE pause
endlocal & exit /b 1

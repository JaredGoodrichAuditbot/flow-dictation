@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================
echo  Flow - build app + make Windows installer
echo  Folder: %CD%
echo ============================================
echo.

REM --- Guard: must run from a real drive, not a \\wsl.localhost UNC path ---
echo %CD% | findstr /b /c:"\\" >nul
if not errorlevel 1 (
  echo ERROR: Running from a network/WSL path: %CD%
  echo Copy to a real drive first:  robocopy "%CD%" C:\flow /E  ^&  cd /d C:\flow
  echo.
  pause & exit /b 1
)

REM ===================== 1. Build the app (flow.exe) ==================== #
echo [1/2] Building the app with PyInstaller...
echo.
call build.bat
if errorlevel 1 (
  echo.
  echo App build failed - cannot make the installer. See errors above.
  pause & exit /b 1
)

if not exist "dist\flow\flow.exe" (
  echo ERROR: dist\flow\flow.exe was not produced. Aborting.
  pause & exit /b 1
)

REM ===================== 2. Make the installer ========================= #
echo.
echo [2/2] Building the Windows installer with Inno Setup...
echo.

call :find_iscc
if not defined ISCC (
  echo Inno Setup not found - downloading and installing it (per-machine, ~1 min)...
  set "ISINST=%TEMP%\innosetup-flow.exe"
  curl -L -o "!ISINST!" "https://jrsoftware.org/download.php/is.exe"
  if not exist "!ISINST!" (
    echo curl unavailable, trying PowerShell...
    powershell -NoProfile -Command "try { Invoke-WebRequest -Uri 'https://jrsoftware.org/download.php/is.exe' -OutFile '!ISINST!' } catch { exit 1 }"
  )
  if not exist "!ISINST!" ( echo Could not download Inno Setup. & pause & exit /b 1 )
  "!ISINST!" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP-
  call :find_iscc
)

if not defined ISCC (
  echo ERROR: Inno Setup compiler (ISCC.exe) still not found.
  echo Install it manually from https://jrsoftware.org/isdl.php then re-run.
  pause & exit /b 1
)

echo Using compiler: !ISCC!
"!ISCC!" installer.iss
if errorlevel 1 ( echo Installer compile failed. & pause & exit /b 1 )

echo.
echo ============================================
echo  ALL DONE
echo  Installer:  %CD%\Output\FlowSetup.exe
echo ============================================
echo Share FlowSetup.exe with anyone - they double-click to install.
echo.
pause
exit /b 0

:find_iscc
REM Note: %ProgramFiles(x86)% contains literal parens, so it must NOT appear
REM inside a for (...) block. Use plain if-exist checks instead.
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
exit /b 0

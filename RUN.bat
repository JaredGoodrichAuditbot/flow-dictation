@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"

echo ============================================
echo  Flow dictation - run/test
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

REM --- Make sure a compatible Python (3.10-3.12) is available ---
call :ensure_python || goto :err
echo Using Python: %PYCMD%
%PYCMD% --version
echo.

REM We never use "activate" or a bare "pip" - always the venv python by path.
set "VENV_PY=venv\Scripts\python.exe"

if not exist "%VENV_PY%" goto :make_venv
"%VENV_PY%" -c "import moonshine_voice, onnx_asr, llama_cpp, numpy, sounddevice, keyboard, pyperclip" >nul 2>nul
if not errorlevel 1 goto :run
echo Existing environment is broken - rebuilding it...
rmdir /s /q venv

:make_venv
echo === Creating environment ===
%PYCMD% -m venv venv || goto :err
echo === Installing dependencies (downloads ~1 GB, several minutes) ===
"%VENV_PY%" -m pip install --upgrade pip || goto :err
"%VENV_PY%" -m pip install -r requirements.txt || goto :err

:run
echo.
echo === Starting Flow ===  (first launch also downloads the speech model)
echo Hold RIGHT CTRL to dictate. Close this window to quit.
echo.
"%VENV_PY%" flow.py
echo.
echo (Flow exited.)
pause
exit /b 0

REM ===================================================================== #
REM  Find a usable Python; if none, download + install 3.12 silently.
REM ===================================================================== #
:ensure_python
call :find_python && exit /b 0
echo No compatible Python found (need 3.10-3.12).
echo Installing the latest supported Python (3.12) automatically...
echo.
call :install_python || ( echo Automatic install failed. & exit /b 1 )
call :find_python && exit /b 0
echo Python was installed but could not be located. Try restarting this script.
exit /b 1

:find_python
set "P312=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if exist "%P312%" (
  "%P312%" --version >nul 2>nul && ( set PYCMD="%P312%" & exit /b 0 )
)
for %%V in (3.12 3.11 3.10) do (
  py -%%V --version >nul 2>nul && ( set "PYCMD=py -%%V" & exit /b 0 )
)
python -c "import sys; sys.exit(0 if (3,10)<=sys.version_info<(3,13) else 1)" >nul 2>nul
if not errorlevel 1 ( set "PYCMD=python" & exit /b 0 )
exit /b 1

:install_python
set "PYVER=3.12.7"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-amd64.exe"
set "PYINST=%TEMP%\python-%PYVER%-flow.exe"
echo Downloading Python %PYVER% ...
curl -L -o "%PYINST%" "%PYURL%"
if not exist "%PYINST%" (
  echo curl unavailable, trying PowerShell...
  powershell -NoProfile -Command "try { Invoke-WebRequest -Uri '%PYURL%' -OutFile '%PYINST%' } catch { exit 1 }"
)
if not exist "%PYINST%" ( echo Download failed. & exit /b 1 )
echo Installing Python %PYVER% (per-user, no admin prompt, ~1 min) ...
"%PYINST%" /quiet InstallAllUsers=0 PrependPath=1 Include_launcher=1 Include_pip=1 Include_tcltk=1
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" ( exit /b 0 )
py -3.12 --version >nul 2>nul && exit /b 0
exit /b 1

:err
echo.
echo SETUP FAILED - see the error above.
echo.
pause
exit /b 1

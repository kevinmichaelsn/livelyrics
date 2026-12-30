@echo off
setlocal
cd /d "%~dp0"

set "FIRST=server.py"
set "SECOND=overlay.py"

rem --- 1. Is Python available? ---
set "PY=python"
%PY% --version >nul 2>&1 && goto :have_python
set "PY=py -3"
%PY% --version >nul 2>&1 && goto :have_python
echo Python was not found. Install it from https://www.python.org/downloads/
goto :fail

:have_python
if not exist requirements.txt (
    echo requirements.txt not found in "%CD%"
    goto :fail
)

rem --- 2. Is everything installed? --no-index means nothing gets downloaded ---
%PY% -m pip install --dry-run --no-index -r requirements.txt >nul 2>&1
if errorlevel 1 (
    echo Some requirements could not be verified:
    %PY% -m pip install --dry-run --no-index -r requirements.txt
    echo.
    echo To install them: %PY% -m pip install -r requirements.txt
    goto :fail
)

rem --- 3. Start both at once, without consoles; output is discarded ---
if not exist "%FIRST%" echo %FIRST% not found & goto :fail
if not exist "%SECOND%" echo %SECOND% not found & goto :fail
set "PYW=pythonw"
if "%PY%"=="py -3" set "PYW=pyw -3"
start "" /b %PYW% -u "%~dp0%FIRST%" >nul 2>&1
start "" /b %PYW% -u "%~dp0%SECOND%" %* >nul 2>&1
exit /b 0

:fail
rem no pause when hidden, or the invisible window would wait forever
if not defined SILENT pause
exit /b 1
@echo off
setlocal
cd /d "%~dp0"
set "PYARGS="

rem --- 1. Look for Python 3.10+ (same order as run.bat) ---
set "PY=python"
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && goto :have_python
set "PY=py"
set "PYARGS=-3"
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && goto :have_python
set "PYARGS="

rem --- 2. Offer to install it ---
echo Python 3.10 or newer was not found.
where winget >nul 2>&1 || goto :manual
choice /c YN /m "Install Python 3.13 now"
if errorlevel 2 goto :manual
winget install -e --id Python.Python.3.13 --override "/passive PrependPath=1 Include_launcher=1"
if errorlevel 1 goto :manual

rem This window still has the old PATH, so look in the install folders
for %%D in ("%LOCALAPPDATA%\Programs\Python\Python313" "%ProgramFiles%\Python313") do (
    if exist "%%~D\python.exe" set "PY=%%~D\python.exe" & goto :have_python
)
echo Python was installed. Close this window and run setup.bat again.
goto :end

:manual
echo Install Python from https://www.python.org/downloads/
echo Tick "Add python.exe to PATH", then run setup.bat again.
start "" https://www.python.org/downloads/
goto :fail

rem --- 3. Install the requirements ---
:have_python
if not exist requirements.txt goto :no_requirements
"%PY%" %PYARGS% -m pip --version >nul 2>&1 || "%PY%" %PYARGS% -m ensurepip --upgrade
"%PY%" %PYARGS% -m pip install -r requirements.txt
if errorlevel 1 goto :pip_failed
echo.
if exist setup_wizard.py (
    echo Opening Setup Wizard...
    "%PY%" %PYARGS% setup_wizard.py
    exit /b 0
)
echo Done. Double-click start.vbs to launch.
goto :end

:no_requirements
echo requirements.txt was not found next to setup.bat.
goto :fail

:pip_failed
echo.
echo Installing the requirements failed. See the error above.

:fail
pause
exit /b 1

:end
pause
exit /b 0

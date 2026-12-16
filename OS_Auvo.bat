@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
".venv\Scripts\python.exe" -c "import webview" >nul 2>&1
if errorlevel 1 goto setup
start "" ".venv\Scripts\pythonw.exe" "%~dp0desktop.py"
exit /b 0

:setup
echo Prepare a interface conforme o README.md e abra este arquivo novamente.
echo python -m venv .venv
echo .venv\Scripts\python.exe -m pip install -r requirements.txt
pause
exit /b 2

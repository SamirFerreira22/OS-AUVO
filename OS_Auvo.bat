@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

for %%P in (".venv\Scripts\python.exe" "py -3" "python") do (
    for /f "delims=" %%I in ('%%~P -X utf8 -c "import sys, webview; sys.exit(1) if sys.version_info < (3, 10) else print(sys.executable)" 2^>nul') do (
        if exist "%%~dpIpythonw.exe" (
            start "" "%%~dpIpythonw.exe" "%~dp0desktop.py" %*
            exit /b 0
        )
    )
)

echo Prepare a interface conforme o README.md e abra este arquivo novamente.
echo Se a pasta .venv veio de outro computador, renomeie-a antes de criar a sua.
echo python -m venv .venv
echo .venv\Scripts\python.exe -m pip install -r requirements.txt
pause
exit /b 2

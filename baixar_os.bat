@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if not errorlevel 1 goto virtual_env
)
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto python_launcher
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 goto python_path
echo Nao foi encontrado o Python. Instale o Python 3.10 ou superior.
pause
exit /b 2

:virtual_env
".venv\Scripts\python.exe" -u "%~dp0baixar_os.py" %*
goto finish

:python_launcher
py -3 -u "%~dp0baixar_os.py" %*
goto finish

:python_path
python -u "%~dp0baixar_os.py" %*

:finish
set "AUVO_EXIT_CODE=%ERRORLEVEL%"
echo.
if not "%AUVO_EXIT_CODE%"=="0" echo Houve erro ou interrupcao. Confira as mensagens acima.
pause
exit /b %AUVO_EXIT_CODE%

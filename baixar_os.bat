@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
where py >nul 2>&1
if not errorlevel 1 goto python_launcher
if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" goto bundled_python
echo Nao foi encontrado o Python. Instale o Python 3.10 ou superior.
echo Se ja estiver instalado, execute: python baixar_os.py
pause
exit /b 2

:python_launcher
py -3 -u "%~dp0baixar_os.py" %*
goto finish

:bundled_python
"%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -u "%~dp0baixar_os.py" %*

:finish
set "AUVO_EXIT_CODE=%ERRORLEVEL%"
echo.
if not "%AUVO_EXIT_CODE%"=="0" echo Houve erro ou interrupcao. Confira as mensagens acima.
pause
exit /b %AUVO_EXIT_CODE%

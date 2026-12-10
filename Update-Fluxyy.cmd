@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
if exist ".venv-pyside6\Scripts\python.exe" (
    ".venv-pyside6\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
    if not errorlevel 1 (
        ".venv-pyside6\Scripts\python.exe" -m core.source_updates
        goto result
    )
)
py -3.12 -c "import sys" >nul 2>&1
if not errorlevel 1 (
    py -3.12 -m core.source_updates
    goto result
)
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1
if not errorlevel 1 (
    python -m core.source_updates
    goto result
)
echo Для обновления нужен Python 3.10 или новее.
pause
exit /b 1

:result
set "RESULT=%ERRORLEVEL%"
pause
exit /b %RESULT%

@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0" || goto failed
set "VENV_PYTHON=%CD%\.venv-pyside6\Scripts\python.exe"

if not exist "app_qt.py" goto failed
if not exist "ui_qt\requirements.txt" goto failed
"%VENV_PYTHON%" -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1
if not errorlevel 1 goto dependencies

call :find_python
if not errorlevel 1 goto environment
echo Для конвертера нужен Python 3.12.
where.exe winget.exe >nul 2>&1
if errorlevel 1 goto manual
choice /C YN /M "Установить Python 3.12 через WinGet?"
if not "%ERRORLEVEL%"=="1" goto manual
winget install --id Python.Python.3.12 --exact --source winget
if errorlevel 1 goto manual
call :find_python
if errorlevel 1 goto manual

:environment
echo Создаю окружение конвертера...
call %BASE_PYTHON% -m venv ".venv-pyside6"
if errorlevel 1 goto failed

:dependencies
"%VENV_PYTHON%" -c "import importlib.util as u; import sys; sys.exit(not all(u.find_spec(n) for n in ('PySide6', 'PIL', 'mutagen', 'yt_dlp', 'pillow_heif')))" >nul 2>&1
if not errorlevel 1 goto launch
echo Устанавливаю зависимости проекта...
"%VENV_PYTHON%" -m pip install -r "ui_qt\requirements.txt"
if errorlevel 1 goto failed

:launch
"%VENV_PYTHON%" "app_qt.py"
if errorlevel 1 goto failed
exit /b 0

:find_python
set "BASE_PYTHON=py -3.12"
py -3.12 -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1
if not errorlevel 1 exit /b 0
for %%P in ("%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%ProgramFiles%\Python312\python.exe" "%ProgramFiles(x86)%\Python312-32\python.exe" python.exe) do (
    "%%~P" -c "import sys; sys.exit(sys.version_info[:2] != (3, 12))" >nul 2>&1
    if not errorlevel 1 (
        set "BASE_PYTHON="%%~P""
        exit /b 0
    )
)
exit /b 1

:manual
echo Установите Python 3.12 с https://www.python.org/downloads/windows/
echo После установки откройте Start-Converter-Qt.cmd снова.
pause
exit /b 1

:failed
echo.
echo Запуск не удался. Сообщение об ошибке осталось выше.
pause
exit /b 1

@echo off
set "CONVERTER_TK_PYTHON=%~dp0..\.venv\Scripts\pythonw.exe"
"%~dp0..\.venv\Scripts\python.exe" -c "import tkinter, PIL" >nul 2>nul
if errorlevel 1 set "CONVERTER_TK_PYTHON=%~dp0..\.venv-pyside6\Scripts\pythonw.exe"
start "" "%CONVERTER_TK_PYTHON%" "%~dp0converter.pyw"

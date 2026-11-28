@echo off
setlocal
if exist "%LOCALAPPDATA%\Python\bin\pythonw.exe" (
    start "" "%LOCALAPPDATA%\Python\bin\pythonw.exe" -B "%~dp0g_menu_editor.py"
    exit /b
)
where pyw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pyw.exe -3 -B "%~dp0g_menu_editor.py"
    exit /b
)
where pythonw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pythonw.exe -B "%~dp0g_menu_editor.py"
    exit /b
)
echo Install Python 3.10 or later with Tkinter, then run this file again.
pause
exit /b 1
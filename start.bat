@echo off
rem Double-click to start the Paper Trading Terminal. It opens in its own window; close that window to stop it.
title Paper Trading Terminal
cd /d "%~dp0"

rem Find Python 3.11 or newer: the "py" launcher first, then "python".
set "PY="
py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=py -3"
if not defined PY (python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul && set "PY=python")
if not defined PY (
    echo Python 3.11 or newer isn't installed.
    echo.
    echo Opening the download page. Run the installer and tick "Add python.exe to PATH",
    echo then double-click start.bat again.
    start "" https://www.python.org/downloads/
    pause
    exit /b 1
)

set "FIRST="
if not exist ".venv\Scripts\python.exe" (
    echo First start: installing what the terminal needs. This takes a minute or two...
    %PY% -m venv .venv || goto failed
    set "FIRST=1"
)
rem Install on the first start, and again whenever an update needs something new.
".venv\Scripts\python.exe" -c "import streamlit, webview, anthropic" >nul 2>nul || (
    ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto failed
)
if defined FIRST (
    rem A desktop shortcut, so next time it's one double-click from the desktop.
    powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop') + '\Paper Trading Terminal.lnk'); $s.TargetPath = '%~dp0start.bat'; $s.WorkingDirectory = '%~dp0'; $s.WindowStyle = 7; $s.IconLocation = '%~dp0assets\icon.ico'; $s.Save()" >nul 2>nul
    echo Added a "Paper Trading Terminal" shortcut to your desktop.
)

rem Open the terminal in its own window. pythonw runs it without this black window.
start "" ".venv\Scripts\pythonw.exe" app.py
exit /b

:failed
echo.
echo Setup failed. Check your internet connection, then double-click start.bat again.
echo If it keeps failing, delete the .venv folder and try once more.
pause
exit /b 1

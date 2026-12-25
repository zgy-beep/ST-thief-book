@echo off
chcp 65001 >nul
title ST-Thief-Desktop-Bar
cd /d "%~dp0src"
rem Tray + hotkey helper: Ctrl+Alt+B boss key / Ctrl+B recall / Ctrl+H hide (tray left-click toggles too)
rem Prefer the py launcher (usually ships tkinter); fall back to python.
rem Keep this file ASCII-only: non-ASCII comment lines get re-parsed as commands under some code pages.
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
if exist "%~dp0src\desktop_bar\hotkey.py" (
    start "" pythonw -u -m desktop_bar.hotkey --listen
)
%PY% -u -m desktop_bar
if %errorlevel% neq 0 (
    echo.
    echo ===================================================
    echo  [Error] Python script exited unexpectedly.
    echo  Please check if Python 3 with tkinter is installed and in PATH.
    echo ===================================================
    echo.
    pause
)

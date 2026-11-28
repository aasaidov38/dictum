@echo off
rem Запуск Dictum без чёрного окна. Настройки и журнал — в %APPDATA%\dictum.
setlocal
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
    >&2 echo Нет виртуального окружения: запустите install.ps1 в папке проекта.
    exit /b 1
)
start "" /d "%~dp0." "%~dp0.venv\Scripts\pythonw.exe" -m dictum.daemon serve
exit /b %errorlevel%

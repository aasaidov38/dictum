@echo off
chcp 65001 >nul
title Dictum - настройка ключа
cd /d "%~dp0"
echo Запускаю мастер настройки...
echo.
python -m dictum.setup_wizard
echo.
echo Готово. Окно можно закрыть.
pause >nul

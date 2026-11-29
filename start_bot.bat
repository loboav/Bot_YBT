@echo off
chcp 65001 > nul
cd /d "%~dp0"
echo Запуск JoinTracker (@joinledger_bot)...
.venv\Scripts\python.exe main.py
pause

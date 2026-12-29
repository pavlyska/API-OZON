@echo off
title API OZON
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" set "PATH=%CD%\.venv\Scripts;%PATH%"
python -m uvicorn main:app --host 127.0.0.1 --port 8765
pause

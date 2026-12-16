@echo off
chcp 65001 >nul
title JXC Server
cd /d "%~dp0"
set "PY=C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe"
"%PY%" -c "import fastapi" 2>nul || "%PY%" -m pip install -r requirements.txt --disable-pip-version-check
"%PY%" server.py
pause

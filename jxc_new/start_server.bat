@echo off
rem Modified in PSI 2.7.1-local (2026-12-16). See CHANGELOG.md.
setlocal
chcp 65001 >nul
title JXC Server
pushd "%~dp0" || exit /b 1
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist "..\.venv\Scripts\python.exe" set "PY=..\.venv\Scripts\python.exe"
if not defined PY if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "PY=%VIRTUAL_ENV%\Scripts\python.exe"
if defined PY goto check
py -3 -c "import sys; sys.exit(sys.version_info[:2] < (3,11))" >nul 2>&1
if errorlevel 1 goto python
py -3 -m venv .venv || goto failed
goto created
:python
python -c "import sys; sys.exit(sys.version_info[:2] < (3,11))" >nul 2>&1 || goto required
python -m venv .venv || goto failed
:created
set "PY=.venv\Scripts\python.exe"
:check
"%PY%" -c "import sys; sys.exit(sys.version_info[:2] < (3,11))" || goto required
"%PY%" -c "import fastapi, uvicorn, openpyxl, psycopg2, redis, rq, apscheduler, multipart, argon2; from pydantic import TypeAdapter" >nul 2>&1
if not errorlevel 1 goto run
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt || goto failed
:run
"%PY%" start_local.py
if errorlevel 1 goto failed
popd
exit /b 0
:required
echo Please install Python 3.11 or newer and use a compatible virtual environment.
:failed
popd
pause
exit /b 1

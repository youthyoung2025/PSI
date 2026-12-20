@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title PSI 100-user local test
pushd "%~dp0jxc_new" || exit /b 1
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist "..\.venv\Scripts\python.exe" set "PY=..\.venv\Scripts\python.exe"
if not defined PY if exist "venv\Scripts\python.exe" set "PY=venv\Scripts\python.exe"
if not defined PY if exist "..\venv\Scripts\python.exe" set "PY=..\venv\Scripts\python.exe"
if not defined PY if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "PY=%VIRTUAL_ENV%\Scripts\python.exe"
if not defined PY goto setup
set "JXC_DB_DSN="
set "JXC_ADMIN_PASSWORD="
set "PGPASSWORD="
set "REDIS_URL="
set "REDIS_PASSWORD="
set "RQ_REDIS_URL="
"%PY%" -I -B -c "import sys; sys.exit(sys.prefix == sys.base_prefix or sys.version_info[:2] < (3,11))" >nul 2>&1
if errorlevel 1 goto setup
"%PY%" -I -B -c "import uvicorn, fastapi, pydantic, openpyxl, argon2" >nul 2>&1
if errorlevel 1 goto setup
:choose_log
set "LOG=..\PSI-load-100-%RANDOM%-%RANDOM%-%RANDOM%.log"
if exist "%LOG%" goto choose_log
"%PY%" -I -B -c "import pathlib,sys; pathlib.Path(sys.argv[1]).touch(exist_ok=False)" "%LOG%"
if errorlevel 1 goto no_log
echo Running a local test on a new temporary database.
echo Test results will be saved in "%LOG%".
"%PY%" -I -B -c "import httpx" >nul 2>&1
if not errorlevel 1 goto psutil
echo Installing httpx in the virtual environment.
"%PY%" -I -m pip --isolated --require-virtualenv --disable-pip-version-check --no-input install --no-user "httpx>=0.27,<1" >>"%LOG%" 2>&1
if errorlevel 1 goto failed
:psutil
"%PY%" -I -B -c "import psutil" >nul 2>&1
if not errorlevel 1 goto run
echo Installing psutil in the virtual environment.
"%PY%" -I -m pip --isolated --require-virtualenv --disable-pip-version-check --no-input install --no-user "psutil>=5.9,<8" >>"%LOG%" 2>&1
if errorlevel 1 goto failed
:run
"%PY%" -I -B -X utf8 -u "..\tools\load_100.py" --sync FULL --sales100 >>"%LOG%" 2>&1
if errorlevel 1 goto failed
"%PY%" -I -B -X utf8 "..\tools\read_load.py" "%LOG%"
if errorlevel 1 goto failed
echo Test passed. The log is in the project folder at "%LOG%".
popd
pause
exit /b 0
:setup
echo Run jxc_new\start_server.bat first to set up the application and its virtual environment.
goto done
:no_log
echo Cannot create a new log in the project folder. Check write access.
goto done
:failed
type "%LOG%"
echo Test failed. See "%LOG%" for details.
:done
popd
pause
exit /b 1

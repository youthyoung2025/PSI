@echo off
setlocal EnableExtensions DisableDelayedExpansion
chcp 65001 >nul
title PSI - Inventory check
pushd "%~dp0jxc_new" || exit /b 1
set "PY="
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist "..\.venv\Scripts\python.exe" set "PY=..\.venv\Scripts\python.exe"
if not defined PY if exist "venv\Scripts\python.exe" set "PY=venv\Scripts\python.exe"
if not defined PY if exist "..\venv\Scripts\python.exe" set "PY=..\venv\Scripts\python.exe"
if not defined PY if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "PY=%VIRTUAL_ENV%\Scripts\python.exe"
if defined PY goto run
py -3 -I -B -X utf8 "..\tools\check_stock.py"
if not errorlevel 9009 goto finish
set "PY=python"
:run
"%PY%" -I -B -X utf8 "..\tools\check_stock.py"
:finish
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" echo 核对完成。仍请检查上面的待复核提示。
if "%RC%"=="1" echo 发现账实差异。请保留备份，按原单复核。
if not "%RC%"=="0" if not "%RC%"=="1" echo 无法读取，请检查本机数据库路径及 Python 环境。
popd
pause
exit /b %RC%

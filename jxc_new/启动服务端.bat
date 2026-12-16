@echo off
chcp 65001 >nul
title 进销存服务端
"C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe" "%~dp0server.py"
pause

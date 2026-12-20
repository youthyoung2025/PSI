@echo off
rem Modified in PSI 2.7.2-local (2026-12-16). See CHANGELOG.md.
call "%~dp0start_server.bat" --lan
exit /b %errorlevel%

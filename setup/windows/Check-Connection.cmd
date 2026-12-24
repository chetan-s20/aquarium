@echo off
setlocal
cd /d "%~dp0"
node check-connection.mjs
pause

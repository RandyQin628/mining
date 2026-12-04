@echo off
chcp 65001 >nul
cd /d "%~dp0"
set ALL_PROXY=
set HTTP_PROXY=
set HTTPS_PROXY=
"%~dp0.venv\Scripts\python.exe" "%~dp0run_mineshield.py"

@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3.11 -m venv .venv
if errorlevel 1 exit /b 1
fc /b requirements.lock .venv\installed.lock >nul 2>&1
if errorlevel 1 (
  .venv\Scripts\python.exe -m pip install -r requirements.lock
  if errorlevel 1 exit /b 1
  copy /y requirements.lock .venv\installed.lock >nul
)
.venv\Scripts\python.exe capture.py %*

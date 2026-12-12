@echo off
rem Strata Qwen4-35B-A3B (q4_lite local build) - start the API server + web UI.
rem Engine : E:\Strata-data\Strata-V100-build-q4lite\strata.exe
rem Config : E:\Strata-data\ab-test\qwen4-35b-a3b-v100-prod-q4lite.json
rem Opens  : http://127.0.0.1:8092  (OpenAI-compatible API at /v1)
rem Note   : port 8092 keeps the old 8080 service untouched; edit PORT below to switch.
title Strata Qwen4-35B (q4_lite)
set "PY=E:\Strata-data\terminal\current\python\python.exe"
set "ROOT=E:\Strata-data\Strata-V100-git"
set "CFG=E:\Strata-data\ab-test\qwen4-35b-a3b-v100-prod-q4lite.json"
set "PORT=8092"

if not exist "%PY%" (
  echo [ERROR] python not found: "%PY%"
  pause
  exit /b 1
)
if not exist "%CFG%" (
  echo [ERROR] config not found: "%CFG%"
  pause
  exit /b 1
)

rem stop a previous instance first (same port)
for /f "tokens=5" %%P in ('netstat -ano ^| findstr /c:"LISTENING" ^| findstr /c:":%PORT% "') do (
  echo [cleanup] stopping old process PID %%P ...
  taskkill /F /T /PID %%P >nul 2>&1
)
tasklist /FI "IMAGENAME eq strata.exe" 2>nul | findstr /i "strata.exe" >nul && (
  echo [cleanup] stopping leftover strata.exe ...
  taskkill /F /IM strata.exe >nul 2>&1
)
timeout /t 2 /nobreak >nul

echo [start] Qwen4-35B-A3B UD-Q4_K_S, q4_lite local engine
echo         web UI + API: http://127.0.0.1:%PORT%/
echo         close this window or run the stop script to stop.
echo.
cd /d "%ROOT%"
"%PY%" serve\server.py --engine strata --config "%CFG%" --port %PORT% --open
if errorlevel 1 (
  echo.
  echo [ERROR] server exited with an error - see the message above.
)
pause

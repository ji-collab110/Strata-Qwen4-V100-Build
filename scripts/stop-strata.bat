@echo off
rem Stop the q4_lite engine and its API server (port 8092).
rem Only touches this launcher's instance - the old 8080 service is left alone.
title Stop Strata
set "PORT=8092"

for /f "tokens=5" %%P in ('netstat -ano ^| findstr /c:"LISTENING" ^| findstr /c:":%PORT% "') do (
  echo [stop] API server PID %%P on port %PORT%
  taskkill /F /T /PID %%P >nul 2>&1
)
tasklist /FI "IMAGENAME eq strata.exe" 2>nul | findstr /i "strata.exe" >nul && (
  echo [stop] strata.exe
  taskkill /F /IM strata.exe >nul 2>&1
)
timeout /t 1 /nobreak >nul
echo [done] Strata (q4_lite, port %PORT%) stopped.
timeout /t 2 /nobreak >nul

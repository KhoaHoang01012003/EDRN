@echo off
setlocal EnableExtensions EnableDelayedExpansion
set "SCRIPT_DIR=%~dp0"
set "PS1=%SCRIPT_DIR%scripts\run_web_ui.ps1"

if not exist "!PS1!" goto missing

echo [1/2] Cleaning old Web UI processes...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='SilentlyContinue'; $targets = Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -and $_.CommandLine -match 'web_app.py') -or ($_.Name -eq 'powershell.exe' -and $_.CommandLine -match 'run_web_ui.ps1') }; foreach($p in $targets){ try { Stop-Process -Id $p.ProcessId -Force -ErrorAction Stop; Write-Output ('Stopped PID ' + $p.ProcessId) } catch {} }"

echo [2/2] Starting Web UI...
powershell -NoProfile -ExecutionPolicy Bypass -File "!PS1!" %*
set "CODE=%ERRORLEVEL%"
if not "%CODE%"=="0" (
  echo.
  echo Web UI exited with error code %CODE%.
  pause
)
exit /b %CODE%

:missing
echo Missing script: !PS1!
pause
exit /b 1

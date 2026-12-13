@echo off
setlocal
cd /d "%~dp0"
title UniFetch
if exist "dist\UniFetch\runtime\bin\java.exe" (
  call "dist\UniFetch\Start UniFetch.cmd"
  exit /b
)
if exist "runtime\bin\java.exe" (
  "runtime\bin\java.exe" -jar UniFetch.jar --open
) else (
  if not exist "build\UniFetch.jar" powershell.exe -NoProfile -File ".\Build.ps1"
  if not exist "build\UniFetch.jar" goto error
  java -jar "build\UniFetch.jar" --open
)
if not errorlevel 1 exit /b 0
:error
echo UniFetch could not start. Check the message above.
pause

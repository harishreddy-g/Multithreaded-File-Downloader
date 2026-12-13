@echo off
setlocal
cd /d "%~dp0"
title UniFetch - Trusted network only
if exist "dist\UniFetch\runtime\bin\java.exe" (
  call "dist\UniFetch\Share on Wi-Fi.cmd"
  exit /b
)
echo Use this only on a private network you trust.
echo Anyone with the access link can read and remove the entire shared library.
echo The connection uses plain HTTP. Do not forward this port to the internet.
echo Close this window when you have finished sharing.
echo.
echo Local network addresses on this computer
powershell.exe -NoProfile -Command "Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' } | Format-Table InterfaceAlias,IPAddress"
echo Enter the IPv4 address next to your connected Wi-Fi or Ethernet adapter.
echo Leave it empty to exit.
if not exist "runtime\bin\java.exe" (
  echo Run the portable version of UniFetch for this shortcut.
  pause
  exit /b 1
)
powershell.exe -NoProfile -Command "$addr=Read-Host 'IPv4 address'; if (!$addr) {exit}; if ($addr -notmatch '^\d{1,3}(\.\d{1,3}){3}$') {throw 'Invalid address'}; & '.\runtime\bin\java.exe' ('-Dunifetch.bind=' + $addr) '-Dunifetch.home=.unifetch-shared' '-jar' 'UniFetch.jar' '--open'"
if errorlevel 1 pause

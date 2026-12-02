@echo off
setlocal
cd /d "%~dp0.." || exit /b 1
if not exist ".venv-cs\Scripts\python.exe" (
  echo Python .venv-cs tidak ditemukan. Jalankan scripts\cs-setup.ps1 dahulu.
  exit /b 1
)
where pm2.cmd >nul 2>nul || (
  echo Pasang PM2 dahulu dengan npm.cmd install --global pm2
  exit /b 1
)
call pm2.cmd start ecosystem.customer-service.config.js || exit /b 1
powershell.exe -NoProfile -Command "$ErrorActionPreference='Stop'; $dir=(Get-Location).Path; $shell=New-Object -ComObject WScript.Shell; $file=Join-Path ([Environment]::GetFolderPath('Startup')) 'Vanillate Customer Service.lnk'; $s=$shell.CreateShortcut($file); $s.TargetPath=(Get-Command pm2.cmd).Source; $s.Arguments='start ecosystem.customer-service.config.js'; $s.WorkingDirectory=$dir; $s.WindowStyle=7; $s.Save()"
if errorlevel 1 exit /b 1
echo Autostart Vanillate Customer Service dan tunnel aktif saat login Windows.
echo Cek dengan: pm2.cmd status

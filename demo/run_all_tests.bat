@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo   LTM20 - CHAY TOAN BO BO KIEM THU (44 CA)
echo ============================================
powershell -NoProfile -Command ^
  "$srv = Start-Process python -ArgumentList 'manager_server.py --host 127.0.0.1 --port 9004 --nogui' -PassThru -WindowStyle Hidden; " ^
  "Start-Sleep -Seconds 1.5; " ^
  "python test_ltm20.py --host 127.0.0.1 --port 9004; " ^
  "python members\01_duong_bao_duy\test_core.py --host 127.0.0.1 --port 9004; " ^
  "Stop-Process -Id $srv.Id -Force -ErrorAction SilentlyContinue"
pause

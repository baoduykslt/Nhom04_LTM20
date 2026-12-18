@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo   LTM20 - KHOI DONG MAY QUAN LY (NHOM 04)
echo ============================================
python manager_server.py --host 0.0.0.0 --port 9004
if errorlevel 1 pause

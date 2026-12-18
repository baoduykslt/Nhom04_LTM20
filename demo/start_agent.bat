@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================
echo   LTM20 - KHOI DONG TAC TU (AGENT)
echo ============================================
set "AGENT_NAME=M01"
set /p "AGENT_NAME=Nhap ma may (Enter de chon mac dinh M01): "
echo Dang tim May quan ly trong mang LAN (--find) va ket noi voi ten %AGENT_NAME%...
python agent_app.py --find --port 9004 --name "%AGENT_NAME%"
if errorlevel 1 pause

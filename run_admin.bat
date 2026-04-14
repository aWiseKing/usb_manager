@echo off
:: 检查是否以管理员权限运行
net session >nul 2>&1
if %errorLevel% == 0 (
    echo Administrator privileges confirmed.
    goto run
) else (
    echo Requesting administrator privileges...
    powershell -Command "Start-Process cmd -ArgumentList '/c %~dp0run_admin.bat' -Verb RunAs"
    exit /b
)

:run
cd /d "%~dp0"
echo Starting USB Manager...
python usb_manager.py
pause

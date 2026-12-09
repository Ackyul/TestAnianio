@echo off
title Binance Futuros Signal Lab
cd /d "%~dp0"
echo ============================================================
echo   Iniciando Binance Futuros Signal Lab...
echo   NO cierres esta ventana mientras uses la pagina.
echo   URL: http://127.0.0.1:8000
echo ============================================================
start "" /b cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8000"
".venv\Scripts\python.exe" run.py
pause

@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo [SpriteFlow Studio] 正在启动本地工作台: http://127.0.0.1:8865
start "" cmd /c "timeout /t 2 /nobreak >nul & start http://127.0.0.1:8865"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8865
pause

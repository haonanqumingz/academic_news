@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在启动 研讯 · Lab Brief (http://127.0.0.1:18764/) ...
echo 关闭此窗口将停止服务。
.\.venv\Scripts\python.exe team.py --include-group
pause

@echo off
setlocal
chcp 65001 >nul
title CrashLens
pushd "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "PY=python"
if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
"%PY%" -c "import streamlit, cv2, imageio_ffmpeg" >nul 2>&1
if errorlevel 1 set "PY=python"
set "URL=http://127.0.0.1:8518"
"%PY%" -c "import urllib.request as u; assert u.build_opener(u.ProxyHandler({})).open('%URL%/_stcore/health',timeout=1).read(16).strip()==b'ok'" >nul 2>&1
if not errorlevel 1 (
    echo CrashLens 已运行 %URL%
    start "" "%URL%"
    goto done
)
echo 正在启动 CrashLens，请保持此窗口开启。按 Ctrl+C 停止。
echo %URL%
start "" /b "%PY%" -c "import time,webbrowser,urllib.request as u; http=u.build_opener(u.ProxyHandler({})); exec('for i in range(90):\n try:\n  if http.open(\'%URL%/_stcore/health\',timeout=.5).read(16).strip()==b\'ok\': webbrowser.open(\'%URL%\'); break\n except OSError: pass\n time.sleep(.4)')"
"%PY%" -m streamlit run dashboard.py --server.address=127.0.0.1 --server.port=8518 --browser.serverAddress=127.0.0.1 --browser.serverPort=8518 --server.headless=true --browser.gatherUsageStats=false
if errorlevel 1 (
    echo 启动失败，请检查 8518 端口和 README.md 中的环境配置。
    pause
)
:done
popd
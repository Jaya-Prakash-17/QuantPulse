@echo off
setlocal enabledelayedexpansion

REM QuantPulse V1 Safe One-Click Launcher (Windows, ARCH-001, AGENT-002, AGENT-005)
REM Strictly uses local .venv and pre-built frontend/dist/ on loopback 127.0.0.1:8000.

set "REPO_ROOT=%~dp0"
if "%REPO_ROOT:~-1%"=="\" set "REPO_ROOT=%REPO_ROOT:~0,-1%"
cd /d "%REPO_ROOT%"

set "VENV_PYTHON=%REPO_ROOT%\.venv\Scripts\python.exe"
if not exist "%VENV_PYTHON%" (
    echo [ERROR] Local virtual environment not found at "%VENV_PYTHON%".
    echo Please create .venv inside "%REPO_ROOT%" before launching QuantPulse.
    exit /b 1
)

if not exist "%REPO_ROOT%\frontend\dist\index.html" (
    echo [ERROR] Built frontend bundle not found at "%REPO_ROOT%\frontend\dist\index.html".
    echo Run "npm run build" inside frontend\ before starting QuantPulse.
    exit /b 1
)

REM Hard lock V1 execution mode to Paper Trading only (AGENT-005, PRD-001)
set "EXECUTION_MODE=PAPER_ONLY"

echo ============================================================================
echo  QuantPulse V1 -- PAPER MODE ONLY ^(127.0.0.1:8000^)
echo  Using local Python: %VENV_PYTHON%
echo ============================================================================

REM Launch browser after loopback port becomes ready
start "" /b "%VENV_PYTHON%" -m backend.app.core.launcher_helper

"%VENV_PYTHON%" -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --workers 1
endlocal

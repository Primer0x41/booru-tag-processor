@echo off
REM Standalone run script for Danbooru/e621 Tag List Processor
REM Automatically detects uv or falls back to standard Python.

cd /d "%~dp0"

REM 1. Detect uv first, fallback to standard python
where uv >nul 2>&1
if errorlevel 1 (
    where python >nul 2>&1
    if errorlevel 1 (
        echo =======================================================
        echo [ERROR] Neither 'uv' nor 'python' was found in your PATH.
        echo =======================================================
        echo.
        echo To run this application, you need to install Python or uv.
        echo.
        echo Option 1: Install uv - Recommended: Fast and Self-Managing
        echo Open PowerShell and run:
        echo   powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
        echo.
        echo Option 2: Install Python
        echo Download and install Python from: https://www.python.org/downloads/
        echo *IMPORTANT*: Make sure to check the box "Add Python to PATH" during installation.
        echo.
        pause
        exit /b 1
    )
    set USE_UV=0
) else (
    set USE_UV=1
)

REM 2. Setup virtual environment if missing or incomplete
set NEED_VENV=0
if not exist .venv set NEED_VENV=1
if "%USE_UV%"=="0" if not exist .venv\Scripts\pip.exe set NEED_VENV=1

if "%NEED_VENV%"=="1" (
    echo [INFO] Creating virtual environment .venv...
    if "%USE_UV%"=="1" (
        uv venv >nul 2>&1
        if errorlevel 1 (
            echo [ERROR] Failed to create virtual environment with uv.
            pause
            exit /b 1
        )
    ) else (
        python -m venv .venv >nul 2>&1
        if errorlevel 1 (
            echo [ERROR] Failed to create virtual environment with python -m venv.
            pause
            exit /b 1
        )
    )
)

REM 3. Install/sync dependencies only when venv was just created or --update is passed
set DO_SYNC=%NEED_VENV%
if /i "%~1"=="--update" set DO_SYNC=1

if "%DO_SYNC%"=="1" (
    echo [INFO] Synchronizing dependencies...
    if "%USE_UV%"=="1" (
        uv pip install -e . >nul 2>&1
        if errorlevel 1 (
            echo [ERROR] Dependency sync failed. Retrying in verbose mode to show error:
            uv pip install -e .
            pause
            exit /b 1
        )
    ) else (
        .venv\Scripts\pip install -e . >nul 2>&1
        if errorlevel 1 (
            echo [ERROR] Dependency sync failed. Retrying in verbose mode to show error:
            .venv\Scripts\pip install -e .
            pause
            exit /b 1
        )
    )
)

REM 4. Clear screen and run the processor
cls
if "%USE_UV%"=="1" (
    uv run --no-sync tagproc
) else (
    .venv\Scripts\tagproc
)

if errorlevel 1 (
    echo.
    echo [ERROR] The processor encountered an error during execution.
    pause
    exit /b 1
)

echo.
echo Processing complete.
pause
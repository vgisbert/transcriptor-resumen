@echo off
cd /d "%~dp0"
title Transcriptor y Resumen IA
echo ======================================================
echo        Lanzador - Transcriptor y Resumen IA
echo ======================================================
echo.

set "BACKEND_PORT=8005"
:: Respetar variables de entorno existentes (UV_CACHE_DIR, PIP_CACHE_DIR, HF_HOME, WHISPER_MODELS_DIR...)
:: Solo usar D:\Caches si el proyecto esta en D: (para hardlinks NTFS en la misma unidad) y D:\Caches existe
if /I "%~d0"=="D:" if exist "D:\Caches" (
    if not defined UV_CACHE_DIR set "UV_CACHE_DIR=D:\Caches\uv"
    if not defined PIP_CACHE_DIR set "PIP_CACHE_DIR=D:\Caches\pip"
)
if not defined WHISPER_MODELS_DIR if not defined ANTIGRAVITY_MODELS_DIR if exist "D:\Modelos" (
    set "ANTIGRAVITY_MODELS_DIR=D:\Modelos"
)
if not defined HF_HOME if not defined HF_HUB_CACHE if exist "D:\Modelos\huggingface" (
    set "HF_HOME=D:\Modelos\huggingface"
)

:: Anadir rutas estandar de Node.js y FFmpeg en Windows 10 a la sesion actual si existen
if exist "%ProgramFiles%\nodejs" set "PATH=%ProgramFiles%\nodejs;%PATH%"
if exist "%APPDATA%\npm" set "PATH=%APPDATA%\npm;%PATH%"
if exist "%LOCALAPPDATA%\Programs\ffmpeg\bin" set "PATH=%LOCALAPPDATA%\Programs\ffmpeg\bin;%PATH%"
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links" set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
if exist "C:\ffmpeg\bin" set "PATH=C:\ffmpeg\bin;%PATH%"
if exist "%~dp0bin" set "PATH=%~dp0bin;%PATH%"

:: 1. Liberar puerto del backend (8005) si quedo una instancia colgada
echo [1/5] Liberando puerto %BACKEND_PORT%...
for /f "tokens=5" %%a in ('netstat -aon 2^>nul ^| findstr :%BACKEND_PORT% ^| findstr LISTENING') do taskkill /f /pid %%a >nul 2>&1

:: 2. Verificacion y configuracion del entorno virtual Python (backend\.venv)
echo.
echo [2/5] Comprobando entorno de Python (backend\.venv)...
set "RECREAR_VENV=0"
if not exist "backend\.venv\Scripts\activate.bat" goto :recrear_venv
backend\.venv\Scripts\python.exe -c "import sys" >nul 2>&1
if errorlevel 1 goto :recrear_venv
echo Entorno virtual detectado.
goto :activar_y_revisar

:recrear_venv
set "RECREAR_VENV=1"
echo Creando entorno virtual aislado en backend\.venv...
if exist "backend\.venv" rmdir /s /q "backend\.venv" >nul 2>&1

where uv >nul 2>&1
if not errorlevel 1 (
    uv venv --python 3.12 backend\.venv
    if errorlevel 1 uv venv backend\.venv
) else (
    set "PYTHON_EXE="
    if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
    if "%PYTHON_EXE%"=="" if exist "%ProgramFiles%\Python312\python.exe" set "PYTHON_EXE=%ProgramFiles%\Python312\python.exe"
    if "%PYTHON_EXE%"=="" set "PYTHON_EXE=python"
    "%PYTHON_EXE%" -m venv backend\.venv
)
if errorlevel 1 (
    echo ERROR: No se pudo crear el entorno virtual en backend\.venv.
    pause
    exit /b 1
)

:activar_y_revisar
call backend\.venv\Scripts\activate.bat

if "%RECREAR_VENV%"=="1" goto :instalar_deps

backend\.venv\Scripts\python.exe -c "import fastapi, uvicorn, pyaudiowpatch, faster_whisper, google.generativeai, requests, numpy, websockets" >nul 2>&1
if errorlevel 1 goto :instalar_deps
echo [OK] Modulos criticos de Python verificados.
goto :seccion_node

:instalar_deps
echo Instalando dependencias selladas desde backend\requirements.txt...
where uv >nul 2>&1
if not errorlevel 1 (
    uv pip install --python backend\.venv\Scripts\python.exe -r backend\requirements.txt
) else (
    backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
)
if errorlevel 1 (
    echo ERROR: Fallo instalando las dependencias de Python.
    pause
    exit /b 1
)

:seccion_node
:: 3. Verificacion de dependencias del Frontend (Electron)
echo.
echo [3/5] Verificando Frontend (Electron)...
cd frontend

set "RUN_NODE_INSTALL=0"
if not exist "node_modules" set "RUN_NODE_INSTALL=1"
if not exist "node_modules\electron" set "RUN_NODE_INSTALL=1"
if exist "node_modules\electron" (
    if not exist "node_modules\electron\path.txt" (
        rmdir /s /q "node_modules\electron" >nul 2>&1
        set "RUN_NODE_INSTALL=1"
    )
)

if "%RUN_NODE_INSTALL%"=="1" (
    echo Instalando modulos de Node.js con pnpm/npm...
    where pnpm >nul 2>&1
    if not errorlevel 1 (
        call pnpm install
    ) else (
        call npm install --foreground-scripts
    )
    if errorlevel 1 (
        echo ERROR: No se pudo instalar Electron. Verifica Node.js/pnpm.
        cd ..
        pause
        exit /b 1
    )
) else (
    echo Modulos de Electron listos.
)

if not exist "node_modules\electron\dist\electron.exe" (
    echo [CORRECCION] Restaurando binario de Electron desde cache...
    powershell -Command "$zip = Get-ChildItem -Path $env:LOCALAPPDATA\electron\Cache -Recurse -Filter 'electron-*.zip' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if ($zip) { Expand-Archive -Path $zip.FullName -DestinationPath 'node_modules\electron\dist' -Force; [System.IO.File]::WriteAllText((Join-Path (Get-Location) 'node_modules\electron\path.txt'), 'electron.exe') }"
)
cd ..

:: 4. Comprobacion de GPU CUDA para Whisper
echo.
echo [4/5] Comprobando compatibilidad con GPU (CUDA)...
set "WHISPER_DEVICE=cpu"
set "WHISPER_COMPUTE_TYPE=int8"
backend\.venv\Scripts\python.exe backend\check_gpu.py >nul 2>&1
if %errorlevel%==0 (
    echo [GPU CUDA] Detectada. Whisper usara aceleracion por GPU.
    set "WHISPER_DEVICE=cuda"
    set "WHISPER_COMPUTE_TYPE=float16"
) else (
    echo [CPU] Whisper usara CPU ^(int8^).
)

:: 5. Arrancar Backend y Frontend Electron
echo.
echo [5/5] Iniciando Backend (puerto %BACKEND_PORT%) y Aplicacion Electron...
start "" /b cmd /c "call backend\.venv\Scripts\activate.bat && set BACKEND_PORT=%BACKEND_PORT%&& set WHISPER_DEVICE=%WHISPER_DEVICE%&& set WHISPER_COMPUTE_TYPE=%WHISPER_COMPUTE_TYPE%&& python backend\main.py"

cd frontend
call npm start
cd ..

echo.
echo Aplicacion cerrada. Deteniendo backend en puerto %BACKEND_PORT%...
for /f "tokens=5" %%a in ('netstat -aon 2^>nul ^| findstr :%BACKEND_PORT% ^| findstr LISTENING') do taskkill /f /pid %%a >nul 2>&1
exit /b 0

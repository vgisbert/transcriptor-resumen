@echo off
setlocal EnableExtensions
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

:: Anadir rutas estandar de Python, Node.js y FFmpeg en Windows 10 a la sesion actual si existen
if exist "%LOCALAPPDATA%\Programs\Python\Python312" set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"
if exist "%LOCALAPPDATA%\Programs\Python\Python311" set "PATH=%LOCALAPPDATA%\Programs\Python\Python311;%LOCALAPPDATA%\Programs\Python\Python311\Scripts;%PATH%"
if exist "%ProgramFiles%\nodejs" set "PATH=%ProgramFiles%\nodejs;%PATH%"
if exist "%LOCALAPPDATA%\Programs\nodejs" set "PATH=%LOCALAPPDATA%\Programs\nodejs;%PATH%"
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
echo [2/5] Comprobando entorno de Python ^(backend\.venv^)...
set "RECREAR_VENV=0"
if not exist "backend\.venv\Scripts\activate.bat" goto :recrear_venv
if not exist "backend\.venv\Scripts\python.exe" goto :recrear_venv
backend\.venv\Scripts\python.exe -c "import sys" >nul 2>&1
if errorlevel 1 goto :recrear_venv
echo Entorno virtual detectado.
goto :activar_y_revisar

:recrear_venv
set "RECREAR_VENV=1"
echo Creando entorno virtual aislado en backend\.venv...
if exist "backend\.venv" (
    rmdir /s /q "backend\.venv" >nul 2>&1
    if exist "backend\.venv" (
        timeout /t 2 /nobreak >nul 2>&1
        rmdir /s /q "backend\.venv" >nul 2>&1
    )
)

:: Intentar primero con uv si existe; si falla, caer automaticamente a python -m venv
where uv >nul 2>&1
if errorlevel 1 goto :recrear_venv_python
uv venv --python 3.12 backend\.venv
if not errorlevel 1 if exist "backend\.venv\Scripts\python.exe" goto :activar_y_revisar
uv venv backend\.venv
if not errorlevel 1 if exist "backend\.venv\Scripts\python.exe" goto :activar_y_revisar
echo [AVISO] uv venv fallo; reintentando con python -m venv...

:recrear_venv_python
set "PYTHON_EXE="
if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if "%PYTHON_EXE%"=="" if exist "%ProgramFiles%\Python312\python.exe" set "PYTHON_EXE=%ProgramFiles%\Python312\python.exe"
if "%PYTHON_EXE%"=="" if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if "%PYTHON_EXE%"=="" if exist "%ProgramFiles%\Python311\python.exe" set "PYTHON_EXE=%ProgramFiles%\Python311\python.exe"
if "%PYTHON_EXE%"=="" (
    where py >nul 2>&1
    if not errorlevel 1 (
        py -3.12 -c "import sys; print(sys.executable)" > "%TEMP%\tr_arr_py.tmp" 2>nul
        if not errorlevel 1 set /p PYTHON_EXE=<"%TEMP%\tr_arr_py.tmp"
        del "%TEMP%\tr_arr_py.tmp" >nul 2>&1
    )
)
if "%PYTHON_EXE%"=="" (
    where py >nul 2>&1
    if not errorlevel 1 (
        py -3.11 -c "import sys; print(sys.executable)" > "%TEMP%\tr_arr_py.tmp" 2>nul
        if not errorlevel 1 set /p PYTHON_EXE=<"%TEMP%\tr_arr_py.tmp"
        del "%TEMP%\tr_arr_py.tmp" >nul 2>&1
    )
)
if "%PYTHON_EXE%"=="" set "PYTHON_EXE=python"

"%PYTHON_EXE%" -m venv --clear backend\.venv
if not errorlevel 1 if exist "backend\.venv\Scripts\python.exe" goto :activar_y_revisar

echo [AVISO] Reintentando creacion de backend\.venv en dos pasos ^(--without-pip + ensurepip^)...
if exist "backend\.venv" (
    timeout /t 2 /nobreak >nul 2>&1
    rmdir /s /q "backend\.venv" >nul 2>&1
)
"%PYTHON_EXE%" -m venv --clear --without-pip backend\.venv
if errorlevel 1 goto :error_venv
if not exist "backend\.venv\Scripts\python.exe" goto :error_venv
backend\.venv\Scripts\python.exe -m ensurepip --default-pip
goto :activar_y_revisar

:error_venv
echo ERROR: No se pudo crear el entorno virtual en backend\.venv.
echo Ejecuta primero instalar_en_win10.bat ^(y si estas en OneDrive, mueve el proyecto a C:\Transcriptor-Resumen^).
pause
exit /b 1

:activar_y_revisar
call backend\.venv\Scripts\activate.bat

if "%RECREAR_VENV%"=="1" goto :instalar_deps

backend\.venv\Scripts\python.exe -c "import fastapi, uvicorn, pyaudiowpatch, faster_whisper, google.generativeai, requests, numpy, websockets" >nul 2>&1
if errorlevel 1 goto :instalar_deps
echo [OK] Modulos criticos de Python verificados.
goto :seccion_node

:instalar_deps
set "NVIDIA_GPU="
powershell -NoProfile -Command "(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'NVIDIA' } | Select-Object -First 1 -ExpandProperty Name)" > "%TEMP%\tr_arr_gpu.tmp" 2>nul
if exist "%TEMP%\tr_arr_gpu.tmp" (
    set /p NVIDIA_GPU=<"%TEMP%\tr_arr_gpu.tmp"
    del "%TEMP%\tr_arr_gpu.tmp" >nul 2>&1
)

set "REQ_TO_INSTALL=backend\requirements.txt"
if "%NVIDIA_GPU%"=="" (
    findstr /V /I /B "nvidia-" "backend\requirements.txt" > "%TEMP%\tr_arr_req_cpu.txt"
    set "REQ_TO_INSTALL=%TEMP%\tr_arr_req_cpu.txt"
)

echo Instalando dependencias selladas desde %REQ_TO_INSTALL%...
set "PIP_RC=1"
where uv >nul 2>&1
if errorlevel 1 goto :instalar_deps_pip
uv pip install --python backend\.venv\Scripts\python.exe -r "%REQ_TO_INSTALL%"
set "PIP_RC=%ERRORLEVEL%"
if "%PIP_RC%"=="0" goto :instalar_deps_fin
uv pip install --link-mode=copy --python backend\.venv\Scripts\python.exe -r "%REQ_TO_INSTALL%"
set "PIP_RC=%ERRORLEVEL%"
if "%PIP_RC%"=="0" goto :instalar_deps_fin

:instalar_deps_pip
backend\.venv\Scripts\python.exe -m pip --version >nul 2>&1
if errorlevel 1 backend\.venv\Scripts\python.exe -m ensurepip --default-pip
backend\.venv\Scripts\python.exe -m pip install -r "%REQ_TO_INSTALL%"
set "PIP_RC=%ERRORLEVEL%"

:instalar_deps_fin
if exist "%TEMP%\tr_arr_req_cpu.txt" del "%TEMP%\tr_arr_req_cpu.txt" >nul 2>&1
if not "%PIP_RC%"=="0" (
    echo ERROR: Fallo instalando las dependencias de Python.
    pause
    exit /b 1
)

:seccion_node
:: 3. Verificacion de dependencias del Frontend (Electron)
echo.
echo [3/5] Verificando Frontend ^(Electron^)...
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
    powershell -NoProfile -Command "$cache = Join-Path $env:LOCALAPPDATA 'electron\Cache'; $zip = Get-ChildItem -Path $cache -Recurse -Filter 'electron-*.zip' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if ($zip) { Expand-Archive -Path $zip.FullName -DestinationPath 'node_modules\electron\dist' -Force; [System.IO.File]::WriteAllText((Join-Path (Get-Location) 'node_modules\electron\path.txt'), 'electron.exe') }"
)
cd ..

:: 4. Comprobacion de GPU CUDA para Whisper
echo.
echo [4/5] Comprobando compatibilidad con GPU ^(CUDA^)...
set "WHISPER_DEVICE=cpu"
set "WHISPER_COMPUTE_TYPE=int8"
backend\.venv\Scripts\python.exe backend\check_gpu.py >nul 2>&1
if errorlevel 1 (
    echo [CPU] Whisper usara CPU ^(int8^).
) else (
    echo [GPU CUDA] Detectada. Whisper usara aceleracion por GPU.
    set "WHISPER_DEVICE=cuda"
    set "WHISPER_COMPUTE_TYPE=float16"
)

:: 5. Arrancar Backend y Frontend Electron
echo.
echo [5/5] Iniciando Backend ^(puerto %BACKEND_PORT%^) y Aplicacion Electron...
start "" /b cmd /c "call backend\.venv\Scripts\activate.bat && set BACKEND_PORT=%BACKEND_PORT%&& set WHISPER_DEVICE=%WHISPER_DEVICE%&& set WHISPER_COMPUTE_TYPE=%WHISPER_COMPUTE_TYPE%&& python backend\main.py"

cd frontend
call npm start
cd ..

echo.
echo Aplicacion cerrada. Deteniendo backend en puerto %BACKEND_PORT%...
for /f "tokens=5" %%a in ('netstat -aon 2^>nul ^| findstr :%BACKEND_PORT% ^| findstr LISTENING') do taskkill /f /pid %%a >nul 2>&1
exit /b 0

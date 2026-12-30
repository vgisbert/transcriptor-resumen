@echo off
setlocal EnableExtensions
title Revisor e Instalador de Dependencias - Transcriptor y Resumen IA

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

cd /d "%~dp0"

if /I "%~d0"=="D:" if exist "D:\Caches" (
    if not defined UV_CACHE_DIR set "UV_CACHE_DIR=D:\Caches\uv"
    if not defined PIP_CACHE_DIR set "PIP_CACHE_DIR=D:\Caches\pip"
)
if exist "D:\Modelos" (
    if not defined ANTIGRAVITY_MODELS_DIR set "ANTIGRAVITY_MODELS_DIR=D:\Modelos"
    if not defined HF_HOME set "HF_HOME=D:\Modelos\huggingface"
)

echo ====================================================================
echo    Revisor e Instalador de Dependencias - Transcriptor y Resumen IA
echo ====================================================================
echo.

:: ====================================================================
:: [1/6] PYTHON 3.12 (64 bits)
:: ====================================================================
echo [1/6] Comprobando Python 3.11 / 3.12...
set "PYTHON_EXE="

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if "%PYTHON_EXE%"=="" if exist "%ProgramFiles%\Python312\python.exe" set "PYTHON_EXE=%ProgramFiles%\Python312\python.exe"
if "%PYTHON_EXE%"=="" if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if "%PYTHON_EXE%"=="" if exist "%ProgramFiles%\Python311\python.exe" set "PYTHON_EXE=%ProgramFiles%\Python311\python.exe"

if "%PYTHON_EXE%"=="" (
    where python >nul 2>&1
    if not errorlevel 1 (
        python -c "import sys; sys.exit(0 if (sys.version_info.major==3 and sys.version_info.minor in (11, 12)) else 1)" >nul 2>&1
        if not errorlevel 1 set "PYTHON_EXE=python"
    )
)

if not "%PYTHON_EXE%"=="" goto :python_listo

echo   [AVISO] No se encontro Python 3.11/3.12. Descargando Python 3.12.10 ^(64 bits^)...
curl.exe -L -o "%TEMP%\python-3.12.10-amd64.exe" "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
if errorlevel 1 (
    echo   [ERROR] No se pudo descargar Python 3.12.10. Verifica tu conexion a Internet.
    goto :fin_error
)
echo   Instalando Python 3.12.10...
"%TEMP%\python-3.12.10-amd64.exe" /passive PrependPath=1 Include_test=0 Shortcuts=1
del "%TEMP%\python-3.12.10-amd64.exe" >nul 2>&1

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "PYTHON_EXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
) else if exist "%ProgramFiles%\Python312\python.exe" (
    set "PYTHON_EXE=%ProgramFiles%\Python312\python.exe"
) else (
    echo   [ERROR] No se pudo localizar python.exe tras la instalacion.
    goto :fin_error
)

:python_listo
"%PYTHON_EXE%" -c "import sys, os; print(os.path.dirname(sys.executable))" > "%TEMP%\tr_py_dir.txt"
set /p PY_DIR=<"%TEMP%\tr_py_dir.txt"
del "%TEMP%\tr_py_dir.txt" >nul 2>&1
set "PATH=%PY_DIR%;%PY_DIR%\Scripts;%PATH%"
for /f "tokens=*" %%i in ('"%PYTHON_EXE%" --version 2^>^&1') do set "PY_VER=%%i"
echo   [OK] %PY_VER% ^(%PYTHON_EXE%^)
echo.

:: ====================================================================
:: [2/6] NODE.JS (para Electron)
:: ====================================================================
echo [2/6] Comprobando Node.js...
if exist "%ProgramFiles%\nodejs\node.exe" set "PATH=%ProgramFiles%\nodejs;%APPDATA%\npm;%PATH%"
if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "PATH=%LOCALAPPDATA%\Programs\nodejs;%APPDATA%\npm;%PATH%"
where node >nul 2>&1
if not errorlevel 1 goto :node_listo

echo   [AVISO] Node.js no detectado. Instalando Node.js LTS...
where winget >nul 2>&1
if not errorlevel 1 (
    winget install --id OpenJS.NodeJS.LTS -e --accept-source-agreements --accept-package-agreements
) else (
    echo   Descargando instalador oficial de Node.js 22 LTS...
    curl.exe -L -o "%TEMP%\node-lts-x64.msi" "https://nodejs.org/dist/v22.14.0/node-v22.14.0-x64.msi"
    if errorlevel 1 (
        echo   [ERROR] No se pudo descargar Node.js. Instalalo manualmente desde https://nodejs.org
        goto :fin_error
    )
    msiexec /i "%TEMP%\node-lts-x64.msi" /passive /norestart
    del "%TEMP%\node-lts-x64.msi" >nul 2>&1
)

if exist "%ProgramFiles%\nodejs\node.exe" set "PATH=%ProgramFiles%\nodejs;%APPDATA%\npm;%PATH%"
if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "PATH=%LOCALAPPDATA%\Programs\nodejs;%APPDATA%\npm;%PATH%"
where node >nul 2>&1
if errorlevel 1 (
    echo   [ERROR] Node.js no quedo disponible en el PATH. Reinicia la terminal o instala Node.js LTS.
    goto :fin_error
)

:node_listo
for /f "tokens=*" %%i in ('node -v 2^>^&1') do set "NODE_VER=%%i"
echo   [OK] Node.js %NODE_VER%
echo.

:: ====================================================================
:: [3/6] FFMPEG Y FFPROBE
:: ====================================================================
echo [3/6] Comprobando FFmpeg y FFprobe...
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
if exist "%LOCALAPPDATA%\Programs\ffmpeg\bin\ffmpeg.exe" set "PATH=%LOCALAPPDATA%\Programs\ffmpeg\bin;%PATH%"
where ffmpeg >nul 2>&1
if errorlevel 1 goto :instalar_ffmpeg
where ffprobe >nul 2>&1
if errorlevel 1 goto :instalar_ffmpeg
goto :ffmpeg_listo

:instalar_ffmpeg
echo   [AVISO] FFmpeg / FFprobe no detectado en el PATH. Instalando...
where winget >nul 2>&1
if not errorlevel 1 (
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
)

where ffmpeg >nul 2>&1
if not errorlevel 1 goto :ffmpeg_listo

echo   Descargando FFmpeg portable ^(gyan.dev essentials^) en "%LOCALAPPDATA%\Programs\ffmpeg"...
curl.exe -L -o "%TEMP%\ffmpeg-release-essentials.zip" "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
if errorlevel 1 (
    echo   [ERROR] No se pudo descargar FFmpeg. Verifica tu conexion o instala FFmpeg manualmente.
    goto :fin_error
)
powershell -NoProfile -ExecutionPolicy Bypass -Command "$zip = Join-Path $env:TEMP 'ffmpeg-release-essentials.zip'; $tmp = Join-Path $env:LOCALAPPDATA 'Programs\ffmpeg_tmp'; $dst = Join-Path $env:LOCALAPPDATA 'Programs\ffmpeg\bin'; Expand-Archive -Path $zip -DestinationPath $tmp -Force; $bin = Get-ChildItem -Path $tmp -Recurse -Filter 'ffmpeg.exe' | Select-Object -First 1; if ($bin) { New-Item -ItemType Directory -Force -Path $dst | Out-Null; Copy-Item (Join-Path $bin.DirectoryName '*.exe') -Destination $dst -Force }; Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue"
del "%TEMP%\ffmpeg-release-essentials.zip" >nul 2>&1
set "PATH=%LOCALAPPDATA%\Programs\ffmpeg\bin;%PATH%"
"%PYTHON_EXE%" -c "import winreg, os; b = os.path.join(os.environ['LOCALAPPDATA'], 'Programs', 'ffmpeg', 'bin'); k = winreg.OpenKey(winreg.HKEY_CURRENT_USER, 'Environment', 0, winreg.KEY_ALL_ACCESS); p, t = winreg.QueryValueEx(k, 'Path'); winreg.SetValueEx(k, 'Path', 0, t, f'{p};{b}') if b.lower() not in p.lower() else None" >nul 2>&1

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo   [ERROR] FFmpeg no esta disponible tras el intento de instalacion.
    goto :fin_error
)

:ffmpeg_listo
for /f "tokens=1,2,3" %%a in ('ffmpeg -version 2^>^&1 ^| findstr /B /C:"ffmpeg version"') do echo   [OK] %%a %%b %%c
echo.

:: ====================================================================
:: [4/6] ENTORNO VIRTUAL PYTHON (backend\.venv) Y REQUIREMENTS
:: ====================================================================
echo [4/6] Verificando entorno virtual Python ^(backend\.venv^) y librerias...
set "RECREAR_VENV=0"
if not exist "backend\.venv\Scripts\python.exe" set "RECREAR_VENV=1"
if "%RECREAR_VENV%"=="0" (
    backend\.venv\Scripts\python.exe -c "import sys; sys.exit(0 if (sys.version_info.major==3 and sys.version_info.minor in (11, 12)) else 1)" >nul 2>&1
    if errorlevel 1 set "RECREAR_VENV=1"
)

if "%RECREAR_VENV%"=="0" (
    echo   [OK] Entorno virtual backend\.venv valido.
    goto :verificar_deps
)

echo   Creando entorno virtual aislado en backend\.venv...
if exist "backend\.venv" (
    rmdir /s /q "backend\.venv" >nul 2>&1
    if exist "backend\.venv" (
        timeout /t 2 /nobreak >nul 2>&1
        rmdir /s /q "backend\.venv" >nul 2>&1
    )
)

where uv >nul 2>&1
if errorlevel 1 goto :venv_std
uv venv --python "%PYTHON_EXE%" backend\.venv
if not errorlevel 1 if exist "backend\.venv\Scripts\python.exe" goto :verificar_deps

:venv_std
"%PYTHON_EXE%" -m venv --clear backend\.venv
if not errorlevel 1 if exist "backend\.venv\Scripts\python.exe" goto :verificar_deps
"%PYTHON_EXE%" -m venv --clear --without-pip backend\.venv
if errorlevel 1 (
    echo   [ERROR] No se pudo crear backend\.venv.
    goto :fin_error
)
backend\.venv\Scripts\python.exe -m ensurepip --default-pip

:verificar_deps
if not exist "backend\requirements.txt" (
    echo   [ERROR] Falta backend\requirements.txt.
    goto :fin_error
)

backend\.venv\Scripts\python.exe -c "import fastapi, uvicorn, pyaudiowpatch, faster_whisper, ctranslate2, google.generativeai, requests, numpy, websockets" >nul 2>&1
if not errorlevel 1 (
    echo   [OK] Todos los modulos Python requeridos estan instalados.
    goto :check_modulos_py
)

echo   Instalando dependencias selladas desde backend\requirements.txt...
where uv >nul 2>&1
if errorlevel 1 goto :deps_std_pip
uv pip install --python backend\.venv\Scripts\python.exe -r backend\requirements.txt
if not errorlevel 1 goto :check_modulos_py
uv pip install --link-mode=copy --python backend\.venv\Scripts\python.exe -r backend\requirements.txt
if not errorlevel 1 goto :check_modulos_py

:deps_std_pip
backend\.venv\Scripts\python.exe -m pip --version >nul 2>&1
if errorlevel 1 backend\.venv\Scripts\python.exe -m ensurepip --default-pip
backend\.venv\Scripts\python.exe -m pip install --upgrade pip
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
if errorlevel 1 (
    echo   [ERROR] Fallo la instalacion de paquetes Python.
    goto :fin_error
)

:check_modulos_py
backend\.venv\Scripts\python.exe -c "import fastapi, uvicorn; print('   - FastAPI + Uvicorn OK')"
backend\.venv\Scripts\python.exe -c "import faster_whisper, ctranslate2; print('   - Faster-Whisper + CTranslate2 OK')"
backend\.venv\Scripts\python.exe -c "import pyaudiowpatch; print('   - PyAudioWPatch (WASAPI Loopback) OK')"
backend\.venv\Scripts\python.exe -c "import google.generativeai, requests; print('   - Google Gemini + OmniRoute HTTP OK')"

set "HAS_CUDA=0"
backend\.venv\Scripts\python.exe backend\check_gpu.py >nul 2>&1
if not errorlevel 1 (
    set "HAS_CUDA=1"
    echo   - Hardware Whisper: GPU NVIDIA CUDA detectada ^(float16^)
) else (
    echo   - Hardware Whisper: Modo CPU ^(int8^)
)
echo.

:: ====================================================================
:: [5/6] FRONTEND ELECTRON (frontend\node_modules)
:: ====================================================================
echo [5/6] Verificando dependencias de Frontend ^(Electron^)...
pushd frontend

set "NEED_ELECTRON=0"
if not exist "node_modules\electron\dist\electron.exe" set "NEED_ELECTRON=1"
if not exist "node_modules\electron\path.txt" set "NEED_ELECTRON=1"

if "%NEED_ELECTRON%"=="1" (
    echo   Instalando Electron y modulos de Node.js...
    where pnpm >nul 2>&1
    if not errorlevel 1 (
        call pnpm install
    ) else (
        call npm install --foreground-scripts
    )
    if errorlevel 1 (
        popd
        echo   [ERROR] No se pudieron instalar las dependencias de Frontend.
        goto :fin_error
    )
)

if not exist "node_modules\electron\dist\electron.exe" (
    echo   [AVISO] Restaurando binario de Electron desde cache local...
    powershell -NoProfile -Command "$cache = Join-Path $env:LOCALAPPDATA 'electron\Cache'; $zip = Get-ChildItem -Path $cache -Recurse -Filter 'electron-*.zip' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if ($zip) { Expand-Archive -Path $zip.FullName -DestinationPath 'node_modules\electron\dist' -Force; [System.IO.File]::WriteAllText((Join-Path (Get-Location) 'node_modules\electron\path.txt'), 'electron.exe') }"
)

if not exist "node_modules\electron\dist\electron.exe" (
    popd
    echo   [ERROR] No se encontro electron.exe tras la instalacion.
    goto :fin_error
)
echo   [OK] Electron instalado y verificado.
popd
echo.

:: ====================================================================
:: [6/6] MODELO LOCAL DE WHISPER
:: ====================================================================
echo [6/6] Comprobando modelo local de Whisper...
set "PYTHONUNBUFFERED=1"
set "HF_HUB_DISABLE_XET=1"
backend\.venv\Scripts\python.exe -u -c "import sys; sys.path.insert(0, 'backend'); import whisper_pipeline as wp; cuda_ok, _, hw = wp.check_cuda_available(); rec = wp.get_recommended_whisper_model(cuda_ok); models_dir = wp.get_local_whisper_models_dir(); installed = [m['id'] for m in wp.list_installed_whisper_models() if m['installed']]; print(f'   Directorio de modelos: {models_dir}', flush=True); print(f'   Modelos instalados: {installed}', flush=True) if installed else None; (print(f'   [OK] Modelo listo ({installed})', flush=True) if installed else (print(f'   Descargando modelo recomendado \"{rec}\" ({hw}; puede tardar varios minutos)...', flush=True), wp.ensure_whisper_model(rec), print(f'   [OK] Modelo \"{rec}\" descargado correctamente.', flush=True)))"
if errorlevel 1 (
    echo   [AVISO] No se pudo verificar o descargar el modelo Whisper ahora. Se descargara automaticamente al transcribir.
)

echo.
echo ====================================================================
echo    TODAS LAS DEPENDENCIAS ESTAN LISTAS!
echo ====================================================================
echo Ya puedes ejecutar arrancar.bat para abrir Transcriptor y Resumen IA.
echo.
if "%NO_PAUSE%"=="0" pause
exit /b 0

:fin_error
echo.
echo ====================================================================
echo    ERROR: No se pudieron completar todas las dependencias.
echo ====================================================================
echo.
if "%NO_PAUSE%"=="0" pause
exit /b 1

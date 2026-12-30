@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Instalador Windows 10 - Transcriptor y Resumen IA

:: ====================================================================
:: MODO ENVOLTORIO (CAPTURE DE LOG COMPLETO + PAUSA GARANTIZADA)
:: Si se hace doble clic, se relanza a si mismo en modo --worker
:: capturando TODA la salida (stdout + stderr) en instalacion_win10.log
:: y mostrandola en vivo en pantalla. La ventana NUNCA se cierra sola.
:: ====================================================================
if /I "%~1"=="--worker" goto :worker_start

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

set "SCRIPT_SELF=%~f0"
set "INSTALL_DIR=%~dp0"
set "LOG_FILE=%~dp0instalacion_win10.log"
echo Guardando registro completo en: "%LOG_FILE%"
echo.

set "RC_FILE=%TEMP%\tr_install_rc_%RANDOM%.tmp"
del "%RC_FILE%" >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference = 'Continue'; " ^
  "$log = $env:LOG_FILE; " ^
  "$hdr = @('====================================================================', '  LOG DE INSTALACION - Transcriptor y Resumen IA', ('  Fecha: ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')), ('  Carpeta: ' + $env:INSTALL_DIR), '====================================================================', ''); " ^
  "Set-Content -Path $log -Value $hdr -Encoding UTF8; " ^
  "& cmd.exe /d /c ('\"' + $env:SCRIPT_SELF + '\" --worker') 2>&1 | ForEach-Object { $line = if ($_ -is [System.Management.Automation.ErrorRecord]) { $_.Exception.Message } else { $_.ToString() }; Write-Host $line; Add-Content -Path $log -Value $line -Encoding UTF8 }; " ^
  "$code = $LASTEXITCODE; " ^
  "Set-Content -Path $env:RC_FILE -Value $code -Encoding ASCII"

set "INSTALL_RC=1"
if exist "%RC_FILE%" (
    set /p INSTALL_RC=<"%RC_FILE%"
    del "%RC_FILE%" >nul 2>&1
)

echo.
echo ====================================================================
echo   Log completo guardado en: "%LOG_FILE%"
echo   Codigo de finalizacion: %INSTALL_RC%
echo ====================================================================

if "%INSTALL_RC%"=="0" if "%NO_PAUSE%"=="0" (
    echo.
    set "COPY_DESK="
    set /p "COPY_DESK=Deseas crear tambien un acceso directo en el Escritorio? (S/N): "
    if /I "%COPY_DESK%"=="S" call "%~dp0crear_acceso_directo.bat" --desktop
)

echo.
if "%NO_PAUSE%"=="0" pause
exit /b %INSTALL_RC%


:: ====================================================================
:: WORKER PRINCIPAL DE INSTALACION (sin bloques if(...) con parentesis)
:: ====================================================================
:worker_start
set "INSTALL_DIR=%~dp0"

:: Respetar variables de entorno existentes (HF_HOME, HF_HUB_CACHE,
:: WHISPER_MODELS_DIR, UV_CACHE_DIR, PIP_CACHE_DIR, PNPM_HOME...).
:: Solo activar D:\Caches si el proyecto esta en D: y D:\Caches existe.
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

echo ====================================================================
echo   INSTALADOR COMPLETO PARA WINDOWS 10 - Transcriptor y Resumen IA
echo ====================================================================
echo Carpeta de instalacion: "%~dp0"
echo Usuario: %USERNAME% ^| Arquitectura: %PROCESSOR_ARCHITECTURE%

echo "%~dp0" | findstr /I "OneDrive" >nul 2>&1
if not errorlevel 1 (
    echo.
    echo [AVISO] La carpeta esta dentro de OneDrive. La sincronizacion en tiempo real
    echo         puede bloquear archivos al crear backend\.venv o frontend\node_modules.
    echo         Recomendacion: si ocurre algun fallo, mueve la carpeta a una ruta local
    echo         corta como C:\Transcriptor-Resumen y ejecuta de nuevo este instalador.
)
powershell -NoProfile -Command "if ($env:INSTALL_DIR.Length -gt 85) { exit 1 } else { exit 0 }" >nul 2>&1
if errorlevel 1 (
    echo.
    echo [AVISO] La ruta de instalacion es larga ^(%~dp0^). En Windows 10 esto puede
    echo         superar el limite de 260 caracteres al instalar librerias de Python o Node.
    echo         Recomendacion: extrae el proyecto en una carpeta corta ^(ej. C:\Transcriptor-Resumen^).
)
echo.

:: ====================================================================
:: [1/8] VISUAL C++ REDISTRIBUTABLE 2015-2022 (x64)
:: ====================================================================
echo [1/8] Comprobando Microsoft Visual C++ Redistributable ^(x64^)...
set "VC_OK=0"
if exist "%SystemRoot%\System32\vcruntime140_1.dll" if exist "%SystemRoot%\System32\msvcp140.dll" set "VC_OK=1"
if "%VC_OK%"=="1" goto :vc_ok

echo   [AVISO] Faltan librerias de Visual C++ ^(requeridas por Whisper/CTranslate2/Audio^).
echo   Descargando instalador oficial de Microsoft ^(vc_redist.x64.exe^)...
call :download_file "https://aka.ms/vs/17/release/vc_redist.x64.exe" "%TEMP%\vc_redist.x64.exe"
if errorlevel 1 goto :vc_dl_warn

echo   Instalando Visual C++ Redistributable ^(puede pedir permisos de administrador^)...
"%TEMP%\vc_redist.x64.exe" /install /passive /norestart
del "%TEMP%\vc_redist.x64.exe" >nul 2>&1
if exist "%SystemRoot%\System32\vcruntime140_1.dll" goto :vc_ok
echo   [AVISO] Visual C++ no quedo confirmado en System32. Puede requerir reinicio o permisos de Administrador.
goto :paso_python

:vc_dl_warn
echo   [AVISO] No se pudo descargar vc_redist.x64.exe. Si falla Whisper luego, instalalo manualmente.
goto :paso_python

:vc_ok
echo   [OK] Visual C++ Redistributable presente.

:: ====================================================================
:: [2/8] PYTHON 3.11 / 3.12 (64 bits)
:: ====================================================================
:paso_python
echo.
echo [2/8] Comprobando Python 3.11 / 3.12 ^(64 bits^)...
set "PYTHON_EXE="

:: 1) Rutas estandar de Python 3.12 / 3.11
call :try_python "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if "%PYTHON_EXE%"=="" call :try_python "%ProgramFiles%\Python312\python.exe"
if "%PYTHON_EXE%"=="" call :try_python "%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if "%PYTHON_EXE%"=="" call :try_python "%ProgramFiles%\Python311\python.exe"
if not "%PYTHON_EXE%"=="" goto :python_encontrado

:: 2) Python Launcher (py -3.12 / py -3.11)
where py >nul 2>&1
if errorlevel 1 goto :check_python_path
py -3.12 -c "import sys, struct; print(sys.executable) if struct.calcsize('P')*8==64 else sys.exit(1)" > "%TEMP%\tr_py_found.tmp" 2>nul
if not errorlevel 1 set /p PYTHON_EXE=<"%TEMP%\tr_py_found.tmp"
del "%TEMP%\tr_py_found.tmp" >nul 2>&1
if not "%PYTHON_EXE%"=="" goto :python_encontrado

py -3.11 -c "import sys, struct; print(sys.executable) if struct.calcsize('P')*8==64 else sys.exit(1)" > "%TEMP%\tr_py_found.tmp" 2>nul
if not errorlevel 1 set /p PYTHON_EXE=<"%TEMP%\tr_py_found.tmp"
del "%TEMP%\tr_py_found.tmp" >nul 2>&1
if not "%PYTHON_EXE%"=="" goto :python_encontrado

:check_python_path
:: 3) Python en PATH
where python >nul 2>&1
if errorlevel 1 goto :instalar_python
python -c "import sys, struct; print(sys.executable) if (sys.version_info[:2] in ((3,11),(3,12)) and struct.calcsize('P')*8==64) else sys.exit(1)" > "%TEMP%\tr_py_found.tmp" 2>nul
if not errorlevel 1 set /p PYTHON_EXE=<"%TEMP%\tr_py_found.tmp"
del "%TEMP%\tr_py_found.tmp" >nul 2>&1
if not "%PYTHON_EXE%"=="" goto :python_encontrado

:instalar_python
echo   [AVISO] No se detecto Python 3.11/3.12 de 64 bits. Descargando Python 3.12.10...
call :download_file "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe" "%TEMP%\python-3.12.10-amd64.exe"
if errorlevel 1 (
    echo   [ERROR] No se pudo descargar Python 3.12.10. Verifica la conexion a Internet.
    goto :fin_error
)
echo   Instalando Python 3.12.10 ^(64 bits^)...
"%TEMP%\python-3.12.10-amd64.exe" /passive PrependPath=1 Include_test=0 Shortcuts=1
del "%TEMP%\python-3.12.10-amd64.exe" >nul 2>&1

call :try_python "%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if "%PYTHON_EXE%"=="" call :try_python "%ProgramFiles%\Python312\python.exe"
if "%PYTHON_EXE%"=="" (
    echo   [ERROR] No se localizo python.exe tras la instalacion de Python 3.12.
    goto :fin_error
)

:python_encontrado
echo   [OK] Python compatible detectado: "%PYTHON_EXE%"
for %%F in ("%PYTHON_EXE%") do set "PY_DIR=%%~dpF"
if "%PY_DIR:~-1%"=="\" set "PY_DIR=%PY_DIR:~0,-1%"
set "PATH=%PY_DIR%;%PY_DIR%\Scripts;%PATH%"
call :ensure_user_path "%PY_DIR%"
call :ensure_user_path "%PY_DIR%\Scripts"
"%PYTHON_EXE%" --version

:: ====================================================================
:: [3/8] NODE.JS LTS (>= 18) PARA ELECTRON
:: ====================================================================
echo.
echo [3/8] Comprobando Node.js ^(v18 o superior^)...
set "NODE_DIR="
if exist "%ProgramFiles%\nodejs\node.exe" set "NODE_DIR=%ProgramFiles%\nodejs"
if "%NODE_DIR%"=="" if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "NODE_DIR=%LOCALAPPDATA%\Programs\nodejs"
if not "%NODE_DIR%"=="" set "PATH=%NODE_DIR%;%APPDATA%\npm;%PATH%"

where node >nul 2>&1
if errorlevel 1 goto :instalar_node
node -e "process.exit(parseInt(process.versions.node.split('.')[0], 10) >= 18 ? 0 : 1)" >nul 2>&1
if errorlevel 1 (
    echo   [AVISO] Version antigua de Node.js detectada ^(< 18^). Actualizando a Node.js LTS...
    goto :instalar_node
)
goto :node_ok

:instalar_node
echo   [AVISO] Node.js no detectado o desactualizado. Instalando Node.js LTS...
set "NODE_INSTALLED=0"
where winget >nul 2>&1
if errorlevel 1 goto :node_msi_fallback

winget install --id OpenJS.NodeJS.LTS -e --accept-source-agreements --accept-package-agreements
if exist "%ProgramFiles%\nodejs\node.exe" set "NODE_INSTALLED=1"
if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "NODE_INSTALLED=1"
if "%NODE_INSTALLED%"=="1" goto :node_post_install

:node_msi_fallback
echo   Descargando instalador oficial de Node.js 22 LTS ^(x64^)...
call :download_file "https://nodejs.org/dist/v22.14.0/node-v22.14.0-x64.msi" "%TEMP%\node-v22-x64.msi"
if errorlevel 1 (
    echo   [ERROR] No se pudo descargar Node.js. Instalalo desde https://nodejs.org y vuelve a intentarlo.
    goto :fin_error
)
echo   Instalando Node.js LTS ^(puede solicitar permisos de administrador^)...
msiexec /i "%TEMP%\node-v22-x64.msi" /passive /norestart
del "%TEMP%\node-v22-x64.msi" >nul 2>&1

:node_post_install
if exist "%ProgramFiles%\nodejs\node.exe" set "PATH=%ProgramFiles%\nodejs;%APPDATA%\npm;%PATH%"
if exist "%LOCALAPPDATA%\Programs\nodejs\node.exe" set "PATH=%LOCALAPPDATA%\Programs\nodejs;%APPDATA%\npm;%PATH%"
where node >nul 2>&1
if errorlevel 1 (
    echo   [ERROR] Node.js no quedo disponible tras la instalacion. Reinicia Windows o instala Node.js LTS manualmente.
    goto :fin_error
)

:node_ok
node -e "console.log(require('path').dirname(process.execPath))" > "%TEMP%\tr_node_dir.tmp" 2>nul
set "NODE_REAL_DIR="
if exist "%TEMP%\tr_node_dir.tmp" (
    set /p NODE_REAL_DIR=<"%TEMP%\tr_node_dir.tmp"
    del "%TEMP%\tr_node_dir.tmp" >nul 2>&1
)
if not "%NODE_REAL_DIR%"=="" call :ensure_user_path "%NODE_REAL_DIR%"
for /f "tokens=*" %%V in ('node -v 2^>^&1') do echo   [OK] Node.js %%V listo.

:: ====================================================================
:: [4/8] FFMPEG Y FFPROBE
:: ====================================================================
echo.
echo [4/8] Comprobando FFmpeg y FFprobe...
set "FFMPEG_DIR="
if exist "%~dp0bin\ffmpeg.exe" set "FFMPEG_DIR=%~dp0bin"
if "%FFMPEG_DIR%"=="" if exist "%LOCALAPPDATA%\Programs\ffmpeg\bin\ffmpeg.exe" set "FFMPEG_DIR=%LOCALAPPDATA%\Programs\ffmpeg\bin"
if "%FFMPEG_DIR%"=="" if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" set "FFMPEG_DIR=%LOCALAPPDATA%\Microsoft\WinGet\Links"
if "%FFMPEG_DIR%"=="" if exist "C:\ffmpeg\bin\ffmpeg.exe" set "FFMPEG_DIR=C:\ffmpeg\bin"
if "%FFMPEG_DIR%"=="" if exist "%ProgramFiles%\ffmpeg\bin\ffmpeg.exe" set "FFMPEG_DIR=%ProgramFiles%\ffmpeg\bin"
if not "%FFMPEG_DIR%"=="" set "PATH=%FFMPEG_DIR%;%PATH%"

where ffmpeg >nul 2>&1
if errorlevel 1 goto :instalar_ffmpeg
where ffprobe >nul 2>&1
if errorlevel 1 goto :instalar_ffmpeg
if not "%FFMPEG_DIR%"=="" call :ensure_user_path "%FFMPEG_DIR%"
goto :ffmpeg_ok

:instalar_ffmpeg
echo   [AVISO] FFmpeg / FFprobe no encontrado. Instalando...
where winget >nul 2>&1
if errorlevel 1 goto :ffmpeg_zip_fallback

winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links\ffmpeg.exe" (
    set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
    call :ensure_user_path "%LOCALAPPDATA%\Microsoft\WinGet\Links"
)

:: Si WinGet instalo el paquete sin crear enlace en Links, localizar bin\ffmpeg.exe dentro de WinGet\Packages
where ffmpeg >nul 2>&1
if not errorlevel 1 goto :ffmpeg_ok
set "WG_FFMPEG_DIR="
powershell -NoProfile -Command "$f = Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages') -Recurse -Filter 'ffmpeg.exe' -ErrorAction SilentlyContinue | Select-Object -First 1; if ($f) { Write-Output $f.DirectoryName }" > "%TEMP%\tr_ff_dir.tmp" 2>nul
if exist "%TEMP%\tr_ff_dir.tmp" (
    set /p WG_FFMPEG_DIR=<"%TEMP%\tr_ff_dir.tmp"
    del "%TEMP%\tr_ff_dir.tmp" >nul 2>&1
)
if not "%WG_FFMPEG_DIR%"=="" if exist "%WG_FFMPEG_DIR%\ffmpeg.exe" (
    set "PATH=%WG_FFMPEG_DIR%;%PATH%"
    call :ensure_user_path "%WG_FFMPEG_DIR%"
)

where ffmpeg >nul 2>&1
if not errorlevel 1 goto :ffmpeg_ok

:ffmpeg_zip_fallback
echo   Descargando FFmpeg portable oficial ^(gyan.dev essentials^)...
call :download_file "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip" "%TEMP%\ffmpeg-release-essentials.zip"
if errorlevel 1 (
    echo   [ERROR] No se pudo descargar FFmpeg. Verifica tu conexion a Internet.
    goto :fin_error
)
echo   Descomprimiendo ffmpeg.exe y ffprobe.exe en "%LOCALAPPDATA%\Programs\ffmpeg\bin"...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$zip = Join-Path $env:TEMP 'ffmpeg-release-essentials.zip'; $tmp = Join-Path $env:LOCALAPPDATA 'Programs\ffmpeg_tmp'; $dst = Join-Path $env:LOCALAPPDATA 'Programs\ffmpeg\bin'; Expand-Archive -Path $zip -DestinationPath $tmp -Force; $bin = Get-ChildItem -Path $tmp -Recurse -Filter 'ffmpeg.exe' | Select-Object -First 1; if ($bin) { New-Item -ItemType Directory -Force -Path $dst | Out-Null; Copy-Item (Join-Path $bin.DirectoryName '*.exe') -Destination $dst -Force }; Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue"
del "%TEMP%\ffmpeg-release-essentials.zip" >nul 2>&1
set "PATH=%LOCALAPPDATA%\Programs\ffmpeg\bin;%PATH%"
call :ensure_user_path "%LOCALAPPDATA%\Programs\ffmpeg\bin"

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo   [ERROR] FFmpeg no esta disponible tras la instalacion.
    goto :fin_error
)

:ffmpeg_ok
for /f "tokens=1,2,3" %%a in ('ffmpeg -version 2^>^&1 ^| findstr /B /C:"ffmpeg version"') do echo   [OK] %%a %%b %%c listo.

:: ====================================================================
:: [5/8] HARDWARE GPU/CPU + ENTORNO VIRTUAL PYTHON (backend\.venv)
:: ====================================================================
echo.
echo [5/8] Detectando hardware GPU/CPU y preparando entorno Python ^(backend\.venv^)...

set "NVIDIA_GPU="
powershell -NoProfile -Command "(Get-CimInstance Win32_VideoController -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'NVIDIA' } | Select-Object -First 1 -ExpandProperty Name)" > "%TEMP%\tr_gpu.tmp" 2>nul
if exist "%TEMP%\tr_gpu.tmp" (
    set /p NVIDIA_GPU=<"%TEMP%\tr_gpu.tmp"
    del "%TEMP%\tr_gpu.tmp" >nul 2>&1
)

if not "%NVIDIA_GPU%"=="" (
    echo   [GPU DETECTADA] %NVIDIA_GPU% ^(se instalaran librerias CUDA 12 para aceleracion GPU^).
) else (
    echo   [MODO CPU] Sin GPU NVIDIA detectada ^(se omitiran ~800 MB de DLLs CUDA innecesarias^).
)

set "RECREAR_VENV=0"
if not exist "backend\.venv\Scripts\python.exe" set "RECREAR_VENV=1"
if "%RECREAR_VENV%"=="0" (
    backend\.venv\Scripts\python.exe -c "import sys; sys.exit(0 if sys.version_info[:2] in ((3,11),(3,12)) else 1)" >nul 2>&1
    if errorlevel 1 set "RECREAR_VENV=1"
)

if "%RECREAR_VENV%"=="0" (
    echo   [OK] Entorno virtual backend\.venv ya existe y es valido.
    goto :verificar_deps_py
)

echo   Creando entorno virtual aislado en backend\.venv...
if exist "backend\.venv" (
    rmdir /s /q "backend\.venv" >nul 2>&1
    if exist "backend\.venv" (
        timeout /t 2 /nobreak >nul 2>&1
        rmdir /s /q "backend\.venv" >nul 2>&1
    )
)
if exist "backend\.venv" (
    echo   [AVISO] No se pudo borrar completamente backend\.venv ^(puede estar bloqueado por OneDrive o un proceso^).
)

set "VENV_OK=0"
where uv >nul 2>&1
if errorlevel 1 goto :venv_con_python
uv venv --python "%PYTHON_EXE%" backend\.venv
if not errorlevel 1 if exist "backend\.venv\Scripts\python.exe" (
    set "VENV_OK=1"
    goto :venv_listo
)
echo   [AVISO] uv venv no pudo crear backend\.venv; reintentando con python -m venv...

:venv_con_python
"%PYTHON_EXE%" -m venv --clear backend\.venv
if not errorlevel 1 if exist "backend\.venv\Scripts\python.exe" (
    set "VENV_OK=1"
    goto :venv_listo
)

echo   [AVISO] python -m venv fallo ^(frecuente con OneDrive/antivirus en ensurepip^). Reintentando en dos pasos...
if exist "backend\.venv" (
    timeout /t 2 /nobreak >nul 2>&1
    rmdir /s /q "backend\.venv" >nul 2>&1
)
"%PYTHON_EXE%" -m venv --clear --without-pip backend\.venv
if errorlevel 1 goto :venv_error
if not exist "backend\.venv\Scripts\python.exe" goto :venv_error

echo   Inicializando pip dentro de backend\.venv...
backend\.venv\Scripts\python.exe -m ensurepip --default-pip
if errorlevel 1 (
    echo   [AVISO] ensurepip devolvio un aviso; se comprobara pip al instalar paquetes.
)
set "VENV_OK=1"
goto :venv_listo

:venv_error
echo   [ERROR] No se pudo crear backend\.venv usando "%PYTHON_EXE%".
echo           Causas habituales en Windows 10:
echo             1. Carpeta dentro de OneDrive ^(sincronizacion bloqueando archivos^).
echo             2. Ruta demasiado larga ^(%~dp0^).
echo             3. Antivirus / Acceso controlado a carpetas bloqueando python.exe.
echo           Solucion recomendada: mueve la carpeta a C:\Transcriptor-Resumen y reintenta.
goto :fin_error

:venv_listo
if not exist "backend\.venv\Scripts\python.exe" goto :venv_error
echo   [OK] Entorno virtual backend\.venv creado correctamente.

:verificar_deps_py
if not exist "backend\requirements.txt" (
    echo   [ERROR] Falta backend\requirements.txt.
    goto :fin_error
)

backend\.venv\Scripts\python.exe -c "import fastapi, uvicorn, pyaudiowpatch, faster_whisper, ctranslate2, google.generativeai, requests, numpy, websockets" >nul 2>&1
if not errorlevel 1 (
    echo   [OK] Todas las librerias Python requeridas ya estan instaladas.
    goto :paso_electron
)

set "REQ_TO_INSTALL=backend\requirements.txt"
if "%NVIDIA_GPU%"=="" (
    findstr /V /I /B "nvidia-" "backend\requirements.txt" > "%TEMP%\tr_req_cpu.txt"
    set "REQ_TO_INSTALL=%TEMP%\tr_req_cpu.txt"
)

echo   Instalando librerias Python desde %REQ_TO_INSTALL% ^(puede tardar unos minutos^)...
set "PIP_RC=1"
where uv >nul 2>&1
if errorlevel 1 goto :instalar_deps_pip

uv pip install --python backend\.venv\Scripts\python.exe -r "%REQ_TO_INSTALL%"
set "PIP_RC=%ERRORLEVEL%"
if "%PIP_RC%"=="0" goto :deps_py_post

echo   [AVISO] uv pip fallo ^(codigo %PIP_RC%^); reintentando con --link-mode=copy...
uv pip install --link-mode=copy --python backend\.venv\Scripts\python.exe -r "%REQ_TO_INSTALL%"
set "PIP_RC=%ERRORLEVEL%"
if "%PIP_RC%"=="0" goto :deps_py_post
echo   [AVISO] uv pip sigue fallando; usando pip estandar de Python...

:instalar_deps_pip
backend\.venv\Scripts\python.exe -m pip --version >nul 2>&1
if errorlevel 1 (
    echo   Instalando pip en backend\.venv con ensurepip...
    backend\.venv\Scripts\python.exe -m ensurepip --default-pip
)
backend\.venv\Scripts\python.exe -m pip install --upgrade pip
backend\.venv\Scripts\python.exe -m pip install -r "%REQ_TO_INSTALL%"
set "PIP_RC=%ERRORLEVEL%"

:deps_py_post
if exist "%TEMP%\tr_req_cpu.txt" del "%TEMP%\tr_req_cpu.txt" >nul 2>&1
if not "%PIP_RC%"=="0" (
    echo   [ERROR] Fallo instalando las dependencias de Python ^(codigo %PIP_RC%^).
    goto :fin_error
)
echo   [OK] Librerias Python instaladas correctamente.

:: ====================================================================
:: [6/8] INTERFAZ ELECTRON (frontend\node_modules)
:: ====================================================================
:paso_electron
echo.
echo [6/8] Verificando Frontend Electron...
pushd frontend

set "NEED_ELECTRON=0"
if not exist "node_modules\electron\dist\electron.exe" set "NEED_ELECTRON=1"
if not exist "node_modules\electron\path.txt" set "NEED_ELECTRON=1"
if "%NEED_ELECTRON%"=="0" goto :electron_ok

echo   Instalando Electron y modulos de Node.js...
where pnpm >nul 2>&1
if not errorlevel 1 (
    call pnpm install
) else (
    call npm install --foreground-scripts
)
if errorlevel 1 (
    popd
    echo   [ERROR] No se pudo instalar Electron.
    goto :fin_error
)

if exist "node_modules\electron\dist\electron.exe" goto :electron_ok

echo   [AVISO] Restaurando binario de Electron desde cache local...
powershell -NoProfile -Command "$cache = Join-Path $env:LOCALAPPDATA 'electron\Cache'; $zip = Get-ChildItem -Path $cache -Recurse -Filter 'electron-*.zip' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1; if ($zip) { Expand-Archive -Path $zip.FullName -DestinationPath 'node_modules\electron\dist' -Force; [System.IO.File]::WriteAllText((Join-Path (Get-Location) 'node_modules\electron\path.txt'), 'electron.exe') }"

if not exist "node_modules\electron\dist\electron.exe" (
    popd
    echo   [ERROR] No se encontro electron.exe tras la instalacion.
    goto :fin_error
)

:electron_ok
echo   [OK] Electron instalado y verificado.
popd

:: ====================================================================
:: [7/8] MODELO WHISPER RECOMENDADO Y ACCESO DIRECTO
:: ====================================================================
echo.
echo [7/8] Comprobando modelo local de Whisper y creando acceso directo...
set "PYTHONUNBUFFERED=1"
set "HF_HUB_DISABLE_XET=1"
backend\.venv\Scripts\python.exe -u -c "import sys; sys.path.insert(0, 'backend'); import whisper_pipeline as wp; cuda_ok, _, hw = wp.check_cuda_available(); rec = wp.get_recommended_whisper_model(cuda_ok); models_dir = wp.get_local_whisper_models_dir(); installed = [m for m in wp.list_installed_whisper_models() if m['installed']]; print(f'  Motor detectado: {hw}', flush=True); print(f'  Destino descargas nuevas: {models_dir}', flush=True); (print('  [OK] Modelos reutilizados:', [f\"{m['id']} ({m['source']})\" for m in installed], flush=True) if installed else (print(f'  Descargando modelo recomendado \"{rec}\" (primera vez; puede tardar varios minutos segun tu conexion)...', flush=True), wp.ensure_whisper_model(rec), print(f'  [OK] Modelo \"{rec}\" descargado.', flush=True)))"
if errorlevel 1 (
    echo   [AVISO] No se pudo descargar el modelo Whisper ahora. Se descargara automaticamente en la primera transcripcion.
)

if exist "crear_acceso_directo.bat" (
    call crear_acceso_directo.bat --silent
)

:: ====================================================================
:: [8/8] VERIFICACION FINAL COMPLETA
:: ====================================================================
echo.
echo [8/8] Ejecutando verificacion final del entorno...
echo.
backend\.venv\Scripts\python.exe backend\verificar_entorno.py
exit /b %ERRORLEVEL%

:: ====================================================================
:: SUBRUTINAS AUXILIARES
:: ====================================================================
:try_python
if not exist "%~1" exit /b 1
"%~1" -c "import sys, struct; sys.exit(0 if (sys.version_info[:2] in ((3,11),(3,12)) and struct.calcsize('P')*8==64) else 1)" >nul 2>&1
if errorlevel 1 exit /b 1
set "PYTHON_EXE=%~1"
exit /b 0

:download_file
set "DL_URL=%~1"
set "DL_OUT=%~2"
where curl.exe >nul 2>&1
if not errorlevel 1 (
    curl.exe -L --fail --retry 2 -o "%DL_OUT%" "%DL_URL%"
    if not errorlevel 1 if exist "%DL_OUT%" exit /b 0
)
echo   Usando PowerShell ^(TLS 1.2^) para descargar...
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri $env:DL_URL -OutFile $env:DL_OUT -UseBasicParsing"
if errorlevel 1 exit /b 1
if not exist "%DL_OUT%" exit /b 1
exit /b 0

:ensure_user_path
set "NEW_DIR=%~1"
if "%NEW_DIR%"=="" exit /b 0
if not exist "%NEW_DIR%" exit /b 0
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d = $env:NEW_DIR.TrimEnd('\'); $cur = [Environment]::GetEnvironmentVariable('Path', 'User'); if (-not $cur) { $cur = '' }; $parts = $cur -split ';' | Where-Object { $_.Trim() -ne '' }; $exists = $parts | Where-Object { $_.TrimEnd('\').ToLower() -eq $d.ToLower() }; if (-not $exists) { $updated = ($parts + $d) -join ';'; [Environment]::SetEnvironmentVariable('Path', $updated, 'User') }" >nul 2>&1
exit /b 0

:fin_error
echo.
echo ====================================================================
echo   ERROR: La instalacion no se pudo completar.
echo   Revisa instalacion_win10.log y ejecuta verificar_entorno.bat.
echo ====================================================================
exit /b 1

@echo off
setlocal
cd /d "%~dp0"
title Verificacion del Entorno - Transcriptor y Resumen IA

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

:: Anadir rutas estandar de Windows 10 a la sesion actual si existen
if exist "%ProgramFiles%\nodejs" set "PATH=%ProgramFiles%\nodejs;%PATH%"
if exist "%APPDATA%\npm" set "PATH=%APPDATA%\npm;%PATH%"
if exist "%LOCALAPPDATA%\Programs\ffmpeg\bin" set "PATH=%LOCALAPPDATA%\Programs\ffmpeg\bin;%PATH%"
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links" set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
if exist "C:\ffmpeg\bin" set "PATH=C:\ffmpeg\bin;%PATH%"
if exist "%~dp0bin" set "PATH=%~dp0bin;%PATH%"

if exist "backend\.venv\Scripts\python.exe" (
    backend\.venv\Scripts\python.exe backend\verificar_entorno.py
    set "RC=%ERRORLEVEL%"
) else (
    echo [AVISO] Aun no existe backend\.venv. Ejecutando chequeo basico con Python del sistema...
    where python >nul 2>&1
    if errorlevel 1 (
        echo [ERROR] No se encontro Python ni backend\.venv. Ejecuta primero instalar_en_win10.bat.
        set "RC=1"
    ) else (
        python backend\verificar_entorno.py
        set "RC=%ERRORLEVEL%"
    )
)

echo.
if "%NO_PAUSE%"=="0" pause
exit /b %RC%

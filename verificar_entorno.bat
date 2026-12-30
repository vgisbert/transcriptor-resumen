@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title Verificacion del Entorno - Transcriptor y Resumen IA

set "NO_PAUSE=0"
if /I "%~1"=="--no-pause" set "NO_PAUSE=1"

:: Anadir rutas estandar de Windows 10 a la sesion actual si existen
if exist "%LOCALAPPDATA%\Programs\Python\Python312" set "PATH=%LOCALAPPDATA%\Programs\Python\Python312;%LOCALAPPDATA%\Programs\Python\Python312\Scripts;%PATH%"
if exist "%LOCALAPPDATA%\Programs\Python\Python311" set "PATH=%LOCALAPPDATA%\Programs\Python\Python311;%LOCALAPPDATA%\Programs\Python\Python311\Scripts;%PATH%"
if exist "%ProgramFiles%\nodejs" set "PATH=%ProgramFiles%\nodejs;%PATH%"
if exist "%LOCALAPPDATA%\Programs\nodejs" set "PATH=%LOCALAPPDATA%\Programs\nodejs;%PATH%"
if exist "%APPDATA%\npm" set "PATH=%APPDATA%\npm;%PATH%"
if exist "%LOCALAPPDATA%\Programs\ffmpeg\bin" set "PATH=%LOCALAPPDATA%\Programs\ffmpeg\bin;%PATH%"
if exist "%LOCALAPPDATA%\Microsoft\WinGet\Links" set "PATH=%LOCALAPPDATA%\Microsoft\WinGet\Links;%PATH%"
if exist "C:\ffmpeg\bin" set "PATH=C:\ffmpeg\bin;%PATH%"
if exist "%~dp0bin" set "PATH=%~dp0bin;%PATH%"

set "RC=1"
if exist "backend\.venv\Scripts\python.exe" goto :run_venv

echo [AVISO] Aun no existe backend\.venv. Ejecutando chequeo basico con Python del sistema...
where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] No se encontro Python ni backend\.venv. Ejecuta primero instalar_en_win10.bat.
    set "RC=1"
    goto :fin
)
python backend\verificar_entorno.py
set "RC=%ERRORLEVEL%"
goto :fin

:run_venv
backend\.venv\Scripts\python.exe backend\verificar_entorno.py
set "RC=%ERRORLEVEL%"

:fin
echo.
if "%NO_PAUSE%"=="0" pause
exit /b %RC%

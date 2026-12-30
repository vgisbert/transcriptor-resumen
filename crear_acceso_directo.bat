@echo off
setlocal EnableExtensions
title Crear Acceso Directo - Transcriptor y Resumen IA

set "BASE_DIR=%~dp0"
if "%BASE_DIR:~-1%"=="\" set "BASE_DIR=%BASE_DIR:~0,-1%"
set "TARGET=%BASE_DIR%\arrancar.bat"
set "ICON=%BASE_DIR%\assets\icon.ico"
set "LINK_LOCAL=%BASE_DIR%\Transcriptor y Resumen IA.lnk"

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell; " ^
  "$sc = $ws.CreateShortcut($env:LINK_LOCAL); " ^
  "$sc.TargetPath = $env:TARGET; " ^
  "$sc.WorkingDirectory = $env:BASE_DIR; " ^
  "$sc.IconLocation = ($env:ICON + ',0'); " ^
  "$sc.WindowStyle = 7; " ^
  "$sc.Description = 'Transcriptor de streaming, video y audio con Resumen IA'; " ^
  "$sc.Save()"

if errorlevel 1 (
    echo [ERROR] No se pudo crear el acceso directo.
    if /I not "%~1"=="--silent" pause
    exit /b 1
)

echo [OK] Acceso directo creado en: "%LINK_LOCAL%"

if /I "%~1"=="--desktop" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command ^
      "$ws = New-Object -ComObject WScript.Shell; " ^
      "$desk = [Environment]::GetFolderPath('Desktop'); " ^
      "$lnk = Join-Path $desk 'Transcriptor y Resumen IA.lnk'; " ^
      "$sc = $ws.CreateShortcut($lnk); " ^
      "$sc.TargetPath = $env:TARGET; " ^
      "$sc.WorkingDirectory = $env:BASE_DIR; " ^
      "$sc.IconLocation = ($env:ICON + ',0'); " ^
      "$sc.WindowStyle = 7; " ^
      "$sc.Description = 'Transcriptor de streaming, video y audio con Resumen IA'; " ^
      "$sc.Save(); " ^
      "Write-Host ('[OK] Acceso directo creado en el Escritorio: ' + $lnk)"
)

if /I not "%~1"=="--silent" if /I not "%~1"=="--desktop" (
    echo.
    set /p "COPY_DESK=Deseas crear tambien una copia en el Escritorio? (S/N): "
    if /I "%COPY_DESK%"=="S" (
        call "%~f0" --desktop
    )
)
exit /b 0

@echo off
chcp 65001 >nul
title Instalar el Publicador de videos
echo Instalando el Publicador de videos. Esto tarda unos minutos la primera vez...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install.ps1"
if errorlevel 1 (
  echo.
  echo No se pudo terminar la instalacion. Saca una foto de esta ventana y mandasela a quien te paso el programa.
  pause
  exit /b 1
)
echo.
echo Listo. Ya podes cerrar esta ventana.
timeout /t 8 >nul

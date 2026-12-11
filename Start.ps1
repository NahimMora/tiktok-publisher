# Abre el programa (lo mismo que el ícono del escritorio).
$ErrorActionPreference = 'Stop'
$pythonw = Join-Path $PSScriptRoot '.venv/Scripts/pythonw.exe'
if (!(Test-Path -LiteralPath $pythonw)) { throw 'Primero ejecutá Instalar.cmd.' }
Start-Process -FilePath $pythonw -ArgumentList "`"$(Join-Path $PSScriptRoot 'launcher.pyw')`"" -WorkingDirectory $PSScriptRoot

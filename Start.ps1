$ErrorActionPreference = 'Stop'
$publisherPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
$publisherData = Join-Path $PSScriptRoot 'data'
if (!(Test-Path -LiteralPath $publisherPython) -or !(Test-Path -LiteralPath $publisherData)) {
    throw 'Primero ejecutá Install.ps1.'
}
$publisherHealth = 'http://127.0.0.1:8787/health'
$publisherReady = $false
try { $publisherReady = (Invoke-RestMethod $publisherHealth -TimeoutSec 1).ok } catch { }
if ($publisherReady) {
    Write-Output 'Ya hay un backend escuchando en el puerto 8787.'
    return
}
$publisherBackend = Start-Process -FilePath $publisherPython -ArgumentList 'run.py' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru -RedirectStandardError (Join-Path $publisherData 'backend.log')
for ($publisherTry = 0; $publisherTry -lt 20; $publisherTry += 1) {
    try {
        if ((Invoke-RestMethod $publisherHealth -TimeoutSec 1).ok) {
            Write-Output $publisherHealth
            return
        }
    } catch { }
    $publisherBackend.Refresh()
    if ($publisherBackend.HasExited) { break }
    Start-Sleep -Milliseconds 300
}
throw 'El backend no inició. Consultá data/backend.log y verificá que el puerto 8787 esté libre.'

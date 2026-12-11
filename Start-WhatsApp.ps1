$ErrorActionPreference = 'Stop'
$publisherNode = (Get-Command node.exe -ErrorAction Stop).Source
$publisherWorker = Join-Path $PSScriptRoot 'whatsapp/worker.mjs'
if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'whatsapp/node_modules'))) {
    throw 'Primero ejecuta Install-WhatsApp.ps1.'
}
if (!(Test-Path -LiteralPath (Join-Path $PSScriptRoot 'data/api-key'))) {
    throw 'Inicia primero el backend con Start.ps1.'
}
$publisherLock = Join-Path $PSScriptRoot 'data/whatsapp-worker.lock'
if (Test-Path -LiteralPath $publisherLock) {
    $publisherWorkerId = Get-Content -Raw -LiteralPath $publisherLock
    if ($publisherWorkerId -notmatch '^[0-9]+$') { throw 'El puente se esta iniciando.' }
    $publisherExisting = Get-Process -Id ([int]$publisherWorkerId) -ErrorAction SilentlyContinue
    if ($publisherExisting -and $publisherExisting.ProcessName -eq 'node') { throw 'Ya hay un puente de WhatsApp activo.' }
    Remove-Item -LiteralPath $publisherLock
}
& $publisherNode $publisherWorker

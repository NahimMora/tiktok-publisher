# Cierra el programa y la conexión con WhatsApp.
$ErrorActionPreference = 'Stop'
$key = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'data/api-key') -Raw
try {
    Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8787/api/local/stop' -TimeoutSec 3 -Headers @{Authorization = "Bearer $($key.Trim())"} | Out-Null
    Write-Output 'Programa detenido.'
} catch { Write-Output 'El programa no estaba abierto o está publicando.' }
$lock = Join-Path $PSScriptRoot 'data/whatsapp-worker.lock'
if (Test-Path -LiteralPath $lock) {
    $workerId = (Get-Content -Raw -LiteralPath $lock).Trim()
    if ($workerId -match '^[0-9]+$') {
        Get-Process -Id ([int]$workerId) -ErrorAction SilentlyContinue | Where-Object ProcessName -eq 'node' | Stop-Process -Force
    }
    Remove-Item -LiteralPath $lock -ErrorAction SilentlyContinue
}

$ErrorActionPreference = 'Stop'
$publisherKey = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'data/api-key') -Raw
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8787/api/local/stop' -TimeoutSec 3 -Headers @{Authorization = "Bearer $publisherKey"} | Out-Null
Write-Output 'Backend detenido.'

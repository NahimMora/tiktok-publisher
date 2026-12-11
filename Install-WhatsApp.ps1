$ErrorActionPreference = 'Stop'
$publisherNpm = (Get-Command npm.cmd -ErrorAction Stop).Source
$env:npm_config_cache = Join-Path $PSScriptRoot '.uv-cache/npm'
Push-Location -LiteralPath (Join-Path $PSScriptRoot 'whatsapp')
try {
    & $publisherNpm ci --ignore-scripts --no-fund --audit=false
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo instalar el puente.' }
} finally {
    Pop-Location
}

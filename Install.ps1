$ErrorActionPreference = 'Stop'
Push-Location -LiteralPath $PSScriptRoot
try {
    $env:UV_CACHE_DIR = Join-Path $PSScriptRoot '.uv-cache'
    if (!(Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
        uv venv --python 3.13 --no-python-downloads .venv
        if ($LASTEXITCODE -ne 0) { throw 'Se necesita Python 3.13 y uv.' }
    }
    uv pip sync --python .venv/Scripts/python.exe requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'No se pudieron instalar las dependencias.' }
    New-Item -ItemType Directory -Path data -Force | Out-Null
    $publisherSid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    icacls data /inheritance:r /grant:r "*${publisherSid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo proteger el directorio de datos.' }
} finally {
    Pop-Location
}

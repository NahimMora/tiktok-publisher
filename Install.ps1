# Instala el Publicador de videos para el usuario actual (no pide permisos de administrador).
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$root = $PSScriptRoot
$nodeVersion = 'v24.13.0'
$nodeDir = Join-Path $root ".tools/node-$nodeVersion-win-x64"

function Step($text) { Write-Host "`n> $text" -ForegroundColor Cyan }

Push-Location -LiteralPath $root
try {
    Step 'Revisando las herramientas'
    $uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
    if (-not $uv) {
        $uv = Join-Path $env:USERPROFILE '.local/bin/uv.exe'
        if (-not (Test-Path -LiteralPath $uv)) {
            Write-Host 'Descargando uv (instalador oficial de Astral)...'
            Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
        }
    }
    if (-not (Test-Path -LiteralPath $uv) -and -not (Get-Command $uv -ErrorAction SilentlyContinue)) { throw 'No se pudo instalar uv.' }
    $env:UV_CACHE_DIR = Join-Path $root '.uv-cache'

    Step 'Preparando Python'
    if (-not (Test-Path -LiteralPath '.venv/Scripts/python.exe')) {
        & $uv venv --python 3.13 .venv
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo preparar Python 3.13.' }
    }
    & $uv pip sync --python .venv/Scripts/python.exe requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'No se pudieron instalar las dependencias de Python.' }

    Step 'Preparando la parte de WhatsApp'
    if (-not (Test-Path -LiteralPath (Join-Path $nodeDir 'node.exe'))) {
        New-Item -ItemType Directory -Force -Path '.tools' | Out-Null
        $zip = Join-Path $root ".tools/node-$nodeVersion-win-x64.zip"
        $base = "https://nodejs.org/dist/$nodeVersion"
        Write-Host "Descargando Node.js $nodeVersion..."
        Invoke-WebRequest "$base/node-$nodeVersion-win-x64.zip" -OutFile $zip
        $sums = (Invoke-WebRequest "$base/SHASUMS256.txt" -UseBasicParsing).Content
        $expected = ($sums -split "`n" | Where-Object { $_ -match "  node-$nodeVersion-win-x64\.zip$" }) -replace '\s.*$', ''
        $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash.ToLower()
        if (-not $expected -or $actual -ne $expected.Trim().ToLower()) { throw 'La descarga de Node.js no pasó la verificación.' }
        Expand-Archive -LiteralPath $zip -DestinationPath '.tools' -Force
    }
    $env:Path = "$nodeDir;$env:Path"
    $env:npm_config_cache = Join-Path $root '.uv-cache/npm'
    Push-Location -LiteralPath (Join-Path $root 'whatsapp')
    try {
        & (Join-Path $nodeDir 'node.exe') (Join-Path $nodeDir 'node_modules/npm/bin/npm-cli.js') ci --ignore-scripts --no-fund --audit=false --loglevel=error
        if ($LASTEXITCODE -ne 0) { throw 'No se pudo instalar la parte de WhatsApp.' }
    } finally { Pop-Location }

    Step 'Protegiendo la carpeta de datos'
    New-Item -ItemType Directory -Path data -Force | Out-Null
    $sid = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
    icacls data /inheritance:r /grant:r "*${sid}:(OI)(CI)F" '*S-1-5-18:(OI)(CI)F' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'No se pudo proteger la carpeta de datos.' }

    Step 'Creando el ícono y el botón de la página'
    $pythonw = Join-Path $root '.venv/Scripts/pythonw.exe'
    $launcher = Join-Path $root 'launcher.pyw'
    $icon = Join-Path $root 'ui/icon.ico'
    $protocol = 'HKCU:\Software\Classes\tiktokpublisher'
    New-Item -Path "$protocol\shell\open\command" -Force | Out-Null
    Set-Item -Path $protocol -Value 'URL:Publicador de videos'
    New-ItemProperty -Path $protocol -Name 'URL Protocol' -Value '' -PropertyType String -Force | Out-Null
    New-Item -Path "$protocol\DefaultIcon" -Force | Out-Null
    Set-Item -Path "$protocol\DefaultIcon" -Value "`"$icon`""
    Set-Item -Path "$protocol\shell\open\command" -Value "`"$pythonw`" `"$launcher`" `"%1`""

    $shell = New-Object -ComObject WScript.Shell
    $places = @([Environment]::GetFolderPath('Desktop'), (Join-Path ([Environment]::GetFolderPath('Programs')) ''))
    foreach ($place in $places) {
        $link = $shell.CreateShortcut((Join-Path $place 'Publicador de videos.lnk'))
        $link.TargetPath = $pythonw
        $link.Arguments = "`"$launcher`""
        $link.WorkingDirectory = $root
        $link.IconLocation = $icon
        $link.Description = 'Publicar en TikTok los videos del grupo de WhatsApp'
        $link.Save()
    }

    Step 'Listo'
    Write-Host 'Abriendo el Publicador de videos...' -ForegroundColor Green
    Start-Process -FilePath $pythonw -ArgumentList "`"$launcher`"" -WorkingDirectory $root
} finally {
    Pop-Location
}

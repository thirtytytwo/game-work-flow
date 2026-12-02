$ErrorActionPreference = 'Stop'
$dir = Join-Path (Split-Path $PSScriptRoot -Parent) '.work'
New-Item -ItemType Directory -Force $dir | Out-Null
$tmp = Join-Path $dir ("decoder-{0}.tmp" -f [Guid]::NewGuid())
try {
    Invoke-WebRequest 'https://github.com/atenfyr/UAssetGUI/releases/download/v1.0.3/UAssetGUI.exe' -OutFile $tmp
    $hash = (Get-FileHash -LiteralPath $tmp -Algorithm SHA256).Hash
    if ($hash -ne '994075E07B4B3C8E2DC21D5FD965F457A54D866DCCA9FCB5EC99421DA3CCF0B3') {
        throw 'UAssetGUI SHA-256 mismatch'
    }
    Move-Item -LiteralPath $tmp -Destination (Join-Path $dir 'UAssetGUI.exe') -Force
} finally {
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp }
}


# Llamado por compilar.bat: pregunta la versión, la guarda en app\version.py y genera el instalador.
$ErrorActionPreference = "Stop"
trap { Write-Host ""; Write-Host $_.Exception.Message -ForegroundColor Red; exit 1 }
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$file = Join-Path $Root "app\version.py"
$text = [IO.File]::ReadAllText($file)
$m = [regex]::Match($text, '__version__ = "(\d+\.\d+\.\d+)"')
if (-not $m.Success) { throw "No encuentro __version__ en app\version.py" }
$current = $m.Groups[1].Value

Write-Host ""
Write-Host "Versión actual: $current" -ForegroundColor Cyan
$answer = Read-Host "Versión a compilar [Enter = $current]"
if (-not $answer) { $answer = $current }
if ($answer -notmatch '^\d+\.\d+\.\d+$') { throw "Versión no válida: '$answer' (formato 1.2.3)" }
if ($answer -ne $current) {
    $text = $text.Replace($m.Value, "__version__ = `"$answer`"")
    [IO.File]::WriteAllText($file, $text, (New-Object Text.UTF8Encoding $false))
    Write-Host "app\version.py -> $answer"
}

& (Join-Path $PSScriptRoot "build.ps1")
Write-Host ""
Write-Host "Instalador listo en dist\installer. Ejecútalo para instalar o actualizar AITOMIX." -ForegroundColor Green

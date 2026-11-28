# Llamado por vigilar.bat: vigila el proyecto y genera el instalador cada vez que guardas cambios.
#   - Mira app\, assets\ y los ficheros del instalador (no dist\, ni __pycache__).
#   - Espera a que pasen unos segundos sin cambios (para no compilar a medias mientras guardas).
#   - Si cambias algo mientras compila, al terminar vuelve a compilar.
param(
    [int]$QuietSeconds = 8,     # segundos sin cambios antes de compilar
    [switch]$Test               # pruebas: compilación simulada de 1 segundo
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Watched = @("app", "assets", "requirements.txt",
             "installer\aitomix.iss", "installer\aitomix.spec", "installer\build.ps1")

function Get-Snapshot {
    # One line per file (path, size, modification time); any edit, new file or deletion changes it
    $lines = Get-ChildItem -Recurse -File -Path $Watched -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pyc' } |
        Sort-Object FullName |
        ForEach-Object { "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)" }
    return ($lines -join "`n")
}

function Get-Version {
    $m = [regex]::Match([IO.File]::ReadAllText((Join-Path $Root "app\version.py")), '__version__ = "([\d.]+)"')
    return $m.Groups[1].Value
}

function Invoke-Build {
    $v = Get-Version
    Write-Host ""
    Write-Host ("[{0:HH:mm:ss}] Compilando AITOMIX {1}..." -f (Get-Date), $v) -ForegroundColor Cyan
    $t0 = Get-Date
    if ($Test) {
        Start-Sleep -Seconds 1
        $code = 0
    } else {
        # Separate process: a failed build must not stop the watcher
        $p = Start-Process powershell -ArgumentList @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
            (Join-Path $PSScriptRoot "build.ps1")) -NoNewWindow -Wait -PassThru
        $code = $p.ExitCode
    }
    $secs = [int]((Get-Date) - $t0).TotalSeconds
    if ($code -eq 0) {
        Write-Host ("[{0:HH:mm:ss}] Instalador listo ({1} s): dist\installer\AITOMIX-Setup-{2}.exe" -f (Get-Date), $secs, $v) -ForegroundColor Green
        if (-not $Test) { [console]::Beep(880, 150); [console]::Beep(1320, 200) }
    } else {
        Write-Host ("[{0:HH:mm:ss}] La compilación ha fallado (mira los mensajes de arriba). Sigo vigilando." -f (Get-Date)) -ForegroundColor Red
        if (-not $Test) { [console]::Beep(300, 500) }
    }
}

Write-Host "Vigilando $Root" -ForegroundColor Cyan
Write-Host "Cada vez que guardes cambios se generará el instalador. Cierra esta ventana (o Ctrl+C) para parar."

# Build right away if the current version has no installer yet or it is older than the code
$setup = Join-Path $Root "dist\installer\AITOMIX-Setup-$(Get-Version).exe"
$newest = Get-ChildItem -Recurse -File -Path $Watched -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\__pycache__\\' } | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$last = Get-Snapshot
if (-not (Test-Path $setup) -or $newest.LastWriteTime -gt (Get-Item $setup).LastWriteTime) {
    Write-Host "El instalador no está al día con el código."
    Invoke-Build
} else {
    Write-Host "El instalador ya está al día: $setup"
}

while ($true) {
    Start-Sleep -Seconds 2
    $now = Get-Snapshot
    if ($now -eq $last) { continue }
    Write-Host ("[{0:HH:mm:ss}] Cambios detectados; espero a que termines de guardar..." -f (Get-Date))
    # Debounce: wait until nothing has changed for $QuietSeconds
    $stable = 0
    while ($stable -lt $QuietSeconds) {
        Start-Sleep -Seconds 1
        $again = Get-Snapshot
        if ($again -eq $now) { $stable++ } else { $now = $again; $stable = 0 }
    }
    $last = $now   # snapshot taken before building: edits made during the build trigger another one
    Invoke-Build
}

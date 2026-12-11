# Llamado por vigilar_tests.bat: pasa los tests cada vez que se guardan cambios y deja el resultado en resultado.txt
param([int]$QuietSeconds = 4)
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
$Watched = @("app", "tests", "docs", "requirements.txt")
$Out = Join-Path $Root "resultado.txt"
$utf8 = New-Object System.Text.UTF8Encoding $false

function Get-Snapshot {
    $lines = Get-ChildItem -Recurse -File -Path $Watched -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pyc' } |
        Sort-Object FullName |
        ForEach-Object { "$($_.FullName)|$($_.Length)|$($_.LastWriteTimeUtc.Ticks)" }
    return ($lines -join "`n")
}

function Invoke-Tests {
    $t0 = Get-Date
    [IO.File]::WriteAllText($Out, "ESTADO: EJECUTANDO desde $($t0.ToString('HH:mm:ss'))`r`n", $utf8)
    Write-Host ("[{0:HH:mm:ss}] Pasando tests..." -f $t0) -ForegroundColor Cyan
    $env:PYTHONIOENCODING = "utf-8"; $env:PYTHONUTF8 = "1"
    $venv = Join-Path $Root ".venv-build\Scripts\python.exe"
    if (Test-Path $venv) { $exe = $venv; $args1 = @("tests\run_all.py") } else { $exe = "py"; $args1 = @("-3.13", "tests\run_all.py") }
    $so = Join-Path $Root "resultado.out"; $se = Join-Path $Root "resultado.err"
    $p = Start-Process -FilePath $exe -ArgumentList $args1 -WorkingDirectory $Root -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $so -RedirectStandardError $se
    $code = $p.ExitCode
    $secs = [int]((Get-Date) - $t0).TotalSeconds
    $body = ""
    if (Test-Path $so) { $body = [IO.File]::ReadAllText($so, $utf8) }
    if (($code -ne 0) -and (Test-Path $se)) {
        $err = ([IO.File]::ReadAllText($se, $utf8) -split "`r?`n" | Where-Object { $_ -notmatch "nanobind|leaked" }) | Select-Object -Last 15
        if ($err) { $body += "`r`n--- errores ---`r`n" + ($err -join "`r`n") + "`r`n" }
    }
    Remove-Item $so, $se -Force -ErrorAction SilentlyContinue
    if ($code -eq 0) { $state = "VERDE" } else { $state = "ROJO" }
    $final = "ESTADO: $state (fin $((Get-Date).ToString('HH:mm:ss')), $secs s)`r`n" + $body
    [IO.File]::WriteAllText($Out, $final, $utf8)
    if ($code -eq 0) {
        Write-Host ("[{0:HH:mm:ss}] VERDE ({1} s)" -f (Get-Date), $secs) -ForegroundColor Green
        [console]::Beep(880, 150); [console]::Beep(1320, 200)
    } else {
        Write-Host ("[{0:HH:mm:ss}] ROJO ({1} s): Claude lo lee en resultado.txt" -f (Get-Date), $secs) -ForegroundColor Red
        [console]::Beep(300, 500)
    }
}

Write-Host "Vigilando tests en $Root" -ForegroundColor Cyan
Write-Host "Deja esta ventana abierta. Cada vez que Claude guarde cambios pasa los tests y deja el resultado en resultado.txt."
$last = ""
$first = $true
while ($true) {
    $snap = Get-Snapshot
    if ($first -or $snap -ne $last) {
        $first = $false
        # wait until nothing changes for a few seconds (files are still being saved)
        do {
            $before = $snap
            Start-Sleep -Seconds $QuietSeconds
            $snap = Get-Snapshot
        } while ($snap -ne $before)
        $last = $snap
        Invoke-Tests
        $snap2 = Get-Snapshot
        if ($snap2 -ne $last) { $last = "" }    # changed while testing: run again
    }
    Start-Sleep -Seconds 2
}

# Llamado por vigilar_tests.bat: pasa los tests cada vez que se guardan cambios y deja el resultado en resultado.txt.
# Primero las rapidas (segundos); solo si van bien, las lentas. Asi el ROJO de un fallo real se ve enseguida.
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

function Run-Group($groupArg) {
    # Pasa un grupo (--rapidas o --lentas) y devuelve code/body/secs.
    $t0 = Get-Date
    $env:PYTHONIOENCODING = "utf-8"; $env:PYTHONUTF8 = "1"
    $venv = Join-Path $Root ".venv-build\Scripts\python.exe"
    if (Test-Path $venv) { $exe = $venv; $a = @("tests\run_all.py", $groupArg) } else { $exe = "py"; $a = @("-3.13", "tests\run_all.py", $groupArg) }
    $so = Join-Path $Root "resultado.out"; $se = Join-Path $Root "resultado.err"
    $p = Start-Process -FilePath $exe -ArgumentList $a -WorkingDirectory $Root -NoNewWindow -Wait -PassThru `
        -RedirectStandardOutput $so -RedirectStandardError $se
    $secs = [int]((Get-Date) - $t0).TotalSeconds
    $body = ""
    if (Test-Path $so) { $body = [IO.File]::ReadAllText($so, $utf8) }
    if (($p.ExitCode -ne 0) -and (Test-Path $se)) {
        $err = ([IO.File]::ReadAllText($se, $utf8) -split "`r?`n" | Where-Object { $_ -notmatch "nanobind|leaked" }) | Select-Object -Last 15
        if ($err) { $body += "`r`n--- errores ---`r`n" + ($err -join "`r`n") + "`r`n" }
    }
    Remove-Item $so, $se -Force -ErrorAction SilentlyContinue
    return @{ code = $p.ExitCode; body = $body; secs = $secs }
}

function Invoke-Tests {
    $t0 = Get-Date
    [IO.File]::WriteAllText($Out, "ESTADO: EJECUTANDO desde $($t0.ToString('HH:mm:ss'))`r`n", $utf8)
    Write-Host ("[{0:HH:mm:ss}] Pasando rapidas..." -f $t0) -ForegroundColor Cyan

    $r = Run-Group "--rapidas"
    if ($r.code -ne 0) {
        $final = "ESTADO: ROJO (rapidas, fin $((Get-Date).ToString('HH:mm:ss')), $($r.secs) s)`r`n" +
                 "(no se pasan las lentas hasta que las rapidas esten en verde)`r`n`r`n=== RAPIDAS ===`r`n" + $r.body
        [IO.File]::WriteAllText($Out, $final, $utf8)
        Write-Host ("[{0:HH:mm:ss}] ROJO en rapidas ({1} s): Claude lo lee en resultado.txt" -f (Get-Date), $r.secs) -ForegroundColor Red
        [console]::Beep(300, 500)
        return
    }

    Write-Host ("[{0:HH:mm:ss}] rapidas VERDE ({1} s). Pasando lentas..." -f (Get-Date), $r.secs) -ForegroundColor Green
    $l = Run-Group "--lentas"
    $tot = $r.secs + $l.secs
    if ($l.code -eq 0) { $state = "VERDE" } else { $state = "ROJO (lentas)" }
    $final = "ESTADO: $state (fin $((Get-Date).ToString('HH:mm:ss')), $tot s)`r`n`r`n=== RAPIDAS ===`r`n" + $r.body +
             "`r`n=== LENTAS ===`r`n" + $l.body
    [IO.File]::WriteAllText($Out, $final, $utf8)
    if ($l.code -eq 0) {
        Write-Host ("[{0:HH:mm:ss}] VERDE todo ({1} s)" -f (Get-Date), $tot) -ForegroundColor Green
        [console]::Beep(880, 150); [console]::Beep(1320, 200)
    } else {
        Write-Host ("[{0:HH:mm:ss}] ROJO en lentas ({1} s): Claude lo lee en resultado.txt" -f (Get-Date), $tot) -ForegroundColor Red
        [console]::Beep(300, 500)
    }
}

Write-Host "Vigilando tests en $Root" -ForegroundColor Cyan
Write-Host "Deja esta ventana abierta. Cada vez que se guarden cambios pasa los tests y deja el resultado en resultado.txt."
$last = ""
$first = $true
while ($true) {
    $snap = Get-Snapshot
    if ($first -or $snap -ne $last) {
        $first = $false
        do {
            $before = $snap
            Start-Sleep -Seconds $QuietSeconds
            $snap = Get-Snapshot
        } while ($snap -ne $before)
        $last = $snap
        Invoke-Tests
        $snap2 = Get-Snapshot
        if ($snap2 -ne $last) { $last = "" }
    }
    Start-Sleep -Seconds 2
}

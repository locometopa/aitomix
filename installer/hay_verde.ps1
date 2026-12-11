# Salida 0 si resultado.txt dice VERDE y ningun fichero de app\, tests\ o docs\ es mas nuevo que el.
$Root = Split-Path -Parent $PSScriptRoot
$res = Join-Path $Root "resultado.txt"
if (-not (Test-Path $res)) { exit 1 }
if (-not (Select-String -Path $res -Pattern "ESTADO: VERDE" -Quiet)) { exit 1 }
$t = (Get-Item $res).LastWriteTimeUtc
$paths = @("app", "tests", "docs") | ForEach-Object { Join-Path $Root $_ }
$newer = Get-ChildItem -Recurse -File -Path $paths -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\__pycache__\\' -and $_.Extension -ne '.pyc' -and $_.LastWriteTimeUtc -gt $t } |
    Select-Object -First 1
if ($newer) { exit 1 }
exit 0

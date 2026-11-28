<#
.SYNOPSIS
  Publishes a new AITOMIX version: bumps app\version.py, commits everything and pushes.
  GitHub Actions (.github\workflows\release.yml) then builds the installer and publishes
  the release; installed copies offer the update on their next start.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\release.ps1 "Arreglado el botón Cue"
  powershell -ExecutionPolicy Bypass -File installer\release.ps1 "Nuevo efecto" -Part minor
#>
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Message,
    [ValidateSet("patch", "minor", "major")][string]$Part = "patch"
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$branch = (git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne "main") { throw "Estás en la rama '$branch'; las versiones se publican desde 'main'." }
git fetch -q origin main
if ((git rev-list --count HEAD..origin/main).Trim() -ne "0") { throw "origin/main tiene cambios que no tienes: haz 'git pull' primero." }

$file = Join-Path $Root "app\version.py"
$text = [IO.File]::ReadAllText($file)
$m = [regex]::Match($text, '__version__ = "(\d+)\.(\d+)\.(\d+)"')
if (-not $m.Success) { throw "No encuentro __version__ en app\version.py" }
[int]$maj = $m.Groups[1].Value; [int]$min = $m.Groups[2].Value; [int]$pat = $m.Groups[3].Value
switch ($Part) {
    "major" { $maj++; $min = 0; $pat = 0 }
    "minor" { $min++; $pat = 0 }
    "patch" { $pat++ }
}
$new = "$maj.$min.$pat"
$text = $text.Replace($m.Value, "__version__ = `"$new`"")
[IO.File]::WriteAllText($file, $text, (New-Object Text.UTF8Encoding $false))

git add -A
git commit -q -m "AITOMIX $new`: $Message"
git push -q origin main
$repo = (gh repo view --json nameWithOwner -q .nameWithOwner).Trim()
Write-Host "Versión $new subida. GitHub está compilando el instalador:" -ForegroundColor Green
Write-Host "  https://github.com/$repo/actions"
Write-Host "Cuando termine (unos 10 min) estará en https://github.com/$repo/releases/tag/v$new"

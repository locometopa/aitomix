<#
.SYNOPSIS
  Builds AITOMIX: PyInstaller bundle -> self-test -> Inno Setup installer -> SHA-256.

.DESCRIPTION
  The version comes from app\version.py (__version__). Output:
    dist\installer\AITOMIX-Setup-<version>.exe
    dist\installer\AITOMIX-Setup-<version>.exe.sha256

  -Publish also creates the GitHub Release v<version> (needs `gh` logged in and
  UPDATE_REPO set in app\version.py); installed copies will then offer the update.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\build.ps1
  powershell -ExecutionPolicy Bypass -File installer\build.ps1 -Publish -Notes "Fixes the cue button"
#>
param(
    [switch]$Publish,
    [string]$Notes = "",
    [switch]$SkipSelfTest
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Step($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }

# Build in an isolated virtualenv: only the app's dependencies get bundled
# (a global Python with e.g. torch installed would otherwise bloat the build).
$Py = Join-Path $Root ".venv-build\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Step "Creating build virtualenv (.venv-build)"
    & python -m venv (Join-Path $Root ".venv-build")
    & $Py -m pip install -q --upgrade pip
    & $Py -m pip install -q -r (Join-Path $PSScriptRoot "requirements-build.txt")  # pinned, reproducible builds
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
}

# --- version -----------------------------------------------------------------
$Version = (& $Py -c "import sys; sys.path.insert(0, 'app'); import version; print(version.__version__)").Trim()
$Repo = (& $Py -c "import sys; sys.path.insert(0, 'app'); import version; print(version.UPDATE_REPO)").Trim()
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw "Invalid version '$Version' in app\version.py" }
Step "AITOMIX $Version"

# --- tools -------------------------------------------------------------------
& $Py -m PyInstaller --version | Out-Null
if ($LASTEXITCODE -ne 0) { throw "PyInstaller missing: python -m pip install pyinstaller" }
$Iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $Iscc) { throw "Inno Setup 6 not found: winget install JRSoftware.InnoSetup" }

# --- icon + Windows version resource ------------------------------------------
$BuildDir = Join-Path $PSScriptRoot "build"
New-Item -ItemType Directory -Force $BuildDir | Out-Null
if (-not (Test-Path "$PSScriptRoot\aitomix.ico")) { & $Py "$PSScriptRoot\make_icon.py" | Out-Null }
$v = $Version.Split(".")
@"
VSVersionInfo(
  ffi=FixedFileInfo(filevers=($($v[0]), $($v[1]), $($v[2]), 0), prodvers=($($v[0]), $($v[1]), $($v[2]), 0)),
  kids=[StringFileInfo([StringTable('040A04B0', [
    StringStruct('CompanyName', 'AITOMIX'),
    StringStruct('FileDescription', 'AITOMIX'),
    StringStruct('FileVersion', '$Version'),
    StringStruct('ProductName', 'AITOMIX'),
    StringStruct('ProductVersion', '$Version'),
    StringStruct('OriginalFilename', 'AITOMIX.exe')])]),
    VarFileInfo([VarStruct('Translation', [0x040A, 1200])])]
)
"@ | Set-Content -Encoding UTF8 (Join-Path $BuildDir "version_info.txt")

# --- bundle ------------------------------------------------------------------
Step "PyInstaller"
& $Py -m PyInstaller --noconfirm --clean --log-level WARN `
    --distpath (Join-Path $Root "dist") --workpath (Join-Path $BuildDir "pyinstaller") `
    (Join-Path $PSScriptRoot "aitomix.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed" }
$Bundle = Join-Path $Root "dist\AITOMIX"

# --- self-test of the frozen app ---------------------------------------------
if (-not $SkipSelfTest) {
    Step "Self-test"
    $report = Join-Path $env:TEMP "aitomix_selftest.txt"
    Remove-Item $report -ErrorAction SilentlyContinue
    $p = Start-Process -FilePath (Join-Path $Bundle "AITOMIX.exe") -ArgumentList "--selftest" -PassThru -Wait
    if (Test-Path $report) { Get-Content $report | ForEach-Object { Write-Host "    $_" } }
    if ($p.ExitCode -ne 0) { throw "Self-test failed (exit $($p.ExitCode))" }
}

# --- installer ---------------------------------------------------------------
Step "Inno Setup"
$OutDir = Join-Path $Root "dist\installer"
New-Item -ItemType Directory -Force $OutDir | Out-Null
& $Iscc /Q "/DMyAppVersion=$Version" "/DSourceDir=$Bundle" "/DOutputDir=$OutDir" (Join-Path $PSScriptRoot "aitomix.iss")
if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
$Setup = Join-Path $OutDir "AITOMIX-Setup-$Version.exe"
$hash = (Get-FileHash -Algorithm SHA256 $Setup).Hash.ToLower()
"$hash  AITOMIX-Setup-$Version.exe" | Set-Content -Encoding ASCII "$Setup.sha256"
$mb = [math]::Round((Get-Item $Setup).Length / 1MB, 1)
Step "Done: $Setup ($mb MB)"
Write-Host "    SHA-256 $hash"

# --- publish -----------------------------------------------------------------
if ($Publish) {
    if (-not $Repo) { throw "Set UPDATE_REPO = 'owner/name' in app\version.py before publishing" }
    Step "GitHub Release v$Version on $Repo"
    if (-not $Notes) { $Notes = "AITOMIX $Version" }
    & gh release create "v$Version" $Setup "$Setup.sha256" --repo $Repo --title "AITOMIX $Version" --notes $Notes
    if ($LASTEXITCODE -ne 0) { throw "gh release create failed" }
}

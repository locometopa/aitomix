<#
.SYNOPSIS
  Builds AITOMIX: PyInstaller bundle -> self-test -> Inno Setup installer (or portable .zip) -> SHA-256.

.DESCRIPTION
  The version comes from app\version.py (__version__). Output:
    dist\installer\AITOMIX-Setup-<version>.exe       (default)
    dist\installer\AITOMIX-<version>-portable.zip     (-Portable: no Inno Setup, unzip and run)
    + a .sha256 next to it.
  Normally run through compilar.bat, which asks for the version first.

  Switches:
    -Portable     package the bundle as a .zip instead of an Inno Setup installer (faster, no
                  Inno Setup needed, no admin to run: unzip and launch AITOMIX.exe).
    -Fast         skip PyInstaller's --clean (reuses the previous build: much faster when you
                  rebuild often; use a full build for a release).
    -SkipSelfTest skip launching the frozen app to smoke-test it.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File installer\build.ps1
  powershell -ExecutionPolicy Bypass -File installer\build.ps1 -Portable -Fast
#>
param(
    [switch]$SkipSelfTest,
    [switch]$Portable,
    [switch]$Fast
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
    # onnxruntime-directml has no wheels for the newest Python (3.15 fails), so pick a supported one.
    $Launcher = $null
    foreach ($v in "3.13", "3.12", "3.14", "3.11") {
        & py "-$v" -c "import sys" 2>$null
        if ($LASTEXITCODE -eq 0) { $Launcher = $v; break }
    }
    if (-not $Launcher) { throw "Need Python 3.11-3.14 (3.15 is not supported by onnxruntime-directml). Install 3.13 from python.org." }
    Step "Using Python $Launcher"
    & py "-$Launcher" -m venv (Join-Path $Root ".venv-build")
    & $Py -m pip install -q --upgrade pip
    & $Py -m pip install -q -r (Join-Path $PSScriptRoot "requirements-build.txt")  # pinned, reproducible builds
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
}

# --- version -----------------------------------------------------------------
$Version = (& $Py -c "import sys; sys.path.insert(0, 'app'); import version; print(version.__version__)").Trim()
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
if (-not $Iscc -and -not $Portable) { throw "Inno Setup 6 not found: winget install JRSoftware.InnoSetup (or use -Portable for a .zip)" }
# AI stems model: neither in git nor in the installer (174 MB). The app downloads it on first
# use from the GitHub release "models-v1" (see MODEL_URL in app\stems.py).
# (find_spec prints nothing: PowerShell 5.1 turns a native command's stderr into an error)
& $Py -c "import importlib.util as u, sys; sys.exit(0 if u.find_spec('onnxruntime') and u.find_spec('yt_dlp') else 1)"
if ($LASTEXITCODE -ne 0) {
    Step "Installing new dependencies (onnxruntime-directml, yt-dlp) into .venv-build"
    & $Py -m pip install -q -r (Join-Path $PSScriptRoot "requirements-build.txt")
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
}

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
# --clean forces a full rebuild (safest, slowest). -Fast reuses the cache for quick iteration.
Step ("PyInstaller" + $(if ($Fast) { " (fast, incremental)" } else { "" }))
$pyiArgs = @("-m", "PyInstaller", "--noconfirm", "--log-level", "WARN",
             "--distpath", (Join-Path $Root "dist"),
             "--workpath", (Join-Path $BuildDir "pyinstaller"))
if (-not $Fast) { $pyiArgs += "--clean" }
$pyiArgs += (Join-Path $PSScriptRoot "aitomix.spec")
& $Py @pyiArgs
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

# --- package: portable .zip or Inno Setup installer --------------------------
$OutDir = Join-Path $Root "dist\installer"
New-Item -ItemType Directory -Force $OutDir | Out-Null
if ($Portable) {
    Step "Portable zip"
    $Setup = Join-Path $OutDir "AITOMIX-$Version-portable.zip"
    Remove-Item $Setup -ErrorAction SilentlyContinue
    # Compress the whole bundle folder so it unzips to AITOMIX\AITOMIX.exe
    Compress-Archive -Path $Bundle -DestinationPath $Setup -CompressionLevel Optimal
    $Name = "AITOMIX-$Version-portable.zip"
} else {
    Step "Inno Setup"
    & $Iscc /Q "/DMyAppVersion=$Version" "/DSourceDir=$Bundle" "/DOutputDir=$OutDir" (Join-Path $PSScriptRoot "aitomix.iss")
    if ($LASTEXITCODE -ne 0) { throw "ISCC failed" }
    $Setup = Join-Path $OutDir "AITOMIX-Setup-$Version.exe"
    $Name = "AITOMIX-Setup-$Version.exe"
}
$hash = (Get-FileHash -Algorithm SHA256 $Setup).Hash.ToLower()
"$hash  $Name" | Set-Content -Encoding ASCII "$Setup.sha256"
$mb = [math]::Round((Get-Item $Setup).Length / 1MB, 1)
Step "Done: $Setup ($mb MB)"
Write-Host "    SHA-256 $hash"

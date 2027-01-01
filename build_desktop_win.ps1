<#
.SYNOPSIS
  Build the unified Tauri v2 + Python Sidecar Windows portable package.
#>
param(
    [string]$Version = "0.9.2",
    [string]$OutputDir = "",
    [string]$PythonExe = "",
    [switch]$SkipBackendBuild
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

if (-not $OutputDir) {
    $OutputDir = Join-Path $Root "dist\release-v$Version"
}

if (-not $PythonExe) {
    $candidates = @(
        (Join-Path $Root ".packenv313\Scripts\python.exe"),
        (Join-Path (Split-Path -Parent $Root) "live-interpreter\.packenv313\Scripts\python.exe"),
        (Join-Path $Root ".venv\Scripts\python.exe")
    )
    $PythonExe = ($candidates | Where-Object { Test-Path $_ } | Select-Object -First 1)
    if (-not $PythonExe) { $PythonExe = (Get-Command python).Source }
}
$PyInstallerExe = Join-Path (Split-Path -Parent $PythonExe) "pyinstaller.exe"

# Ensure Rust + optional WinLibs MinGW tools are on PATH
if (Test-Path "$env:USERPROFILE\.cargo\bin") {
    $env:PATH = "$env:USERPROFILE\.cargo\bin;$env:PATH"
}
$windres = Get-Command windres -ErrorAction SilentlyContinue
if (-not $windres) {
    $found = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter "windres.exe" -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($found) {
        $env:PATH = "$($found.DirectoryName);$env:PATH"
    }
}

Write-Host "==> 1. Building shared React/Vite/Tailwind frontend..."
Set-Location (Join-Path $Root "desktop")
if (-not (Test-Path "node_modules")) {
    & npm.cmd ci --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm ci failed" }
}
& npm.cmd run build
if ($LASTEXITCODE -ne 0) { throw "Frontend build failed" }

Write-Host "==> 2. Compiling Tauri v2 desktop shell..."
Set-Location (Join-Path $Root "desktop\src-tauri")
& cargo build --release --features custom-protocol
if ($LASTEXITCODE -ne 0) { throw "Cargo build failed" }

$TauriExe = Join-Path $Root "desktop\src-tauri\target\release\live-interpreter-desktop.exe"
if (-not (Test-Path $TauriExe)) {
    throw "Expected Tauri binary not found: $TauriExe"
}

Set-Location $Root
if (-not $SkipBackendBuild) {
    Write-Host "==> 3. Freezing LiveInterpreterBackend.exe via PyInstaller..."
    & $PythonExe -m PyInstaller --noconfirm --clean LiveInterpreterBackend.spec
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller backend build failed" }
}

Write-Host "==> 4. Assembling Windows portable package (v$Version)..."
$PkgName = "LiveInterpreter-v$Version-desktop-portable"
$PkgDir = Join-Path $OutputDir $PkgName
$PkgZip = Join-Path $OutputDir "$PkgName.zip"
$ShaFile = Join-Path $OutputDir "SHA256SUMS-v$Version.txt"

if (Test-Path $PkgDir) { Remove-Item $PkgDir -Recurse -Force }
if (Test-Path $PkgZip) { Remove-Item $PkgZip -Force }
New-Item -ItemType Directory -Force -Path $PkgDir, "$PkgDir\backend", "$PkgDir\tools", "$PkgDir\edge_extension", "$PkgDir\hotwords", "$PkgDir\docs" | Out-Null

Copy-Item $TauriExe (Join-Path $PkgDir "LiveInterpreter.exe") -Force

# If built with x86_64-pc-windows-gnu, ship WebView2Loader.dll alongside the exe.
$directWv2 = Join-Path $Root "desktop\src-tauri\target\release\WebView2Loader.dll"
if (Test-Path $directWv2) {
    Copy-Item $directWv2 (Join-Path $PkgDir "WebView2Loader.dll") -Force
} else {
    $wv2Dll = Get-ChildItem (Join-Path $Root "desktop\src-tauri\target\release") -Recurse -Filter "WebView2Loader.dll" -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -match "x64" } |
        Select-Object -First 1
    if ($wv2Dll) {
        Copy-Item $wv2Dll.FullName (Join-Path $PkgDir "WebView2Loader.dll") -Force
    }
}

Copy-Item (Join-Path $Root "dist\LiveInterpreterBackend\*") (Join-Path $PkgDir "backend") -Recurse -Force
if (Test-Path (Join-Path $Root "tools\ProcessAudio.exe")) {
    Copy-Item (Join-Path $Root "tools\ProcessAudio.exe") (Join-Path $PkgDir "tools") -Force
}
if (Test-Path (Join-Path $Root "tools\export_transcript_logs.bat")) {
    Copy-Item (Join-Path $Root "tools\export_transcript_logs.bat") (Join-Path $PkgDir "tools") -Force
}
Copy-Item (Join-Path $Root "edge_extension\*") (Join-Path $PkgDir "edge_extension") -Recurse -Force
Copy-Item (Join-Path $Root "hotwords\yumemita_bangdream_strict.txt") (Join-Path $PkgDir "hotwords") -Force
Copy-Item (Join-Path $Root "hotwords\yumemita_bangdream.txt") (Join-Path $PkgDir "hotwords") -Force
Copy-Item (Join-Path $Root "hotwords\yumemita_background.md") (Join-Path $PkgDir "hotwords") -Force
Copy-Item (Join-Path $Root "README.md") $PkgDir -Force
if (Test-Path (Join-Path $Root "RELEASE_NOTES.md")) {
    Copy-Item (Join-Path $Root "RELEASE_NOTES.md") $PkgDir -Force
}
if (Test-Path (Join-Path $Root "docs")) {
    Copy-Item (Join-Path $Root "docs\*") (Join-Path $PkgDir "docs") -Recurse -Force
}
$SkillSrc = Join-Path $Root ".agents\skills\hotword-onboarding"
if (Test-Path $SkillSrc) {
    $SkillDst = Join-Path $PkgDir ".agents\skills\hotword-onboarding"
    New-Item -ItemType Directory -Force -Path $SkillDst | Out-Null
    Copy-Item (Join-Path $SkillSrc "*") $SkillDst -Recurse -Force
}

& $PythonExe -c "
import os, time, zipfile
from pathlib import Path
src = Path(r'$PkgDir')
dst = Path(r'$PkgZip')
for attempt in range(5):
    try:
        if dst.exists(): dst.unlink()
        with zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            for item in sorted(src.rglob('*')):
                if item.is_file():
                    zf.write(item, item.relative_to(src))
        break
    except PermissionError:
        if attempt == 4: raise
        time.sleep(1.5)
"
if ($LASTEXITCODE -ne 0) { throw "Portable zip creation failed" }
$hash = (Get-FileHash $PkgZip -Algorithm SHA256).Hash.ToLowerInvariant()
"$hash  $PkgName.zip" | Set-Content -Path $ShaFile -Encoding ascii

$sizeMB = [math]::Round((Get-Item $PkgZip).Length / 1MB, 2)
Write-Host ""
Write-Host "Build complete!"
Write-Host "  Folder: $PkgDir"
Write-Host "  Zip:    $PkgZip ($sizeMB MB)"
Write-Host "  SHA256: $hash"

$ErrorActionPreference = "Stop"

$workspaceRoot = Split-Path -Parent $PSScriptRoot
$installerDir = $PSScriptRoot
$appImageDir = Join-Path $workspaceRoot "dist\SalesforceDataQualityManager"
$distInstallerDir = Join-Path $workspaceRoot "dist\installer"
$pyBuildTemp = Join-Path $installerDir "pybuild_tmp"

$pythonExe = @(
    "$env:LOCALAPPDATA\Programs\Python311\python.exe",
    "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
    "C:\Python311\python.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if (-not $pythonExe) {
    $cmdPy = (Get-Command python -ErrorAction SilentlyContinue).Source
    if ($cmdPy -and ($cmdPy -notmatch "WindowsApps")) {
        $pythonExe = $cmdPy
    }
}
if (-not $pythonExe) {
    Write-Error "Python 3.11 interpreter not found for PyInstaller installer packaging."
    exit 1
}

$excludeArgs = @(
    "--exclude-module", "fastapi",
    "--exclude-module", "uvicorn",
    "--exclude-module", "starlette",
    "--exclude-module", "pydantic",
    "--exclude-module", "pydantic_core",
    "--exclude-module", "sqlalchemy",
    "--exclude-module", "httpx",
    "--exclude-module", "httpcore",
    "--exclude-module", "cryptography",
    "--exclude-module", "rapidfuzz",
    "--exclude-module", "jellyfish",
    "--exclude-module", "phonenumbers",
    "--exclude-module", "pandas",
    "--exclude-module", "numpy",
    "--exclude-module", "matplotlib",
    "--exclude-module", "scipy",
    "--exclude-module", "tkinter",
    "--exclude-module", "unittest",
    "--exclude-module", "pydoc",
    "--exclude-module", "doctest"
)

if (!(Test-Path $distInstallerDir)) {
    New-Item -ItemType Directory -Force -Path $distInstallerDir | Out-Null
}
if (Test-Path $pyBuildTemp) {
    Remove-Item $pyBuildTemp -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $pyBuildTemp | Out-Null

$appIcon = Join-Path $appImageDir "SalesforceDataQualityManager.ico"

Write-Host ">>> [1/6] Packaging standalone Python Uninstaller (uninstall.exe)..." -ForegroundColor Cyan
$uninstallPy = Join-Path $installerDir "uninstall_app.py"
$uninstallArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--noconsole",
    "--name", "uninstall",
    "--distpath", $appImageDir,
    "--workpath", (Join-Path $pyBuildTemp "uninstall_work"),
    "--specpath", $pyBuildTemp
)
if (Test-Path $appIcon) {
    $uninstallArgs += @("--icon", $appIcon)
}
$uninstallArgs += $excludeArgs
$uninstallArgs += $uninstallPy

& $pythonExe @uninstallArgs
if ($LASTEXITCODE -ne 0) {
    Write-Error "Uninstaller PyInstaller packaging failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}
$uninstallExe = Join-Path $appImageDir "uninstall.exe"
Write-Host "Uninstaller packaged successfully: $uninstallExe"

Write-Host "`n>>> [2/6] Staging Python PyInstaller Native Messaging Host (SalesforceDataQualityManager-NativeHost.exe)..." -ForegroundColor Cyan
$pyNativeHostSrc = Join-Path $workspaceRoot "backend-python\dist\SalesforceDataQualityManager-NativeHost.exe"
$nativeHostExe = Join-Path $appImageDir "SalesforceDataQualityManager-NativeHost.exe"
if (!(Test-Path $pyNativeHostSrc)) {
    Write-Error "Python Native Messaging Host executable not found at $pyNativeHostSrc. Build SalesforceDataQualityManager-NativeHost.spec first."
    exit 1
}
Copy-Item -Path $pyNativeHostSrc -Destination $nativeHostExe -Force
Write-Host "Python Native Messaging Host staged successfully: $nativeHostExe"

Write-Host "`n>>> [3/6] Copying CLI control utility (salesforce-dqm-ctl.cmd)..." -ForegroundColor Cyan
$ctlSrc = Join-Path $installerDir "salesforce-dqm-ctl.cmd"
$ctlDest = Join-Path $appImageDir "salesforce-dqm-ctl.cmd"
Copy-Item -Path $ctlSrc -Destination $ctlDest -Force
Write-Host "CLI control script copied."

Write-Host "`n>>> [4/6] Compressing application payload into payload.zip..." -ForegroundColor Cyan
$payloadZip = Join-Path $installerDir "payload.zip"
if (Test-Path $payloadZip) {
    Remove-Item $payloadZip -Force
}
& $pythonExe -c "import os, zipfile, sys; src, dst = sys.argv[1], sys.argv[2]; zf = zipfile.ZipFile(dst, 'w', zipfile.ZIP_DEFLATED, compresslevel=1); [zf.write(os.path.join(r, f), os.path.relpath(os.path.join(r, f), src)) for r, _, fs in os.walk(src) for f in fs]; zf.close()" $appImageDir $payloadZip
if ($LASTEXITCODE -ne 0) {
    Write-Error "Payload archive creation failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}
$zipSizeMB = [Math]::Round(((Get-Item $payloadZip).Length / 1MB), 2)
Write-Host "Payload archive created ($zipSizeMB MB)."

Write-Host "`n>>> [5/6] Packaging standalone Python Windows Installer (SalesforceDataQualityManager-Setup.exe)..." -ForegroundColor Cyan
$setupPy = Join-Path $installerDir "setup_app.py"
$finalSetupExe = Join-Path $distInstallerDir "SalesforceDataQualityManager-Setup.exe"

$setupArgs = @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--onefile",
    "--noconsole",
    "--name", "SalesforceDataQualityManager-Setup",
    "--distpath", $distInstallerDir,
    "--workpath", (Join-Path $pyBuildTemp "setup_work"),
    "--specpath", $pyBuildTemp,
    "--add-data", "$payloadZip;."
)
if (Test-Path $appIcon) {
    $setupArgs += @("--icon", $appIcon)
}
$setupArgs += $excludeArgs
$setupArgs += $setupPy

& $pythonExe @setupArgs
if ($LASTEXITCODE -ne 0) {
    Write-Error "Setup PyInstaller packaging failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}

Write-Host "`n>>> [6/6] Cleaning up intermediate build artifacts..." -ForegroundColor Cyan
Remove-Item $payloadZip -Force -ErrorAction SilentlyContinue
Remove-Item $pyBuildTemp -Recurse -Force -ErrorAction SilentlyContinue

$setupSizeMB = [Math]::Round(((Get-Item $finalSetupExe).Length / 1MB), 2)
Write-Host "`n==========================================================================" -ForegroundColor Green
Write-Host "  WINDOWS INSTALLER BUILD SUCCEEDED! (100% Python, Zero .NET / Zero Java)" -ForegroundColor Green
Write-Host "  Installer Path : $finalSetupExe" -ForegroundColor Green
Write-Host "  Installer Size : $setupSizeMB MB" -ForegroundColor Green
Write-Host "==========================================================================" -ForegroundColor Green

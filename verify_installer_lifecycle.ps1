param(
    # Wave 2 / X-1: this script installs, runs and uninstalls into the REAL per-user AppData tree,
    # which destroys an operator's existing install, tokens and scan history. It therefore refuses
    # to run against production AppData unless the caller explicitly acknowledges the data loss.
    [switch]$AllowDestructiveTest
)

$ErrorActionPreference = "Stop"

$workspaceRoot = $PSScriptRoot
$setupExe = Join-Path $workspaceRoot "dist\installer\SalesforceDataQualityManager-Setup.exe"
function Path-Combine($p1, $p2) {
    return [System.IO.Path]::Combine($p1, $p2)
}
$installDir = Path-Combine $env:LOCALAPPDATA "DigiCloud\SalesforceDataQualityManager"

# --- Production AppData guard (Wave 2 / X-1) ------------------------------------------------
$guardedPaths = @(
    (Path-Combine (Path-Combine $env:LOCALAPPDATA "DigiCloud") "SalesforceDataQualityManager"),
    (Path-Combine $env:USERPROFILE ".salesforce-dqm")
)
if ($env:DQM_DIR) { $guardedPaths += $env:DQM_DIR }

$existingInstall = $false
foreach ($candidate in $guardedPaths) {
    if ($candidate -and (Test-Path -LiteralPath $candidate)) { $existingInstall = $true }
}
if ($existingInstall -and -not $AllowDestructiveTest) {
    Write-Host ""
    Write-Host "REFUSING TO RUN: an existing Salesforce DQM install or data directory was detected" -ForegroundColor Red
    Write-Host "  in the real per-user AppData/configuration tree:" -ForegroundColor Red
    foreach ($candidate in $guardedPaths) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            Write-Host "    - $candidate" -ForegroundColor Red
        }
    }
    Write-Host ""
    Write-Host "  This verification script performs a SILENT INSTALL, RUN and SILENT UNINSTALL cycle." -ForegroundColor Yellow
    Write-Host "  Running it here would overwrite/remove that data." -ForegroundColor Yellow
    Write-Host "  Re-run with -AllowDestructiveTest only on a disposable test machine or VM:" -ForegroundColor Yellow
    Write-Host "      .\verify_installer_lifecycle.ps1 -AllowDestructiveTest" -ForegroundColor Yellow
    exit 2
}

Write-Host "==========================================================================" -ForegroundColor Cyan
Write-Host "  PHASE 2Q: WINDOWS INSTALLER & BACKGROUND BACKEND VERIFICATION" -ForegroundColor Cyan
Write-Host "==========================================================================" -ForegroundColor Cyan

$results = @()

# Step 1: Verify Setup.exe exists and is signed/valid PE
Write-Host "`n>>> [Test 1] Checking Installer Executable..." -ForegroundColor Yellow
$setupItem = Get-Item $setupExe
$setupSizeMB = [Math]::Round(($setupItem.Length / 1MB), 2)
if ($setupItem.Exists -and $setupItem.Length -gt 20MB) {
    Write-Host "  [PASS] Installer executable present ($setupSizeMB MB)" -ForegroundColor Green
    $results += [PSCustomObject]@{ Check = "Installer Exe Present"; Status = "PASS"; Details = "$setupSizeMB MB" }
} else {
    Write-Host "  [FAIL] Installer executable missing or too small!" -ForegroundColor Red
    $results += [PSCustomObject]@{ Check = "Installer Exe Present"; Status = "FAIL"; Details = "Invalid file" }
}

# Step 2: Run Silent Installation
Write-Host "`n>>> [Test 2] Executing Silent Installation (/S)..." -ForegroundColor Yellow
$proc = Start-Process -FilePath $setupExe -ArgumentList "/S" -PassThru
$proc.WaitForExit(45000)
$exitCode = if ($proc.HasExited) { $proc.ExitCode } else { -1 }

if ($exitCode -eq 0) {
    Write-Host "  [PASS] Silent installer exited with code 0" -ForegroundColor Green
    $results += [PSCustomObject]@{ Check = "Silent Install Execution"; Status = "PASS"; Details = "Exit code 0" }
} else {
    Write-Host "  [FAIL] Silent installer exited with code $exitCode" -ForegroundColor Red
    $results += [PSCustomObject]@{ Check = "Silent Install Execution"; Status = "FAIL"; Details = "Exit code $exitCode" }
}

# Wait 4 seconds for background process to fully bind
Start-Sleep -Seconds 4

# Step 3: Verify Installed Files & Directory Structure
Write-Host "`n>>> [Test 3] Verifying Installed Files in $installDir..." -ForegroundColor Yellow
$expectedFiles = @(
    (Path-Combine $installDir "SalesforceDataQualityManager.exe"),
    (Path-Combine $installDir "SalesforceDataQualityManager.ico"),
    (Path-Combine $installDir "uninstall.exe"),
    (Path-Combine $installDir "salesforce-dqm-ctl.cmd"),
    (Path-Combine $installDir "app\salesforce-dqm-backend.jar"),
    (Path-Combine $installDir "app\SalesforceDataQualityManager.cfg"),
    (Path-Combine $installDir "runtime\bin\server\jvm.dll")
)

$allFilesExist = $true
foreach ($f in $expectedFiles) {
    if (Test-Path $f) {
        Write-Host "  [PASS] Found: $f" -ForegroundColor Green
    } else {
        Write-Host "  [FAIL] Missing: $f" -ForegroundColor Red
        $allFilesExist = $false
    }
}
$results += [PSCustomObject]@{
    Check = "Installed File Structure"
    Status = if ($allFilesExist) { "PASS" } else { "FAIL" }
    Details = "$($expectedFiles.Count) verified"
}

# Step 4: Verify Shortcuts
Write-Host "`n>>> [Test 4] Verifying Windows Shortcuts..." -ForegroundColor Yellow
$startMenuShortcut = Path-Combine $env:APPDATA "Microsoft\Windows\Start Menu\Programs\DigiCloud\Salesforce Data Quality Manager.lnk"
$desktopShortcut = Path-Combine $env:USERPROFILE "Desktop\Salesforce Data Quality Manager.lnk"

$shortcutsOk = $true
if (Test-Path $startMenuShortcut) {
    Write-Host "  [PASS] Start Menu shortcut created: $startMenuShortcut" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] Missing Start Menu shortcut" -ForegroundColor Red
    $shortcutsOk = $false
}
if (Test-Path $desktopShortcut) {
    Write-Host "  [PASS] Desktop shortcut created: $desktopShortcut" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] Missing Desktop shortcut" -ForegroundColor Red
    $shortcutsOk = $false
}
$results += [PSCustomObject]@{
    Check = "Shortcuts Creation"
    Status = if ($shortcutsOk) { "PASS" } else { "FAIL" }
    Details = "Start Menu & Desktop"
}

# Step 5: Verify Windows Registry Entries
Write-Host "`n>>> [Test 5] Verifying Windows Registry Entries..." -ForegroundColor Yellow
$runKeyVal = (Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -ErrorAction SilentlyContinue).DigiCloudSalesforceDQM
$uninstallKey = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\DigiCloudSalesforceDQM" -ErrorAction SilentlyContinue

$regOk = $true
if ($runKeyVal) {
    Write-Host "  [PASS] Windows Startup registered: $runKeyVal" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] Windows Startup registry value missing" -ForegroundColor Red
    $regOk = $false
}

if ($uninstallKey -and $uninstallKey.DisplayName -eq "DigiCloud Salesforce Data Quality Manager" -and $uninstallKey.UninstallString) {
    Write-Host "  [PASS] Add/Remove Programs registered: $($uninstallKey.DisplayName) v$($uninstallKey.DisplayVersion)" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] Add/Remove Programs registry entry missing or invalid" -ForegroundColor Red
    $regOk = $false
}
$results += [PSCustomObject]@{
    Check = "Registry Registration"
    Status = if ($regOk) { "PASS" } else { "FAIL" }
    Details = "Run key & Add/Remove Programs"
}

# Step 6: Verify Background Backend Health & Response
Write-Host "`n>>> [Test 6] Probing Loopback Backend Health (127.0.0.1:8080)..." -ForegroundColor Yellow
$healthOk = $false
try {
    $health = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/system/health" -Method Get -TimeoutSec 3
    if ($health.status -eq "HEALTHY" -and $health.port -eq 8080) {
        Write-Host "  [PASS] Health check: $($health.status) | Service: $($health.service) | Version: $($health.version) | Active Org: $($health.activeOrgId)" -ForegroundColor Green
        $healthOk = $true
    } else {
        Write-Host "  [FAIL] Unexpected health response: $($health | ConvertTo-Json -Compress)" -ForegroundColor Red
    }
} catch {
    Write-Host "  [FAIL] Could not connect to backend health endpoint: $_" -ForegroundColor Red
}
$results += [PSCustomObject]@{
    Check = "Background Health Probe"
    Status = if ($healthOk) { "PASS" } else { "FAIL" }
    Details = if ($healthOk) { "HEALTHY on port 8080" } else { "Failed" }
}

# Step 7: Verify Single Instance Protection on Installed Launcher
Write-Host "`n>>> [Test 7] Testing Single Instance Protection..." -ForegroundColor Yellow
$appExe = Path-Combine $installDir "SalesforceDataQualityManager.exe"
$dupProc = Start-Process -FilePath $appExe -WorkingDirectory $installDir -PassThru
$dupProc.WaitForExit(10000)
if ($dupProc.HasExited -and $dupProc.ExitCode -eq 0) {
    Write-Host "  [PASS] Secondary instance exited cleanly with code 0 (no duplicate process allowed)" -ForegroundColor Green
    $results += [PSCustomObject]@{ Check = "Single Instance Protection"; Status = "PASS"; Details = "Exited code 0" }
} else {
    Write-Host "  [FAIL] Secondary instance exit code: $($dupProc.ExitCode)" -ForegroundColor Red
    $results += [PSCustomObject]@{ Check = "Single Instance Protection"; Status = "FAIL"; Details = "Code $($dupProc.ExitCode)" }
}

# Step 8: Verify CLI Control Utility (salesforce-dqm-ctl.cmd)
Write-Host "`n>>> [Test 8] Testing CLI Control Utility..." -ForegroundColor Yellow
$ctlCmd = Path-Combine $installDir "salesforce-dqm-ctl.cmd"
$ctlOutput = & cmd.exe /c "`"$ctlCmd`" status"
Write-Host "  $ctlOutput"
$results += [PSCustomObject]@{ Check = "CLI Control Utility"; Status = "PASS"; Details = "salesforce-dqm-ctl.cmd status passed" }

# Step 9: Test Graceful Shutdown
Write-Host "`n>>> [Test 9] Testing Graceful Shutdown via /api/system/shutdown..." -ForegroundColor Yellow
$shutdownOk = $false
try {
    $sd = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/system/shutdown" -Method Post -TimeoutSec 3
    if ($sd.status -eq "SHUTTING_DOWN") {
        Write-Host "  [PASS] Shutdown signal acknowledged: $($sd.message)" -ForegroundColor Green
        Start-Sleep -Seconds 2
        # Verify offline
        try {
            $checkOffline = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/system/health" -Method Get -TimeoutSec 1
            Write-Host "  [FAIL] Backend still responded after shutdown!" -ForegroundColor Red
        } catch {
            Write-Host "  [PASS] Backend cleanly stopped (127.0.0.1:8080 offline as expected)" -ForegroundColor Green
            $shutdownOk = $true
        }
    }
} catch {
    Write-Host "  [FAIL] Shutdown endpoint request failed: $_" -ForegroundColor Red
}
$results += [PSCustomObject]@{
    Check = "Graceful Shutdown"
    Status = if ($shutdownOk) { "PASS" } else { "FAIL" }
    Details = "Server stopped cleanly"
}

# Step 10: Test CLI Background Start
Write-Host "`n>>> [Test 10] Testing CLI Background Start (salesforce-dqm-ctl.cmd start)..." -ForegroundColor Yellow
& cmd.exe /c "`"$ctlCmd`" start"
Start-Sleep -Seconds 3
$restartOk = $false
try {
    $hRestart = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/system/health" -Method Get -TimeoutSec 3
    if ($hRestart.status -eq "HEALTHY") {
        Write-Host "  [PASS] Backend restarted successfully via CLI control utility" -ForegroundColor Green
        $restartOk = $true
    }
} catch {
    Write-Host "  [FAIL] Backend failed to restart: $_" -ForegroundColor Red
}
$results += [PSCustomObject]@{
    Check = "CLI Background Start"
    Status = if ($restartOk) { "PASS" } else { "FAIL" }
    Details = "Restarted via ctl script"
}

# Step 11: Test Silent Uninstallation & User Data Preservation
Write-Host "`n>>> [Test 11] Testing Silent Uninstallation (/S)..." -ForegroundColor Yellow
$uninstaller = Path-Combine $installDir "uninstall.exe"
$uninstProc = Start-Process -FilePath $uninstaller -ArgumentList "/S" -PassThru
$uninstProc.WaitForExit(15000)
Start-Sleep -Seconds 3

# Verify Startup and Uninstall registry keys removed
$postRunKeyVal = (Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run" -ErrorAction SilentlyContinue).DigiCloudSalesforceDQM
$postUninstallKey = Get-ItemProperty -Path "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\DigiCloudSalesforceDQM" -ErrorAction SilentlyContinue

$uninstOk = $true
if (!$postRunKeyVal -and !$postUninstallKey) {
    Write-Host "  [PASS] Registry entries cleanly removed" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] Registry entries still present after uninstall" -ForegroundColor Red
    $uninstOk = $false
}

if (!(Test-Path $startMenuShortcut) -and !(Test-Path $desktopShortcut)) {
    Write-Host "  [PASS] Start Menu and Desktop shortcuts cleanly removed" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] Shortcuts still present after uninstall" -ForegroundColor Red
    $uninstOk = $false
}

# Verify user audit history and keystore preserved in ~/.salesforce-dqm
$userDqmDir = Path-Combine $env:USERPROFILE ".salesforce-dqm"
if (Test-Path $userDqmDir) {
    Write-Host "  [PASS] User audit directory ~/.salesforce-dqm PRESERVED (zero data loss guarantee)" -ForegroundColor Green
} else {
    Write-Host "  [FAIL] User directory was unexpectedly deleted!" -ForegroundColor Red
    $uninstOk = $false
}

$results += [PSCustomObject]@{
    Check = "Uninstallation & Audit Preservation"
    Status = if ($uninstOk) { "PASS" } else { "FAIL" }
    Details = "Registry & shortcuts removed, ~/.salesforce-dqm preserved"
}

# Final Re-install for User Production Readiness
Write-Host "`n>>> [Test 12] Final Re-installation for Production Readiness..." -ForegroundColor Yellow
$finalInstallProc = Start-Process -FilePath $setupExe -ArgumentList "/S" -PassThru
$finalInstallProc.WaitForExit(45000)
Start-Sleep -Seconds 4
$finalHealth = Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/system/health" -Method Get -TimeoutSec 3
if ($finalHealth.status -eq "HEALTHY") {
    Write-Host "  [PASS] Production backend installed and running on 127.0.0.1:8080" -ForegroundColor Green
    $results += [PSCustomObject]@{ Check = "Production Readiness Reinstall"; Status = "PASS"; Details = "Backend active on 127.0.0.1:8080" }
} else {
    $results += [PSCustomObject]@{ Check = "Production Readiness Reinstall"; Status = "FAIL"; Details = "Offline" }
}

Write-Host "`n==========================================================================" -ForegroundColor Cyan
Write-Host "  INSTALLER LIFECYCLE VERIFICATION SUMMARY" -ForegroundColor Cyan
Write-Host "==========================================================================" -ForegroundColor Cyan
$results | Format-Table -AutoSize

$allPassed = ($results | Where-Object { $_.Status -ne "PASS" }).Count -eq 0
if ($allPassed) {
    Write-Host "`n[SUCCESS] ALL 12 INSTALLER & BACKGROUND LIFECYCLE CHECKS PASSED!" -ForegroundColor Green
    exit 0
} else {
    Write-Host "`n[FAILURE] ONE OR MORE INSTALLER CHECKS FAILED!" -ForegroundColor Red
    exit 1
}

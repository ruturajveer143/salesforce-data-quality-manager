$ErrorActionPreference = "Stop"

$workspaceRoot = Split-Path -Parent $PSScriptRoot
$pythonDistDir = Join-Path $workspaceRoot "dist\SalesforceDataQualityManager"
$targetDir = Join-Path $env:LOCALAPPDATA "DigiCloud\SalesforceDataQualityManager"
$rollbackDir = Join-Path $targetDir "_java_rollback"

Write-Host ">>> [1/5] Stopping any running backend daemon on 127.0.0.1:8080..." -ForegroundColor Cyan
try {
    $hdrs = @{}
    $ksDir = if ($env:DQM_DIR) { $env:DQM_DIR } else { Join-Path $env:USERPROFILE ".salesforce-dqm" }
    $ksFile = Join-Path $ksDir "pairing-keystore.properties"
    if (Test-Path -LiteralPath $ksFile) {
        $match = Select-String -LiteralPath $ksFile -Pattern '^pairedClientSecret=(.+)$' | Select-Object -First 1
        if ($match) { $hdrs['X-Local-Pairing-Key'] = $match.Matches[0].Groups[1].Value.Trim() }
    }
    Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/system/shutdown" -Method Post -Headers $hdrs -TimeoutSec 3 | Out-Null
    Start-Sleep -Seconds 2
} catch {
    $code = 0
    try { if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode } } catch {}
    if ($code -eq 401 -or $code -eq 403) {
        Write-Warning "Graceful shutdown rejected (HTTP $code): missing or mismatched local pairing key at '$ksFile'. Falling back to process termination (legacy JSON snapshot flush skipped)."
    }
}
Get-Process -Name "SalesforceDataQualityManager" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 500

if (!(Test-Path $targetDir)) {
    New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
}

Write-Host ">>> [2/5] Preserving existing Java installation in $rollbackDir..." -ForegroundColor Cyan
$hasJavaRuntime = Test-Path (Join-Path $targetDir "runtime")
$hasJavaApp = Test-Path (Join-Path $targetDir "app")
$existingExe = Join-Path $targetDir "SalesforceDataQualityManager.exe"

if ($hasJavaRuntime -or $hasJavaApp) {
    if (!(Test-Path $rollbackDir)) {
        New-Item -ItemType Directory -Force -Path $rollbackDir | Out-Null
    }
    if ($hasJavaApp -and !(Test-Path (Join-Path $rollbackDir "app"))) {
        Move-Item -Path (Join-Path $targetDir "app") -Destination (Join-Path $rollbackDir "app")
    } elseif ($hasJavaApp) {
        Remove-Item -Recurse -Force (Join-Path $targetDir "app")
    }
    if ($hasJavaRuntime -and !(Test-Path (Join-Path $rollbackDir "runtime"))) {
        Move-Item -Path (Join-Path $targetDir "runtime") -Destination (Join-Path $rollbackDir "runtime")
    } elseif ($hasJavaRuntime) {
        Remove-Item -Recurse -Force (Join-Path $targetDir "runtime")
    }
    if ((Test-Path $existingExe) -and !(Test-Path (Join-Path $rollbackDir "SalesforceDataQualityManager.exe"))) {
        Copy-Item -Path $existingExe -Destination (Join-Path $rollbackDir "SalesforceDataQualityManager.exe") -Force
    }
    $existingCtl = Join-Path $targetDir "salesforce-dqm-ctl.cmd"
    if ((Test-Path $existingCtl) -and !(Test-Path (Join-Path $rollbackDir "salesforce-dqm-ctl.cmd"))) {
        Copy-Item -Path $existingCtl -Destination (Join-Path $rollbackDir "salesforce-dqm-ctl.cmd") -Force
    }
}

Write-Host ">>> [3/5] Deploying standalone Python executable and controller..." -ForegroundColor Cyan
Copy-Item -Path (Join-Path $pythonDistDir "SalesforceDataQualityManager.exe") -Destination (Join-Path $targetDir "SalesforceDataQualityManager.exe") -Force
Copy-Item -Path (Join-Path $pythonDistDir "salesforce-dqm-ctl.cmd") -Destination (Join-Path $targetDir "salesforce-dqm-ctl.cmd") -Force
if (Test-Path (Join-Path $pythonDistDir "SalesforceDataQualityManager.ico")) {
    Copy-Item -Path (Join-Path $pythonDistDir "SalesforceDataQualityManager.ico") -Destination (Join-Path $targetDir "SalesforceDataQualityManager.ico") -Force
}

Write-Host ">>> [4/5] Verifying Windows Startup Registry points to cutover target..." -ForegroundColor Cyan
$runKeyPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
if (Test-Path $runKeyPath) {
    Set-ItemProperty -Path $runKeyPath -Name "DigiCloudSalesforceDQM" -Value ('"' + (Join-Path $targetDir "SalesforceDataQualityManager.exe") + '"')
}

Write-Host ">>> [5/5] AppData cutover complete. Java rollback preserved at $rollbackDir." -ForegroundColor Green

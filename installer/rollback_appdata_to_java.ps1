$ErrorActionPreference = "Stop"

$targetDir = Join-Path $env:LOCALAPPDATA "DigiCloud\SalesforceDataQualityManager"
$rollbackDir = Join-Path $targetDir "_java_rollback"

if (!(Test-Path $rollbackDir) -or !(Test-Path (Join-Path $rollbackDir "app"))) {
    Write-Error "Java rollback backup not found at $rollbackDir"
    exit 1
}

Write-Host ">>> Stopping running Python backend..." -ForegroundColor Cyan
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

Write-Host ">>> Restoring legacy Java backend from $rollbackDir..." -ForegroundColor Cyan
if (Test-Path (Join-Path $rollbackDir "app")) {
    Move-Item -Path (Join-Path $rollbackDir "app") -Destination (Join-Path $targetDir "app") -Force
}
if (Test-Path (Join-Path $rollbackDir "runtime")) {
    Move-Item -Path (Join-Path $rollbackDir "runtime") -Destination (Join-Path $targetDir "runtime") -Force
}
if (Test-Path (Join-Path $rollbackDir "SalesforceDataQualityManager.exe")) {
    Copy-Item -Path (Join-Path $rollbackDir "SalesforceDataQualityManager.exe") -Destination (Join-Path $targetDir "SalesforceDataQualityManager.exe") -Force
}
if (Test-Path (Join-Path $rollbackDir "salesforce-dqm-ctl.cmd")) {
    Copy-Item -Path (Join-Path $rollbackDir "salesforce-dqm-ctl.cmd") -Destination (Join-Path $targetDir "salesforce-dqm-ctl.cmd") -Force
}

Write-Host ">>> Rollback to legacy Java installation completed." -ForegroundColor Green

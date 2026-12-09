@echo off
setlocal enabledelayedexpansion

set "INSTALL_DIR=%~dp0"
set "APP_EXE=%INSTALL_DIR%SalesforceDataQualityManager.exe"
set "HEALTH_URL=http://127.0.0.1:8080/api/system/health"
set "SHUTDOWN_URL=http://127.0.0.1:8080/api/system/shutdown"
set "OTP_FILE=%USERPROFILE%\.salesforce-dqm\current-pairing-otp.txt"
set "KEYSTORE_FILE=%USERPROFILE%\.salesforce-dqm\pairing-keystore.properties"

set "CTL_RC=0"
if "%~1"=="" goto usage
if /i "%~1"=="status" (call :status & set "CTL_RC=!ERRORLEVEL!" & goto end)
if /i "%~1"=="start" (call :start & set "CTL_RC=!ERRORLEVEL!" & goto end)
if /i "%~1"=="tray" (call :tray & set "CTL_RC=!ERRORLEVEL!" & goto end)
if /i "%~1"=="stop" (call :stop & set "CTL_RC=!ERRORLEVEL!" & goto end)
if /i "%~1"=="restart" (call :restart & set "CTL_RC=!ERRORLEVEL!" & goto end)
if /i "%~1"=="auth" (call :auth & set "CTL_RC=!ERRORLEVEL!" & goto end)
if /i "%~1"=="otp" (call :auth & set "CTL_RC=!ERRORLEVEL!" & goto end)
if /i "%~1"=="help" goto usage
goto usage

:usage
echo ==========================================================================
echo   DigiCloud Salesforce Data Quality Manager - Control Utility
echo ==========================================================================
echo   Usage: salesforce-dqm-ctl.cmd [command]
echo.
echo   Commands:
echo     status   - Check if backend is running, uptime, and connected org
echo     start    - Launch backend in the background (no console window)
echo     tray     - Launch Windows System Tray manager (starts backend if stopped)
echo     stop     - Gracefully shut down the backend service
echo     restart  - Stop and restart the backend
echo     auth     - Show automatic Chrome Native Messaging bootstrap status
echo     help     - Display this help message
echo ==========================================================================
goto end

:status
echo Checking Salesforce Data Quality Manager status on 127.0.0.1:8080...
powershell -NoProfile -Command ^
  "try { $h = Invoke-RestMethod -Uri '%HEALTH_URL%' -TimeoutSec 2; Write-Host 'Status:        ' $h.status -ForegroundColor Green; Write-Host 'Service:       ' $h.service; Write-Host 'Version:       ' $h.version; Write-Host 'Port:          ' $h.port; Write-Host 'Uptime:        ' $h.uptimeSeconds 'seconds'; Write-Host 'Paired:        ' $h.paired; Write-Host 'Active Org:    ' $h.activeOrgId; Write-Host 'Environment:   ' $h.environment; exit 0; } catch { Write-Host 'Status:         OFFLINE (Backend is not running)' -ForegroundColor Yellow; exit 1; }"
exit /b %ERRORLEVEL%

:start
echo Checking if backend is already running...
powershell -NoProfile -Command ^
  "try { $h = Invoke-RestMethod -Uri '%HEALTH_URL%' -TimeoutSec 1; if ($h.status -eq 'HEALTHY') { if ($h.service -ne 'salesforce-data-quality-manager') { Write-Host ('WARNING: Port 8080 is occupied by legacy service: ' + $h.service) -ForegroundColor Red; exit 2 }; Write-Host 'Backend is already running on port 8080.' -ForegroundColor Green; exit 0; } exit 1; } catch { exit 1; }"
if %ERRORLEVEL% EQU 0 exit /b 0
if %ERRORLEVEL% EQU 2 exit /b 2

echo Starting Salesforce Data Quality Manager in background...
powershell -NoProfile -Command "Start-Process -FilePath $env:APP_EXE -ArgumentList '--server-only' -WorkingDirectory $env:INSTALL_DIR -WindowStyle Hidden"
powershell -NoProfile -Command ^
  "for ($i=0; $i -lt 40; $i++) { try { $h = Invoke-RestMethod -Uri '%HEALTH_URL%' -TimeoutSec 1; if ($h.status -eq 'HEALTHY') { exit 0 } } catch {}; Start-Sleep -Milliseconds 750 }; exit 1"
call :status
exit /b %ERRORLEVEL%

:stop
echo Sending graceful shutdown signal to backend...
powershell -NoProfile -Command ^
  "$ks = if ($env:DQM_DIR) { Join-Path $env:DQM_DIR 'pairing-keystore.properties' } else { $env:KEYSTORE_FILE }; try { $hdrs = @{}; if ($ks -and (Test-Path -LiteralPath $ks)) { $m = Select-String -LiteralPath $ks -Pattern '^pairedClientSecret=(.+)$' | Select-Object -First 1; if ($m) { $hdrs['X-Local-Pairing-Key'] = $m.Matches[0].Groups[1].Value.Trim() } }; $s = Invoke-RestMethod -Uri $env:SHUTDOWN_URL -Method Post -Headers $hdrs -TimeoutSec 3; Write-Host 'Shutdown signal received: ' $s.message -ForegroundColor Green; for ($i=0; $i -lt 20; $i++) { try { Invoke-RestMethod -Uri $env:HEALTH_URL -TimeoutSec 1 | Out-Null; Start-Sleep -Milliseconds 250 } catch { break } }; exit 0 } catch { $code = 0; try { if ($_.Exception.Response) { $code = [int]$_.Exception.Response.StatusCode } } catch {}; if ($code -eq 401 -or $code -eq 403) { Write-Host ('ERROR: Shutdown rejected (HTTP ' + $code + ') - missing or mismatched local pairing key in ' + $ks) -ForegroundColor Red; exit 1 }; Write-Host 'Backend is not running or already stopped.' -ForegroundColor Yellow; exit 0 }"
exit /b %ERRORLEVEL%

:restart
call :stop
if errorlevel 1 (
  echo Aborting restart because graceful shutdown failed authentication.
  exit /b %ERRORLEVEL%
)
ping 127.0.0.1 -n 2 >nul
call :start
exit /b %ERRORLEVEL%

:tray
echo Launching Windows System Tray manager...
powershell -NoProfile -Command "Start-Process -FilePath $env:APP_EXE -ArgumentList '--tray' -WorkingDirectory $env:INSTALL_DIR -WindowStyle Hidden"
exit /b %ERRORLEVEL%

:auth
echo Zero-Manual-Pairing Authentication Mode: ACTIVE (Chrome Native Messaging Auto-Bootstrap)
if exist "%USERPROFILE%\.salesforce-dqm\bootstrap-keystore.properties" (
  echo Local bootstrap keystore is provisioned. The Chrome Extension connects automatically.
  exit /b 0
)
echo Local bootstrap keystore not yet initialized. Start the backend with 'salesforce-dqm-ctl.cmd start'.
exit /b 1

:end
endlocal & exit /b %CTL_RC%

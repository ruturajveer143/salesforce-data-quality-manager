$ErrorActionPreference = "Stop"

$jdk = "C:\Program Files\Java\jdk-17\bin\java.exe"
$cp = "salesforce-data-quality-manager\backend\target\standalone-classes;salesforce-data-quality-manager\backend\target\test-classes;C:\Users\vrutu\.m2\repository\junit\junit\4.13.2\junit-4.13.2.jar;C:\Users\vrutu\.m2\repository\org\hamcrest\hamcrest\3.0\hamcrest-3.0.jar"

$suites = @(
    @{ Name = "Phase2OLiveExecutionTest"; Class = "com.salesforce.dataquality.Phase2OLiveExecutionTest" },
    @{ Name = "Phase2NMultiOrgTest"; Class = "com.salesforce.dataquality.Phase2NMultiOrgTest" },
    @{ Name = "Phase2MOrgDetectionTest"; Class = "com.salesforce.dataquality.Phase2MOrgDetectionTest" },
    @{ Name = "ServiceUnitTestSuite"; Class = "com.salesforce.dataquality.service.ServiceUnitTestSuite" },
    @{ Name = "Phase2KApprovalEngineTest"; Class = "com.salesforce.dataquality.Phase2KApprovalEngineTest" },
    @{ Name = "Phase2CSafeMergeTest"; Class = "com.salesforce.dataquality.Phase2CSafeMergeTest" },
    @{ Name = "Phase2EMergeDashboardTest"; Class = "com.salesforce.dataquality.Phase2EMergeDashboardTest" },
    @{ Name = "ComprehensiveVerificationSuite"; Class = "com.salesforce.dataquality.ComprehensiveVerificationSuite" },
    @{ Name = "DuplicateAccuracyBenchmark"; Class = "com.salesforce.dataquality.DuplicateAccuracyBenchmark" },
    @{ Name = "PerformanceScalingBenchmark"; Class = "com.salesforce.dataquality.PerformanceScalingBenchmark" }
)

$allPassed = $true
$summary = @()

foreach ($s in $suites) {
    Write-Host "`n>>> [RUNNING] $($s.Name)..." -ForegroundColor Cyan
    $sw = [System.Diagnostics.Stopwatch]::StartNew()
    & $jdk -cp $cp $s.Class
    $exitCode = $LASTEXITCODE
    $sw.Stop()

    $status = if ($exitCode -eq 0) { "PASSED" } else { "FAILED" }
    if ($exitCode -ne 0) { $allPassed = $false }

    $summary += [PSCustomObject]@{
        Suite = $s.Name
        Status = $status
        ExitCode = $exitCode
        DurationMs = $sw.ElapsedMilliseconds
    }
}

Write-Host "`n==========================================================================" -ForegroundColor Yellow
Write-Host "  FULL REGRESSION SUITE EXECUTION SUMMARY" -ForegroundColor Yellow
Write-Host "==========================================================================" -ForegroundColor Yellow
$summary | Format-Table -AutoSize

if ($allPassed) {
    Write-Host "`n[SUCCESS] ALL 10 TEST SUITES PASSED CLEANLY WITH ZERO DEFECTS (EXIT CODE 0)!" -ForegroundColor Green
    exit 0
} else {
    Write-Host "`n[FAILURE] ONE OR MORE REGRESSION SUITES FAILED!" -ForegroundColor Red
    exit 1
}

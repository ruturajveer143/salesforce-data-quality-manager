$ErrorActionPreference = "Stop"

$workspaceRoot = $PSScriptRoot
$backendDir = Join-Path $workspaceRoot "backend"
$mainSrcDir = Join-Path $backendDir "src\main\java"
$targetClasses = Join-Path $backendDir "target\standalone-classes"
$targetJar = Join-Path $backendDir "target\salesforce-dqm-backend.jar"
$javac = "C:\Program Files\Java\jdk-17\bin\javac.exe"
$jar = "C:\Program Files\Java\jdk-17\bin\jar.exe"

if (!(Test-Path $targetClasses)) {
    New-Item -ItemType Directory -Force -Path $targetClasses | Out-Null
}

$modelSources = Get-ChildItem -Path (Join-Path $mainSrcDir "com\salesforce\dataquality\model") -Recurse -Filter *.java | 
    Where-Object { $_.FullName -notmatch '\\entity\\' } | 
    ForEach-Object { $_.FullName }

$standaloneSources = @(
    (Get-ChildItem -Path (Join-Path $mainSrcDir "com\salesforce\dataquality\algorithm") -Filter *.java | ForEach-Object { $_.FullName }),
    $modelSources,
    (Join-Path $mainSrcDir "com\salesforce\dataquality\config\OAuthConfig.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\AuditSecretManager.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\LocalPairingSecretManager.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\OAuthTokenStorage.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\SalesforceOAuthService.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\SalesforceLiveRecordService.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\FieldSurvivorshipEngine.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\RelatedRecordImpactService.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\PersistentAuditStore.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\SalesforceAuditSyncService.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\ApprovalGatedExecutionEngine.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\DataRecoveryService.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\DataQualityIntelligenceService.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\SalesforceClientService.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\MockHttpExchange.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\service\MockHttpResponse.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\fixtures\MockOrgFixtures.java"),
    (Join-Path $mainSrcDir "com\salesforce\dataquality\standalone\StandaloneLocalServer.java")
)

Write-Host "Compiling $($standaloneSources.Count) standalone Java source files..."
$sourcesFile = Join-Path $backendDir "target\sources_standalone.txt"
[System.IO.File]::WriteAllLines($sourcesFile, $standaloneSources)

& $javac -d $targetClasses "@$sourcesFile"
if ($LASTEXITCODE -ne 0) {
    Write-Error "javac compilation failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}
Remove-Item $sourcesFile -Force -ErrorAction SilentlyContinue
Write-Host "Java compilation completed successfully."

Write-Host "Creating executable backend JAR ($targetJar)..."
$manifestFile = Join-Path $backendDir "target\MANIFEST.MF"
$manifestContent = "Manifest-Version: 1.0`r`nMain-Class: com.salesforce.dataquality.standalone.StandaloneLocalServer`r`n"
[System.IO.File]::WriteAllText($manifestFile, $manifestContent)

& $jar --create --file $targetJar --manifest $manifestFile -C $targetClasses .
if ($LASTEXITCODE -ne 0) {
    Write-Error "jar packaging failed with exit code $LASTEXITCODE"
    exit $LASTEXITCODE
}
Remove-Item $manifestFile -Force -ErrorAction SilentlyContinue

$jarSize = (Get-Item $targetJar).Length
Write-Host "Successfully built salesforce-dqm-backend.jar ($jarSize bytes)."

$distAppJar = Join-Path $workspaceRoot "dist\SalesforceDataQualityManager\app\salesforce-dqm-backend.jar"
if (Test-Path (Split-Path $distAppJar)) {
    Copy-Item $targetJar $distAppJar -Force
    Write-Host "Updated $distAppJar"
}

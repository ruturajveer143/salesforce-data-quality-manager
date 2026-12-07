$ErrorActionPreference = "Stop"

$jdkBin = "C:\Program Files\Java\jdk-17\bin"
$javac = "$jdkBin\javac.exe"

$baseDir = "c:\Users\vrutu\Downloads\Workspace\salesforce-data-quality-manager"
$mainDir = "$baseDir\backend\src\main\java"
$targetDir = "$baseDir\backend\target\standalone-classes"
$testClassesDir = "$baseDir\backend\target\test-classes"
$junitJar = "C:\Users\vrutu\.m2\repository\junit\junit\4.13.2\junit-4.13.2.jar"
$hamcrestJar = "C:\Users\vrutu\.m2\repository\org\hamcrest\hamcrest\3.0\hamcrest-3.0.jar"

if (!(Test-Path $targetDir)) {
    New-Item -ItemType Directory -Force -Path $targetDir | Out-Null
}
if (!(Test-Path $testClassesDir)) {
    New-Item -ItemType Directory -Force -Path $testClassesDir | Out-Null
}

$mainFiles = Get-ChildItem -Recurse -Filter "*.java" $mainDir | Where-Object {
    $c = Get-Content $_.FullName -Raw
    ($c -notmatch "org\.springframework|jakarta\.") -and ($_.FullName -notmatch "LocalServerRunner|controller")
} | Select-Object -ExpandProperty FullName

Write-Host "Compiling $($mainFiles.Count) main standalone classes..."
& $javac -d $targetDir -cp "$targetDir;$junitJar" $mainFiles

Write-Host "Compiling Phase2OLiveExecutionTest.java..."
$testFile = "$baseDir\backend\src\test\java\com\salesforce\dataquality\Phase2OLiveExecutionTest.java"
& $javac -d $testClassesDir -cp "$targetDir;$testClassesDir;$junitJar;$hamcrestJar" $testFile

Write-Host "Compilation successful!"

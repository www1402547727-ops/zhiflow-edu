param(
    [int]$Port = 8787,
    [string]$PythonExe = "python"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

$repoRoot = Split-Path -Parent $PSScriptRoot
$cacheRoot = Join-Path ([IO.Path]::GetTempPath()) "zhiflow-local-cache"
$runRoot = Join-Path $cacheRoot "miniapp_local"
$serverPath = Join-Path $PSScriptRoot "server.py"
$lanIp = (
    [System.Net.Dns]::GetHostAddresses([System.Net.Dns]::GetHostName()) |
        Where-Object {
            $_.AddressFamily -eq [System.Net.Sockets.AddressFamily]::InterNetwork -and
            -not [System.Net.IPAddress]::IsLoopback($_)
        } |
        Select-Object -First 1
).IPAddressToString
if (-not $lanIp) {
    $lanIp = "127.0.0.1"
}
$localApi = "http://127.0.0.1:$Port"
$lanApi = "http://${lanIp}:$Port"

if (-not (Test-Path -LiteralPath $PythonExe)) {
    throw "Python executable not found: $PythonExe"
}

$fullCache = [IO.Path]::GetFullPath($cacheRoot)
$fullRunRoot = [IO.Path]::GetFullPath($runRoot)
if (-not $fullRunRoot.StartsWith(
    $fullCache + [IO.Path]::DirectorySeparatorChar,
    [StringComparison]::OrdinalIgnoreCase
)) {
    throw "Refusing to reset a test directory outside the cache root: $fullRunRoot"
}

if (Test-Path -LiteralPath $runRoot) {
    Remove-Item -LiteralPath $runRoot -Recurse -Force
}
New-Item -ItemType Directory -Path $runRoot -Force | Out-Null

$teacherPassword = ([guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")).Substring(0, 18)
$studentPassword = ([guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")).Substring(0, 18)
$env:PYTHONPATH = $repoRoot
Push-Location $repoRoot
try {
    & $PythonExe -m miniapp_api.demo_seed `
        --root $runRoot `
        --teacher-password $teacherPassword `
        --student-password $studentPassword
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to generate the temporary demo data"
    }
}
finally {
    Pop-Location
}

$credentialsPath = Join-Path $runRoot "test-account.txt"
@(
    "Local temporary test account"
    "Teacher username: demo_teacher"
    "Teacher password: $teacherPassword"
    "Student username: demo_student"
    "Student password: $studentPassword"
    "Computer API: $localApi"
    "Phone API: $lanApi"
    "This uses generated demo data only; it does not read or change the production database."
) | Set-Content -LiteralPath $credentialsPath -Encoding utf8

$env:MINIAPP_TOKEN_SECRET = (
    [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")
)

Write-Host "Temporary account file: $credentialsPath"
Write-Host "Computer API address: $localApi"
Write-Host "Phone API address: $lanApi"
Write-Host "Phone and computer must be on the same Wi-Fi."
Write-Host "Press Ctrl+C to stop the API."

& $PythonExe $serverPath `
    --db (Join-Path $runRoot "scores.db") `
    --data-root $runRoot `
    --platform-db (Join-Path $runRoot "platform.db") `
    --roster (Join-Path $runRoot "teachers.json") `
    --host 0.0.0.0 `
    --port $Port

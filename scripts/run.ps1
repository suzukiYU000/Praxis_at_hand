$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$PraxisCommand = Join-Path $ProjectRoot ".venv\Scripts\praxis.exe"
$SyncStamp = Join-Path $ProjectRoot ".venv\.praxis-sync-stamp"
$ProjectFile = Join-Path $ProjectRoot "pyproject.toml"
$LockFile = Join-Path $ProjectRoot "uv.lock"

$NeedsSetup = -not (Test-Path $PraxisCommand) -or -not (Test-Path $SyncStamp)
if (-not $NeedsSetup) {
    $StampTime = (Get-Item $SyncStamp).LastWriteTimeUtc
    $NeedsSetup = (Get-Item $ProjectFile).LastWriteTimeUtc -gt $StampTime `
        -or (Get-Item $LockFile).LastWriteTimeUtc -gt $StampTime
}

if ($NeedsSetup) {
    $PythonLauncher = Get-Command py -ErrorAction SilentlyContinue
    if ($PythonLauncher) {
        $PythonExecutable = $PythonLauncher.Source
        & $PythonExecutable -3 (Join-Path $ProjectRoot "setup.py")
    } else {
        & python (Join-Path $ProjectRoot "setup.py")
    }
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
}

if (-not (Test-Path $PraxisCommand)) {
    Write-Error "Praxisの実行環境を準備できませんでした: $PraxisCommand"
    exit 1
}

& $PraxisCommand @args
exit $LASTEXITCODE

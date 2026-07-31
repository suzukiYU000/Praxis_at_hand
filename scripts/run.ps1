$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $ProjectRoot
$UvCommand = Get-Command uv -ErrorAction SilentlyContinue
$BootstrapUv = Join-Path $ProjectRoot ".praxis-bootstrap\Scripts\uv.exe"

if ($UvCommand) {
    $Uv = $UvCommand.Source
} elseif (Test-Path $BootstrapUv) {
    $Uv = $BootstrapUv
} else {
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
    $Uv = $BootstrapUv
}

& $Uv run --no-dev praxis @args
exit $LASTEXITCODE

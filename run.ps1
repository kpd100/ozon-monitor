param(
    [Parameter(ValueFromRemainingArguments=$true)]
    [string[]]$MonitorArgs
)
$ErrorActionPreference = 'Stop'
$ozonPython = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $ozonPython)) {
    throw 'Сначала выполните: python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt'
}
if (-not $MonitorArgs) { $MonitorArgs = @('top') }
& $ozonPython (Join-Path $PSScriptRoot 'monitor.py') @MonitorArgs
exit $LASTEXITCODE

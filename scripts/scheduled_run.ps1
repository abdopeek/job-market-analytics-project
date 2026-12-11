# Run from anywhere: moves to the repo root, then runs the scheduled run with the project venv.
Set-Location (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path .\.venv\Scripts\python.exe)) {
    Write-Error "missing .venv\Scripts\python.exe in $(Get-Location); create the venv first"
    exit 1
}
& .\.venv\Scripts\python.exe -m scheduled_run @args
exit $LASTEXITCODE

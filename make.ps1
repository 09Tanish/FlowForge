# Local checks on Windows: .\make.ps1 ci-local
# Same steps as "make ci-local" elsewhere. Needs Python 3.11 or newer; databases need Docker Desktop.
param([Parameter(Mandatory = $true, ValueFromRemainingArguments = $true)][string[]]$Targets)
$ErrorActionPreference = 'Stop' # without Python this must not end as a success
$python = if (Get-Command py -ErrorAction SilentlyContinue) { 'py' } elseif (Get-Command python3 -ErrorAction SilentlyContinue) { 'python3' } else { 'python' }
& $python (Join-Path $PSScriptRoot 'ci/local.py') @Targets
exit $LASTEXITCODE

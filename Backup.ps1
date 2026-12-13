param([Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
& .\.venv\Scripts\python.exe -m studio backup $Destination
exit $LASTEXITCODE

$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
& .\.venv\Scripts\python.exe -m studio doctor
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion | Format-Table
Write-Host 'Match the GPU number from vulkaninfo --summary to config.json gpu. WMI display order can differ.'

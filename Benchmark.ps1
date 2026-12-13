[CmdletBinding()]
param([string]$File,[ValidateSet('auto','ru','en')][string]$Language='auto',[switch]$Counters)
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
if (-not $File) { $File='tools/whisper.cpp/samples/jfk.wav' }
$full=(Resolve-Path -LiteralPath $File).Path
$python=(Resolve-Path '.venv/Scripts/python.exe').Path
if (-not $Counters) {
    & $python -m studio.benchmark $full --lang $Language
    exit $LASTEXITCODE
}
# Windows file names cannot contain a quote. Start-Process opens python directly.
$argsLine='-m studio.benchmark "'+$full+'" --lang '+$Language
$bench=Start-Process -FilePath $python -ArgumentList $argsLine -NoNewWindow -PassThru
$peakMemory=$null
$peakEngine=$null
$memorySamples=0
$engineSamples=0
while (-not $bench.HasExited) {
    try {
        $processes=@(Get-CimInstance Win32_Process -Property ParentProcessId,ProcessId,Name -ErrorAction Stop)
        $descendants=@{}
        $descendants[[int]$bench.Id]=$true
        # Only measure whisper-cli descendants of this benchmark.
        for ($depth=0;$depth -lt 8;$depth++) {
            foreach ($proc in $processes) {
                if ($descendants.ContainsKey([int]$proc.ParentProcessId)) { $descendants[[int]$proc.ProcessId]=$true }
            }
        }
        foreach ($proc in $processes) {
            if ($proc.Name -ne 'whisper-cli.exe' -or -not $descendants.ContainsKey([int]$proc.ProcessId)) { continue }
            $filter="Name LIKE 'pid_$($proc.ProcessId)_%'"
            $mem=@(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory -Filter $filter -ErrorAction SilentlyContinue)
            foreach ($sample in $mem) {
                if (-not $sample.Name.StartsWith("pid_$($proc.ProcessId)_",[StringComparison]::OrdinalIgnoreCase)) { continue }
                if ($null -ne $sample.DedicatedUsage) {
                    $peakMemory=[math]::Max([double]$peakMemory,[double]$sample.DedicatedUsage)
                    $memorySamples++
                }
            }
            $eng=@(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine -Filter $filter -ErrorAction SilentlyContinue)
            foreach ($sample in $eng) {
                if (-not $sample.Name.StartsWith("pid_$($proc.ProcessId)_",[StringComparison]::OrdinalIgnoreCase)) { continue }
                if ($null -ne $sample.UtilizationPercentage) {
                    $peakEngine=[math]::Max([double]$peakEngine,[double]$sample.UtilizationPercentage)
                    $engineSamples++
                }
            }
        }
    } catch { Write-Verbose $_.Exception.Message }
    Start-Sleep -Milliseconds 700
    $bench.Refresh()
}
$bench.WaitForExit()
[pscustomobject]@{
    DedicatedMiBMaxPerAdapter=if($memorySamples){[math]::Round($peakMemory/1MB,1)}else{$null}
    BusiestGpuEnginePercent=if($engineSamples){$peakEngine}else{$null}
    MemorySamples=$memorySamples
    EngineSamples=$engineSamples
} | ConvertTo-Json
exit $bench.ExitCode

[CmdletBinding()]
param([ValidateSet('q5_0','q8_0','f16')][string]$Model='q5_0',[switch]$VideoOnly)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
Set-Location -LiteralPath $PSScriptRoot
function Run([string]$Exe,[string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe exited with $LASTEXITCODE" }
}
function Fetch([string]$Uri,[string]$Target,[string]$Hash) {
    if ((Test-Path -LiteralPath $Target) -and ((Get-FileHash -LiteralPath $Target).Hash -eq $Hash)) { return }
    $partial="$Target.partial"
    try {
        Run 'curl.exe' @('--proto','=https','--proto-redir','=https','--fail','--location','--retry','2','--output',$partial,$Uri)
        if ((Get-FileHash -LiteralPath $partial -Algorithm SHA256).Hash -ne $Hash) { throw "SHA256 mismatch: $Target" }
        Move-Item -LiteralPath $partial -Destination $Target -Force
    } finally { if (Test-Path -LiteralPath $partial) { Remove-Item -LiteralPath $partial } }
}
$commands=@('py','curl.exe')
if (-not $VideoOnly) { $commands+=@('git','cmake','glslc','cl') }
foreach ($cmd in $commands) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) { throw "Missing $cmd. See README, Windows prerequisites and Developer PowerShell." }
}
if (-not $VideoOnly -and -not $env:VULKAN_SDK) { throw 'Set up the Vulkan SDK and reopen Developer PowerShell.' }
Run 'py' @('-3.12','-c','import sys;sys.exit(int(sys.maxsize < 2**32))')
if (-not (Test-Path '.venv/Scripts/python.exe')) { Run 'py' @('-3.12','-m','venv','.venv') }
$python=Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
Run $python @('-m','pip','--disable-pip-version-check','install','--only-binary=:all:','--require-hashes','-r','requirements.lock','-r','requirements-video.lock')
New-Item -ItemType Directory -Path 'tools','models' -Force | Out-Null
$archive='tools/ffmpeg-9.1.zip'
Fetch 'https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip' $archive 'b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd'
# Extract a verified archive on every install, replacing only these two binaries.
$stage=Join-Path $PSScriptRoot ('tools/ffmpeg-stage-'+[guid]::NewGuid().ToString('N'))
try {
    Expand-Archive -LiteralPath $archive -DestinationPath $stage
    New-Item -ItemType Directory -Path 'tools/ffmpeg/bin' -Force | Out-Null
    foreach ($bin in 'ffmpeg.exe','ffprobe.exe') {
        $found=@(Get-ChildItem $stage -Filter $bin -Recurse -File)
        if ($found.Count -ne 1) { throw "Archive missing $bin" }
        Copy-Item -LiteralPath $found[0].FullName -Destination 'tools/ffmpeg/bin' -Force
    }
} finally { if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force } }
if ($VideoOnly) {
    Run $python @('-m','studio','init')
    Write-Host 'Video download tools installed. Run .\Start.ps1. Transcription requires the full installation.'
    return
}
function Checkout([string]$Path,[string]$Uri,[string]$Tag,[string]$Commit) {
    if (-not (Test-Path "$Path/.git")) { Run 'git' @('clone','--branch',$Tag,'--depth','1',$Uri,$Path) }
    $rev=(& git -C $Path rev-parse HEAD)
    if ($LASTEXITCODE -ne 0 -or $rev -ne $Commit) { throw "Unexpected commit: $Path" }
    $changes=(& git -C $Path status --porcelain)
    if ($LASTEXITCODE -ne 0 -or $changes) { throw "Checkout contains local changes: $Path" }
}
$src='tools/whisper.cpp'
Checkout $src 'https://github.com/ggml-org/whisper.cpp.git' 'v1.9.6' '96ec4d9823e9d0211944172da35f9f29134af990'
Checkout 'tools/spirv-headers' 'https://github.com/KhronosGroup/SPIRV-Headers.git' 'vulkan-sdk-1.4.309.0' '09913f088a1197aba4aefd300a876b2ebbaa3391'
$prefix=Join-Path $PSScriptRoot 'tools/spirv-prefix'
Run 'cmake' @('-S','tools/spirv-headers','-B','tools/spirv-build','-G','Visual Studio 17 2022','-A','x64',"-DCMAKE_INSTALL_PREFIX=$prefix")
Run 'cmake' @('--install','tools/spirv-build','--config','Release')
Run 'cmake' @('-S',$src,'-B','tools/whisper-build','-G','Visual Studio 17 2022','-A','x64',"-DCMAKE_PREFIX_PATH=$prefix",'-DGGML_VULKAN=ON','-DWHISPER_BUILD_TESTS=OFF')
Run 'cmake' @('--build','tools/whisper-build','--config','Release','--target','whisper-cli','--parallel','4')
$hashes=@{q5_0='394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2';q8_0='317eb69c11673c9de1e1f0d459b253999804ec71ac4c23c17ecf5fbe24e259a1';f16='1fc70f774d38eb169993ac391eea357ef47c88757ef72ee5943879b7e8e2bc69'}
$file=if($Model -eq 'f16'){'ggml-large-v3-turbo.bin'}else{"ggml-large-v3-turbo-$Model.bin"}
Fetch "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/$file" "models/$file" $hashes[$Model]
$newConfig=-not (Test-Path 'config.json')
Run $python @('-m','studio','init')
if ($newConfig) {
    $cfg=Get-Content -Raw -Encoding UTF8 config.json | ConvertFrom-Json
    $cfg.model="models/$file"
    [System.IO.File]::WriteAllText((Join-Path $PSScriptRoot 'config.json'),($cfg | ConvertTo-Json))
} else { Write-Host "Existing config.json preserved. Installed model: models/$file" }
Write-Host 'Installation finished. Run .\Check.ps1 and select the Vulkan GPU index in config.json.'

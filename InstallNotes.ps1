[CmdletBinding()]
param([ValidateSet('9B','4B')][string]$Model='9B')
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
$null=Get-Command curl.exe
if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 required.' }
$spec=@{
    '9B'=@('3885219b6810b007914f3a7950a8d1b469d598a5','03b74727a860a56338e042c4420bb3f04b2fec5734175f4cb9fa853daf52b7e8')
    '4B'=@('e87f176479d0855a907a41277aca2f8ee7a09523','00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4')
}
function Get-VerifiedFile([string]$Uri,[string]$Target,[string]$Hash) {
    if (Test-Path -LiteralPath $Target) {
        if ((Get-FileHash -LiteralPath $Target -Algorithm SHA256).Hash -eq $Hash) { return }
        throw "Existing file has a different hash. Preserve it before retrying: $Target"
    }
    $tmp="$Target.$([guid]::NewGuid()).partial"
    try {
        & curl.exe --proto '=https' --proto-redir '=https' --fail --location --retry 2 --output $tmp $Uri
        if ($LASTEXITCODE -ne 0) { throw "Download failed for $Target" }
        if ((Get-FileHash -LiteralPath $tmp -Algorithm SHA256).Hash -ne $Hash) { throw "SHA256 mismatch for $Target" }
        Move-Item -LiteralPath $tmp -Destination $Target
    } finally {
        if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp }
    }
}
$null=New-Item -ItemType Directory -Path 'tools','models' -Force
$archive='tools/llama-b13171-bin-win-vulkan-x64.zip'
Get-VerifiedFile 'https://github.com/ggml-org/llama.cpp/releases/download/b13171/llama-b13171-bin-win-vulkan-x64.zip' $archive '71436f810fce3195ce5f90603184cc14da31f5401c60d1624ef8c723ff74a0cd'
$stage=Join-Path $PSScriptRoot ('tools/llama-stage-'+[guid]::NewGuid())
try {
    Expand-Archive -LiteralPath $archive -DestinationPath $stage
    $cli=Join-Path $stage 'llama-completion.exe'
    if (-not (Test-Path -LiteralPath $cli)) { throw 'Unexpected llama.cpp package' }
    if (Test-Path 'tools/llama') {
        foreach ($item in Get-ChildItem -LiteralPath $stage -File) {
            $installed=Join-Path 'tools/llama' $item.Name
            if (-not (Test-Path -LiteralPath $installed) -or (Get-FileHash -LiteralPath $item.FullName).Hash -ne (Get-FileHash -LiteralPath $installed).Hash) {
                throw 'Existing tools/llama differs. Preserve that folder and install in a clean directory.'
            }
        }
    } else { Move-Item -LiteralPath $stage -Destination 'tools/llama' }
} finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
}
$rev=$spec[$Model][0]
$file="Qwen3.5-$Model-Q4_K_M.gguf"
Get-VerifiedFile "https://huggingface.co/unsloth/Qwen3.5-$Model-GGUF/resolve/$rev/$file" "models/$file" $spec[$Model][1]
& .\tools\llama\llama-completion.exe --offline --list-devices
if ($LASTEXITCODE -ne 0) { throw 'Could not run llama-completion. Check Vulkan driver and VC++ runtime.' }
Write-Host "Installed $file. Restart SpeechStudio. Existing settings are unchanged."

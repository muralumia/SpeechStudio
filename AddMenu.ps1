[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\pythonw.exe'
$console = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf) -or -not (Test-Path -LiteralPath $console -PathType Leaf)) {
    throw 'Не найдена среда Python. Для новой установки используйте Install.cmd в чистой папке.'
}
& $console -E -s -c 'import portalocker, studio.launcher, studio.api, uvicorn'
if ($LASTEXITCODE -ne 0) { throw 'Не хватает библиотек Python. См. docs/1.7.0.md.' }
$programs = [Environment]::GetFolderPath([Environment+SpecialFolder]::Programs)
if (-not $programs) { throw 'Не найдена папка меню Пуск.' }
$folder = Join-Path $programs 'SpeechStudio'
$null = New-Item -Path $folder -ItemType Directory -Force
$shell = New-Object -ComObject WScript.Shell
function New-StudioShortcut([string]$Name, [string]$Arguments) {
    $path = Join-Path $folder ($Name + '.lnk')
    $link = $shell.CreateShortcut($path)
    if ((Test-Path -LiteralPath $path) -and $link.Description -ne 'SpeechStudio launcher') {
        throw "Ярлык с таким именем уже существует. Сохраните или переименуйте его. $path"
    }
    $link.TargetPath = $python
    $link.Arguments = $Arguments
    $link.WorkingDirectory = $PSScriptRoot
    $link.Description = 'SpeechStudio launcher'
    $link.Save()
    $saved = $shell.CreateShortcut($path)
    if (-not (Test-Path -LiteralPath $path) -or $saved.TargetPath -ne $python -or
        $saved.Arguments -ne $Arguments -or $saved.WorkingDirectory -ne $PSScriptRoot) {
        throw "Не удалось проверить ярлык $path"
    }
}
New-StudioShortcut 'SpeechStudio' '-E -s -m studio.launcher'
New-StudioShortcut 'Остановить SpeechStudio' '-E -s -m studio.launcher stop'
Write-Host 'Готово. Выберите SpeechStudio в меню «Пуск».'

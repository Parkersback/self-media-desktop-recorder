$ErrorActionPreference = 'Stop'

$AppDir = $PSScriptRoot
$Recorder = Join-Path $AppDir 'recorder.py'
$Icon = Join-Path $AppDir 'recorder.ico'

if (-not (Test-Path -LiteralPath $Recorder)) {
    throw "找不到录屏工具主程序：$Recorder"
}

if (-not (Test-Path -LiteralPath $Icon)) {
    python (Join-Path $AppDir 'create_icon.py') | Out-Null
}

$Python = (Get-Command python -ErrorAction Stop).Source
$Pythonw = Join-Path (Split-Path -Parent $Python) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $Pythonw)) {
    $Pythonw = $Python
}

$Desktop = [Environment]::GetFolderPath('Desktop')
$ShortcutPath = Join-Path $Desktop '自媒体录屏工具.lnk'

$Shell = New-Object -ComObject WScript.Shell
$Shortcut = $Shell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $Pythonw
$Shortcut.Arguments = "`"$Recorder`""
$Shortcut.WorkingDirectory = $AppDir
$Shortcut.IconLocation = "$Icon,0"
$Shortcut.Description = '自媒体桌面录屏工具'
$Shortcut.Save()

Write-Host "已创建桌面快捷方式：$ShortcutPath"

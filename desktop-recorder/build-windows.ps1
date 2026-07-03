$ErrorActionPreference = 'Stop'

$AppDir = $PSScriptRoot
$ProjectRoot = Split-Path -Parent $AppDir
$Icon = Join-Path $AppDir 'recorder.ico'
$Entry = Join-Path $AppDir 'recorder.py'

if (-not (Test-Path -LiteralPath $Icon)) {
    python (Join-Path $AppDir 'create_icon.py') | Out-Null
}

$Ffmpeg = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
$Ffprobe = (Get-Command ffprobe -ErrorAction SilentlyContinue).Source

if (-not $Ffmpeg) {
    throw '没有找到 ffmpeg。请先安装 FFmpeg 并加入 PATH，然后再打包。'
}

if (-not $Ffprobe) {
    throw '没有找到 ffprobe。请先安装完整 FFmpeg 并加入 PATH，然后再打包。'
}

python -m pip install --upgrade pip
python -m pip install -r (Join-Path $AppDir 'requirements-dev.txt')

Push-Location $ProjectRoot
try {
    $Args = @(
        '--noconfirm',
        '--clean',
        '--windowed',
        '--name', 'SelfMediaRecorder',
        '--icon', $Icon,
        '--add-binary', "$Ffmpeg;.",
        '--add-binary', "$Ffprobe;.",
        $Entry
    )
    python -m PyInstaller @Args

    $DistDir = Join-Path $ProjectRoot 'dist\SelfMediaRecorder'
    Copy-Item -LiteralPath (Join-Path $AppDir 'README.md') -Destination $DistDir -Force
    Copy-Item -LiteralPath (Join-Path $AppDir 'OPEN_SOURCE_RELEASE.md') -Destination $DistDir -Force
    Write-Host "打包完成：$DistDir"
    Write-Host '给普通用户时，发送整个 SelfMediaRecorder 文件夹，不要只发送 exe。'
}
finally {
    Pop-Location
}

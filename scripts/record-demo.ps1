<#
.SYNOPSIS
  录制本机运行中的 MokuDesk 窗口演示视频，并自动生成 MP4 与 GitHub README 适用 GIF。

.EXAMPLE
  .\scripts\record-demo.ps1 -DurationSeconds 20 -WindowTitle "MokuDesk"
#>
param(
  [int]$DurationSeconds = 20,
  [int]$Fps = 15,
  [string]$WindowTitle = 'MokuDesk',
  [string]$OutDir = 'docs\media'
)

$ErrorActionPreference = 'Stop'
$ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue
if (-not $ffmpeg) { throw '未检测到 ffmpeg，请先安装并加入 PATH。' }

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$mp4 = Join-Path $OutDir 'mokudesk-demo.mp4'
$gif = Join-Path $OutDir 'mokudesk-demo.gif'
$palette = Join-Path $env:TEMP 'mokudesk-demo-palette.png'

Write-Host "开始录制窗口 '$WindowTitle'（时长 ${DurationSeconds}s @ ${Fps} FPS）..." -ForegroundColor Cyan
& $ffmpeg.Source -y -f gdigrab -framerate $Fps -t $DurationSeconds -i "title=$WindowTitle" `
  -vf "scale=1280:-2:flags=lanczos,format=yuv420p" -c:v libx264 -crf 21 -preset medium -movflags +faststart $mp4
if ($LASTEXITCODE -ne 0) { throw "录制失败，请确认标题为 '$WindowTitle' 的窗口正在前台可见。" }

Write-Host '正在生成高质量调色板 GIF...' -ForegroundColor Cyan
& $ffmpeg.Source -y -i $mp4 -vf "fps=10,scale=960:-1:flags=lanczos,palettegen=stats_mode=diff" $palette
& $ffmpeg.Source -y -i $mp4 -i $palette -lavfi "fps=10,scale=960:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=bayer:bayer_scale=3" $gif
Remove-Item -Force -ErrorAction SilentlyContinue $palette

Write-Host "录制完成：`n  MP4: $mp4`n  GIF: $gif" -ForegroundColor Green
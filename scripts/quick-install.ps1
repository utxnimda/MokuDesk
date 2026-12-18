<#
.SYNOPSIS
  MokuDesk 一键克隆 + 环境初始化 + 分档构建与安装脚本（Windows PowerShell 5.1 / 7+）

.EXAMPLE
  # 远程一键克隆并安装独立最小版（框架 + 桌宠 + 虚拟伙伴 + 桌宠工坊）
  irm https://raw.githubusercontent.com/utxnimda/MokuDesk/main/scripts/quick-install.ps1 | iex

.EXAMPLE
  # 本地运行：构建并安装「最小 + DSH」自定义插件版
  .\scripts\quick-install.ps1 -Profile minimal-dsh -Mode install

.EXAMPLE
  # 中断后复用原档位，不拉取、不重建，核对同一构建并补齐未投递的插件
  .\scripts\quick-install.ps1 -Profile minimal -Resume

.EXAMPLE
  # 开发者一键克隆并初始化本地开发环境（不安装系统安装包）
  .\scripts\quick-install.ps1 -Profile minimal-dsh -Mode dev
#>
param(
  [ValidateSet('minimal', 'minimal-dsh', 'full')]
  [string]$Profile = 'minimal',

  [ValidateSet('install', 'dev', 'build-only')]
  [string]$Mode = 'install',

  [string]$InstallDir = '',
  [string]$RepoUrl = 'https://github.com/utxnimda/MokuDesk.git',
  [string]$Branch = 'main',
  [switch]$SkipChecks,
  [switch]$Resume
)

$ErrorActionPreference = 'Stop'

function Write-Step([string]$msg) {
  Write-Host "`n==> $msg" -ForegroundColor Cyan
}

function Require-Command([string]$name, [string]$hint) {
  $cmd = Get-Command $name -ErrorAction SilentlyContinue
  if (-not $cmd) {
    throw "缺少必要工具 '$name'。$hint"
  }
  return $cmd.Source
}

Write-Host "MokuDesk 一键安装与初始化（档位：$Profile · 模式：$Mode）" -ForegroundColor Green

function Invoke-MokuEditionDelivery([string]$root, [string]$appVersion, [string[]]$options) {
  $python = Join-Path $root '.venv\Scripts\python.exe'
  $helper = Join-Path $root 'scripts\quick_install.py'
  if (-not (Test-Path -LiteralPath $python -PathType Leaf) -or -not (Test-Path -LiteralPath $helper -PathType Leaf)) {
    throw '未找到原工程的 Python 环境或快速安装脚本。请检查原工程目录。'
  }
  & $python -I -B -X utf8 $helper $Profile $appVersion @options
  if ($LASTEXITCODE -ne 0) {
    throw "请检查上方失败阶段及路径。保留原档位文件。若宿主已安装，解决冲突后在同一工程运行 .\scripts\quick-install.ps1 -Profile $Profile -Resume。"
  }
  Write-Host "已核验 MokuDesk ($Profile)，完成插件投递并请求启动。请在应用内确认插件的安装与启用状态。" -ForegroundColor Green
}

if ($Resume) {
  if ($Mode -ne 'install') { throw '-Resume 只适用于 install 模式。' }
  $local = if ($InstallDir) { $InstallDir } elseif ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { '.' }
  $root = (Resolve-Path -LiteralPath $local).Path
  $appVersion = (Get-Content -Raw -LiteralPath (Join-Path $root 'package.json') -Encoding UTF8 | ConvertFrom-Json).version
  Write-Step "核对本地档位并继续投递 MokuDesk v$appVersion ..."
  Invoke-MokuEditionDelivery $root $appVersion @('--resume')
  return
}

# 1. Environment preflight
Require-Command 'git' '请先安装 Git for Windows：https://git-scm.com/download/win' | Out-Null
Require-Command 'node' '请先安装 Node.js >= 22.12.0：https://nodejs.org/' | Out-Null
Require-Command 'npm' '请确认 npm 已随 Node.js 正确加入 PATH。' | Out-Null
$pyCmd = Get-Command python -ErrorAction SilentlyContinue
if (-not $pyCmd) { $pyCmd = Get-Command py -ErrorAction SilentlyContinue }
if (-not $pyCmd) {
  throw '缺少 Python 3.11+。请从 https://www.python.org/downloads/ 安装并勾选 Add Python to PATH。'
}
if ($Mode -ne 'dev') {
  Require-Command 'cargo' '构建桌面安装包需要 Rust 工具链：https://rustup.rs/' | Out-Null
}

$nodeVer = (node -v).Trim()
Write-Host "检测到环境：Node $nodeVer · Git $((git --version).Trim())"

# 2. Resolve or clone repository
$repoRoot = ''
if (-not $InstallDir -and (Test-Path '.\config\profiles.json') -and (Test-Path '.\package.json')) {
  $repoRoot = (Resolve-Path '.').Path
  Write-Step "检测到已在 MokuDesk 仓库内：$repoRoot"
} else {
  if (-not $InstallDir) {
    $InstallDir = Join-Path $env:USERPROFILE 'MokuDesk'
  }
  if (Test-Path (Join-Path $InstallDir '.git')) {
    $repoRoot = (Resolve-Path $InstallDir).Path
    Write-Step "使用已有仓库目录：$repoRoot（未强制覆盖本地改动）"
  } else {
    Write-Step "正在克隆 $RepoUrl ($Branch) 到 $InstallDir ..."
    git clone --branch $Branch --depth 1 $RepoUrl $InstallDir
    if ($LASTEXITCODE -ne 0) { throw 'git clone 失败，请检查网络连接。' }
    $repoRoot = (Resolve-Path $InstallDir).Path
  }
}

Push-Location $repoRoot
try {
  $cacheTmp = Join-Path $repoRoot '.cache\tmp'
  New-Item -ItemType Directory -Force -Path $cacheTmp | Out-Null
  $env:TEMP = $cacheTmp
  $env:TMP = $cacheTmp
  Remove-Item Env:\CARGO_TARGET_DIR -ErrorAction SilentlyContinue

  # 3. Install locked Node dependencies
  Write-Step '安装锁定前端与脚本依赖 (npm ci)...'
  npm ci
  if ($LASTEXITCODE -ne 0) { throw 'npm ci 执行失败。' }

  # 4. Initialize locked Python .venv
  $venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
  if (-not (Test-Path $venvPython)) {
    Write-Step '创建工程隔离 Python 虚拟环境 (.venv)...'
    if ($pyCmd.Name -eq 'py.exe' -or $pyCmd.Name -eq 'py') {
      & $pyCmd.Source -3 -m venv (Join-Path $repoRoot '.venv')
    } else {
      & $pyCmd.Source -m venv (Join-Path $repoRoot '.venv')
    }
    if ($LASTEXITCODE -ne 0) { throw '创建 Python .venv 失败。' }
  }
  $reqFile = if ($Mode -eq 'dev') { 'packaging\requirements-runtime.txt' } else { 'packaging\requirements-build.txt' }
  Write-Step "安装锁定 Python 依赖 ($reqFile)..."
  & $venvPython -m pip install --upgrade pip --quiet
  & $venvPython -m pip install -r (Join-Path $repoRoot $reqFile)
  if ($LASTEXITCODE -ne 0) { throw "安装 Python 依赖失败：$reqFile" }

  if (-not $SkipChecks) {
    Write-Step '运行源码与契约检查 (version:check / typecheck / test:architecture)...'
    npm run version:check
    if ($LASTEXITCODE -ne 0) { throw 'version:check 失败。' }
    npm run typecheck
    if ($LASTEXITCODE -ne 0) { throw 'typecheck 失败。' }
    npm run test:architecture
    if ($LASTEXITCODE -ne 0) { throw 'test:architecture 失败。' }
  }

  if ($Mode -eq 'dev') {
    Write-Host "`n开发环境初始化完成！" -ForegroundColor Green
    Write-Host "  目录：$repoRoot"
    Write-Host "  启动桌面开发模式：npm run dev"
    Write-Host "  新建插件脚手架：  npm run plugin:new -- my-plugin `"我的插件`""
    Write-Host "  打包档位产物：    npm run build:edition -- --profile $Profile"
    return
  }

  # 5. Build selected edition (host installer + profile .ndpkg modules)
  Write-Step "正在构建 MokuDesk 档位产物：$Profile ..."
  npm run build:edition -- --profile $Profile
  if ($LASTEXITCODE -ne 0) { throw "构建档位 $Profile 失败。" }

  $appVersion = (Get-Content -Raw (Join-Path $repoRoot 'package.json') | ConvertFrom-Json).version
  $editionDir = Join-Path $repoRoot "dist\editions\$Profile\$appVersion"

  if ($Mode -eq 'build-only') {
    Write-Host "`n构建完成（build-only），产物目录：$editionDir" -ForegroundColor Green
    return
  }

  # 6. Install or verify this build, then deliver packages to the resolved inbox.
  Write-Step "正在核验并安装 MokuDesk v$appVersion ..."
  Invoke-MokuEditionDelivery $repoRoot $appVersion @()
} finally {
  Pop-Location
}

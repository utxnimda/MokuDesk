# MokuDesk 发布手册

本手册描述可重复执行的公开交付流程。实际发布版本、下载地址及校验结果分别记录在 [下载索引](downloads.md) 和 [验证记录](verification.md)。版本规则见 [版本维护](versioning.md)，包格式见 [模块包契约](module-packages.md)。

## 1. 公开范围以白名单为准

`config/distribution.json` 决定正式分发范围。当前 `bundledModules` 为空；`publicModules` 列出允许独立公开打包的正式模块。每次只发布实际更新并纳入当次范围的页签，严格检查实际文件与白名单一致。

| 内容 | Git 源码 | App Release | 独立页签 Release |
|---|---|---|---|
| 宿主、正式模块代码、锁文件、测试、文档 | 审阅后提交 | 由版本标签追溯 | 由模块标签追溯 |
| 宠物运行 WebM/PNG 与来源记录 | 审阅后提交 | 仅前端引用的运行媒体 | 不混入业务包 |
| 正式模块的前端、worker、运行资源 | 提交源文件 | 白名单中的 `.ndpkg` | 按模块 ID/版本发布 `.ndpkg` |
| 安装器、便携 ZIP、冻结程序、`.ndpkg` | 不写入 Git | 审核后的明确附件 | 审核后的明确附件 |
| 私有模块、外部导入包、本机运行数据、真实配置、凭据、fixture 二进制与原始视频 | 排除 | 排除 | 排除 |

## 2. 发布前检查与版本准备

```powershell
git status --short --branch
npm run check
npm run desktop:test
```

需要推进宿主版本时，编写发布草稿后运行：

```powershell
npm run version:prepare -- --file .local/next-release.json
npm run version:check
```

若需要发布模块更新，先在目标模块 `manifest.json` 提升版本号（绝不复用已有版本替换不同摘要）。审阅无误后提交干净源码。

## 3. 干净构建与隔离暂存

在 Windows PowerShell 中将临时目录隔离在工程 `.cache/tmp` 并清除外部 `CARGO_TARGET_DIR`：

```powershell
$env:TEMP = Join-Path (Get-Location) '.cache\tmp'
$env:TMP  = $env:TEMP
Remove-Item Env:\CARGO_TARGET_DIR -ErrorAction SilentlyContinue

npm run build
npm run build:module -- virtual-partner
npm run build:module -- companion-studio

npm run release:stage -- app
npm run release:stage -- module virtual-partner
npm run release:stage -- module companion-studio
```

暂存目录输出至：
- `dist/releases/app/<App版本>/`（`MokuDesk_<版本>_x64-setup.exe`、`MokuDesk_<版本>_windows-x64_portable.zip`、`app-manifest.json`、`release-manifest.json`、`SHA256SUMS.txt`）
- `dist/releases/modules/<模块ID>/<模块版本>/`（`<模块ID>-<版本>.ndpkg`、`manifest.json`、`release-manifest.json`、`SHA256SUMS.txt`）

## 4. 推送源码、注解标签与 GitHub Release

```powershell
$releaseRepo = 'utxnimda/MokuDesk'
$appTag = 'v1.0.0'
$moduleTag = 'modules/virtual-partner/v1.7.6'

git tag -a $appTag $releaseCommit -m 'MokuDesk 1.0.0'
git tag -a $moduleTag $moduleCommit -m 'virtual-partner 1.7.6'
git push --atomic origin main "refs/tags/$appTag" "refs/tags/$moduleTag"
```

使用 UTF-8 `--notes-file` 创建 Release（模块设 `--latest=false`，App 设 `--latest=true`，加 `--verify-tag`）：

```powershell
gh release create $moduleTag @moduleFiles --repo $releaseRepo --verify-tag --title '虚拟伙伴 1.7.6' --notes-file .local/release-virtual-partner.md --latest=false
gh release create $appTag @appFiles --repo $releaseRepo --verify-tag --title 'MokuDesk 1.0.0' --notes-file .local/release-app.md --latest=true
```

## 5. 远端回下核验与更新索引

发布后将全部远端附件下载到全新本地临时目录，逐一核对字节大小与 SHA-256 与暂存清单一致，再更新 `docs/downloads.md` 与 `docs/verification.md` 并单独提交推送（不移动已发布标签）。

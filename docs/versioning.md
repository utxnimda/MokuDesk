# 宿主与模块版本维护

宿主/core 版本与独立页签包版本分别维护。App 发布包含宿主版本与显式随附模块清单（当前默认为空）；用户后来导入或选择其他模块版本，不修改宿主版本。可独立构建的公开模块见 `config/distribution.json`，已发布版本及摘要见 [下载索引](downloads.md)。

实际交付按 [发布手册](releasing.md) 执行：范围审计、干净构建、独立暂存、源码/标签推送、明确附件上传、远端下载核验与下载索引更新。实际完成状态以 [下载索引](downloads.md) 为准。

## 权威边界

| 记录 | 权威范围 |
|---|---|
| `config/version.json` | 宿主/core 版本与功能迭代历史 |
| 包内 `manifest.json` | 模块 ID、版本、API、数据 schema 和源码来源 |
| `app-manifest.json` | 该次 App 默认随附包及摘要 |
| `config/module-sources.json` | 本地构建入口及外部构建器，不授予公开分发资格 |
| `config/distribution.json` | 本次 App 随附及允许独立公开的正式模块 ID |
| 本机选择与激活状态 | 用户选择和实际运行的精确版本 |

## 宿主/core

```powershell
npm run version:prepare -- --file .local/next-release.json
npm run version:sync
npm run version:check
```

脚本校验日期、语义版本与功能变化并追加历史，自动同步 `package.json`、`package-lock.json`、`tauri.conf.json`、`Cargo.toml`、`Cargo.lock` 与 `CHANGELOG.md`。不得单独手改这些宿主版本。

语义版本规则：首次能力从 `0.1.0` 开始，兼容增强升 `minor`（`changed`）、修复升 `patch`（`fixed`）、不兼容变化明确 `breaking`。命令不自动提交、打标签或发布。

## 独立模块包

各模块在自身 `manifest.json` 维护版本。单模块更新不强制修改中央历史或宿主版本。 包版本使用三段非负十进制整数，每段最多 9 位，除单个 `0` 外不带前导零。预发布由索引渠道区分，模块版本不带 `-beta.N` 后缀。

同 ID / 版本 / 目标的正式产物不可换为不同摘要；改内容需先升版本。Git 标签使用 `modules/<id>/v<version>`；标签追溯源码，SHA-256 追溯实际产物。包 `source` 须为本仓库已提交且干净的完整 SHA；复用未改模块的原包时保留其原源码身份。测试 fixture 禁止进入公开分发清单。

## 默认版本、个人选择与数据

App 索引给出随附默认版本；个人选择独立保存，App 升级不得静默重置个人选择。`hostApi`、`dataSchema` 与包语义版本独立；`dataSchema` 不兼容时直接拒绝激活，不自动降级或覆写用户数据。

## 交付范围与本地发布暂存

| 内容 | 源码 Git | App Release | 独立页签 Release |
|---|---|---|---|
| 宿主、正式模块源码、锁文件、测试、文档 | 纳入审阅提交 | 由对应 Git 标签追溯 | 由对应 Git 标签追溯 |
| 宠物运行 WebM/PNG、来源记录与作者工具 | 纳入审阅提交 | 仅前端引用的运行媒体 | 不混入业务页签 |
| 模块自己的前端、worker 与资源 | 提交源文件 | 只随附白名单中的 `.ndpkg` | 按模块 ID/版本独立打包 |
| EXE、安装器、便携 ZIP、`.ndpkg` | 不写入源码历史 | 审核后作为附件 | 审核后作为附件 |
| 私有模块、本机导入包、私人配置与运行数据、fixture 包、原始视频及完整母版 | 排除 | 排除 | 排除 |

先审阅源码范围并完成干净提交，再执行构建与暂存：

```powershell
npm run build
npm run build:module -- virtual-partner
npm run release:stage -- app
npm run release:stage -- module virtual-partner
```

暂存目录分别为 `dist/releases/app/<App版本>/` 和 `dist/releases/modules/<模块ID>/<模块版本>/`，均含 `release-manifest.json` 与 `SHA256SUMS.txt`；已有同版本目录拒绝覆盖。

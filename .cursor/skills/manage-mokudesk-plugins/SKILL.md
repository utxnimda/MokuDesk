---
name: manage-mokudesk-plugins
description: Manage MokuDesk versioned .ndpkg plugins end-to-end: list, register, doctor/validate, bump version, build, import to local inbox, export portable share bundles, and stage releases. Use when managing, importing, exporting, packaging, updating, or releasing MokuDesk plugins.
---

# MokuDesk 插件全生命周期管理流程

本 Skill 仅负责**流程编排与检查顺序**；全部具体操作均通过仓库内的确定性参数化脚本（`scripts/plugin-ops.mjs` 等）执行，脱离 AI 也可在终端直接手动复现。

## 标准化命令总览（手动 / AI 通用）

| 操作 | 确定性命令（函数 + 参数） |
|---|---|
| 查看全部公开插件与产物状态 | `npm run plugin:ops -- list` |
| 登记新插件到构建与分发白名单 | `npm run plugin:ops -- register --id <id> [--source-path <rel>] [--profile minimal\|minimal-dsh\|full]` |
| 插件契约、SDK 与架构边界体检 | `npm run plugin:ops -- doctor --id <id>` |
| 升级插件语义版本（禁止覆盖已发布摘要） | `npm run plugin:ops -- bump --id <id> --type patch\|minor\|major` |
| 隔离临时目录并打包 `.ndpkg` | `npm run plugin:ops -- build --id <id>` |
| 导入 `.ndpkg` 到本机自动扫描收件箱 | `npm run plugin:ops -- import --id <id>` 或 `--file <path.ndpkg>` |
| 导出含校验清单的可分享插件目录 | `npm run plugin:ops -- export --id <id> --out <dir>` |
| 基于干净 Git 提交暂存正式 Release 目录 | `npm run plugin:ops -- stage --target module --id <id>` |

## 常用工作流编排

### 流程 A：本地改完代码 → 打包 → 导入本机体验
```text
- [ ] 1. `npm run plugin:ops -- doctor --id <id>`（确认契约、类型与边界无误）
- [ ] 2. 若已导入过同版本，先升版：`npm run plugin:ops -- bump --id <id> --type patch`
- [ ] 3. 打包产物：`npm run plugin:ops -- build --id <id>`
- [ ] 4. 投递本机收件箱：`npm run plugin:ops -- import --id <id>`
- [ ] 5. 切回 MokuDesk（或在「功能管理」点「扫描更新」）一键安装并切换
```

### 流程 B：导出插件分享给他人
```text
- [ ] 1. `npm run plugin:ops -- list` 确认目标版本已构建（`built: true`）
- [ ] 2. `npm run plugin:ops -- export --id <id> --out <导出目录>`
- [ ] 3. 交付物包含 `<id>-<version>.ndpkg`、`manifest.json`、`SHA256SUMS.txt` 与 `README-IMPORT.txt`
```

### 流程 C：正式发布插件到 GitHub Release（需用户明确授权 Git/Release）
```text
- [ ] 1. 运行对应测试（如 `npm run check` / `npm run test:dsh`）与 `npm run plugin:ops -- doctor --id <id>`
- [ ] 2. 提交干净源码（确保 `git status` 干净，`dirty: false`）
- [ ] 3. 干净重打包：`npm run plugin:ops -- build --id <id>`
- [ ] 4. 隔离暂存：`npm run plugin:ops -- stage --target module --id <id>`
- [ ] 5. 打注解标签 `modules/<id>/v<version>` 并按 `docs/releasing.md` 创建 Release 与回下校验 SHA-256
```

## 安全与不可变约束

- 同 `(id, version)` 绝不覆盖不同摘要的 `.ndpkg`，修改后必须先 `bump` 升版。
- 导入/导出均执行 SHA-256 核对；严禁混入本机配置、凭据或运行数据。
- `git commit`、`git push`、打标签与创建公开 Release 必须获得用户当次明确授权。

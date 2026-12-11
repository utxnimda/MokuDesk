---
name: opendesk-edition-release
description: Build and stage MokuDesk host releases, independent module releases, and edition bundles (minimal, minimal-dsh, full), prepare host versions, and verify remote SHA-256 downloads. Use when preparing MokuDesk releases, building editions, bumping versions, or staging verified packages.
disable-model-invocation: true
---

# MokuDesk 版本制备、发行档位与发布编排流程

本 Skill 仅编排标准发布流程；每个动作都调用仓库内参数化脚本，手动终端执行效果完全一致。

## 1. 发行档位（`config/profiles.json`）

| 档位 | 包含模块 | 命令 |
|---|---|---|
| `minimal` | `virtual-partner`、`companion-studio` | `npm run build:edition:minimal` |
| `minimal-dsh` | `virtual-partner`、`companion-studio`、`deepseek-harness` | `npm run build:edition:minimal-dsh` |
| `full` | 全部公开白名单模块 | `npm run build:edition:full` |

## 2. 标准公开 Release 流程（对应 `docs/releasing.md`）

```text
- [ ] Step 1: 宿主升版：编写 .local/next-release.json 后运行 npm run version:prepare -- --file .local/next-release.json
- [ ] Step 2: 模块升版：对有改动的模块运行 npm run plugin:ops -- bump --id <id> --type patch|minor
- [ ] Step 3: 全量验证：npm run check && npm run desktop:test
- [ ] Step 4: 经用户明确授权后提交干净源码（确保 git status 干净，dirty=false）
- [ ] Step 5: 干净构建：npm run build 与 npm run plugin:ops -- build --id <id>
- [ ] Step 6: 隔离暂存：npm run plugin:ops -- stage --target app 与 npm run plugin:ops -- stage --target module --id <id>
- [ ] Step 7: 打注解标签（v<ver> 与 modules/<id>/v<ver>）并原子推送，使用 gh release create --verify-tag 发布
- [ ] Step 8: 远端回下全部附件到全新临时目录逐字节核验 SHA-256，更新 docs/downloads.md 与 docs/verification.md
```

## 硬性约束

- 宿主版本严禁手改 `package.json` / `Cargo.toml` / `tauri.conf.json`，必须走 `npm run version:prepare`。
- 同 `(id, version)` 禁止覆写不同摘要的 `.ndpkg`。
- `git commit`、`git push`、打标签与创建公开 GitHub Release 必须先获得用户明确授权。

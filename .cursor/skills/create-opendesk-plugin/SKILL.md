---
name: create-opendesk-plugin
description: Scaffold, implement, register, test, and package a new MokuDesk versioned module plugin (.ndpkg), supporting internal hostApi 1 tabs, external hostApi 2 Web App embeds, and all 3 visual style modes (host / standalone / hybrid). Use when creating a new MokuDesk tab/plugin or embedding an external app.
---

# 创建 MokuDesk 版本化插件流程

本 Skill 只负责编排从脚手架到可安装 `.ndpkg` 的完整步骤；具体脚手架、登记、体检、打包、导入均由参数化脚本 `scripts/new-plugin.mjs` 与 `scripts/plugin-ops.mjs` 完成（脱离 AI 亦可直接手动执行）。

## 1. 先选定架构类型与外观模式

- **插件类型（`--type`）**：
  - `internal`（默认，`hostApi: 1`）：位于 `apps/features/<snake_id>/`，Vue 前端 + Python Worker，适合原生工具/AI 助手。
  - `external`（`hostApi: 2`, `webApp: true`）：位于 `plugins/<id>/integrations/opendesk/`，通过本地回环代理承载外部 Web 应用（如 DSH），支持可选 `standalone` 独立窗口交接。
- **外观模式（`--style`）**：
  - `host`（默认，推荐）：接入 `createModuleBridge({ backdrop: 'transparent' })` + `surface.css` + `lumen-kit.css`，直接透出宿主唯一实例 WebGL2 动态光场，自动同步 4 套配色、深度磨砂玻璃与 UE5 扫光按钮。
  - `standalone`：宿主提供实底不透明容器（`backdrop: 'opaque'`），插件完全自管 UI 与配色。
  - `hybrid`：默认跟随主框架，同时通过 `bridge.host.appearance.setBackdrop('transparent' | 'opaque')` 运行时切换主框架融合 / 独立风格（如 DSH）。

## 2. 执行清单（脚本 + 参数）

```text
- [ ] Step 1: 生成脚手架：npm run plugin:new -- <id> "<显示名称>" --type internal|external --style host|standalone|hybrid
- [ ] Step 2: 实现后台方法（backend/service.py，严格隔离 OPENDESK_MODULE_DATA_DIR，短 RPC < 8s，单包 < 64 KiB）
- [ ] Step 3: 完善前端页面（使用 --md-* 变量与 .md-card/.md-btn-primary 套件；严禁导入 @tauri-apps/*）
- [ ] Step 4: 登记白名单：npm run plugin:ops -- register --id <id> [--source-path ...] [--profile minimal|minimal-dsh|full]
- [ ] Step 5: 体检与测试：npm run plugin:ops -- doctor --id <id>
- [ ] Step 6: 打包与本机导入体验：npm run plugin:ops -- build --id <id> && npm run plugin:ops -- import --id <id>
```

## 3. 外部插件嵌入要点（`hostApi: 2` / `webApp: true`）

- 本地代理只监听 `127.0.0.1:<随机端口>` 并严格校验 `Host` 头；服务端完成鉴权换票，不把敏感令牌暴露到浏览器 URL。
- 如需让内嵌 Web 应用同步主框架效果，通过 `bridge.host.appearance.onChange()` 实时推送 `{ theme, frosted, transparentHost }`，并在独立窗口运行时回退到内置渐变底（避免无宿主画布时透空）。
- 参考标杆实现：`plugins/deepseek-harness/`（模式 3 混合双模式 + 独立窗口交接 + MCP 跨页签桥接）与 `plugins/ue-launcher/`（模式 2 原生融合）。

## 附加参考

- 详细 SDK 协议、RPC 限制与存储约束：[reference.md](reference.md)
- 插件生命周期操作（导入 / 导出 / 升版 / 发布）：见 `manage-mokudesk-plugins` Skill
- 仓库文档：`docs/adding-a-module.md`、`docs/module-packages.md`

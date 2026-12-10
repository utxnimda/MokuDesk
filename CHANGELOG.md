# 更新记录

<!-- Generated from config/version.json by scripts/version.mjs. Do not edit directly. -->

## 1.0.0 — 2026-12-10

MokuDesk 首个公开开源版本：提供轻薄三层桌面工作台宿主、9 套界面风格与 8 款独立配色、透明桌宠与动态自定义桌宠注册、通用 AI 连接及本地 .ndpkg 模块自动扫描更新能力。

- **桌面工作台 0.1.0**（新增，`core.workbench`）：基于 Tauri 2 + Vue 3 / TypeScript + Python Worker 的三层桌面工作台框架，提供系统托盘、运行诊断、受控 IPC、工作台入口及二次元/薄荷奶油/星图远征/深海透明/Codex/Cursor 等 9 套布局风格。
- **版本与更新追踪 0.1.0**（新增，`core.versioning`）：宿主与应用功能独立语义版本追踪，统一同步构建版本、生成更新记录并支持在界面查看构建来源与迭代明细。
- **页签包与版本管理 0.1.0**（新增，`core.module-packages`）：支持本地 .ndpkg 版本化模块包的独立导入、SHA-256 与清单校验、多版本共存切换、本地扫描目录自动发现与一键安装/切换弹窗，以及受控跨页签工具协作与 Web App 承载。
- **外观与个性化 0.1.0**（新增，`core.personalization`）：支持 9 种布局风格与 8 款独立配色实时预览、建议配色切换，并将外观主题自动同步到新版功能页签。
- **透明桌面宠物 0.1.0**（新增，`core.companion`）：内置透明桌面宠物「阿沐」（骑行 / 托腮思考），支持独立透明悬浮窗、应用内陪伴与统一 Vue 右键控制面板；提供动态自定义桌宠目录与三窗口实时同步，配合「桌宠工坊」一键注册自定义角色。
- **通用 AI 连接 0.1.0**（新增，`core.shared-ai`）：宿主级通用 AI 连接配置（OpenAI 兼容 API 与本地 Cursor / Codex ACP），凭据经 Windows DPAPI 加密托管，支持保存前可用性检测与各页签自主拉取模型。

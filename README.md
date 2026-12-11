# MokuDesk

[![Check](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 **AI 时代** 的本地化、版本化 Windows 桌面工作台框架（**Tauri 2 + Vue 3 / TypeScript + Python Worker**）。宿主聚焦桌面视口、光场风格、通用 AI 密钥与代理托管、透明桌面宠物及 `.ndpkg` 生命周期；所有业务能力作为独立版本化插件按需插拔。

> 当前版本：**`v1.2.0`** · [更新日志](CHANGELOG.md) · [下载索引](docs/downloads.md) · [B站完整介绍脚本](docs/bilibili-intro-guide.md) · [文档导航](#文档导航)

---

## 为什么是 MokuDesk？

- **AI 时代的本地桌面中枢**：告别散落的网页标签、终端 Agent 与到处粘贴的 API Key——通用 AI 连接与 HTTP/SOCKS5 代理经 Windows DPAPI 一次加密托管，全插件共享。
- **独立版本化 `.ndpkg` 热插拔**：每个业务页签自带隔离运行环境与数据目录，支持本地扫描一键更新、多版本共存切换、SHA-256 校验与损坏拒绝覆盖。
- **统一 UE5 光场美学 × 开发者自由度**：宿主共享唯一 WebGL2 实时光场与纯 CSS `lumen-kit.css`，插件可自由选择融入主框架、独立外壳或混合双模式（含独立窗口）。
- **脚本 + Skill 双驱动**：插件建工程、体检、升版、打包、导入、导出全部沉淀为参数化 CLI（`plugin:ops`）并封装为标准 Skill——AI Agent 可自动编排，脱离 AI 也能手动复现。

---

## 演示

![MokuDesk v1.2.0 UE5 虚幻炫光工作台（曜石暗夜 × 樱月星光）：3D 透明桌宠 · DSH 本地源码编译与独立窗口 · MCP 跨页签调度 · 虚拟伙伴 · 自动更新](docs/media/mokudesk-demo.gif)

> 📺 [4K 超清演示视频 (`docs/media/mokudesk-demo.mp4`)](docs/media/mokudesk-demo.mp4) · [本机录制脚本](scripts/record-demo.ps1)

<table>
  <tr>
    <td width="25%"><img src="docs/media/ui-styles.png" alt="UE5 虚幻炫光工作台与 3D 阿沐" /><br/><sub><b>UE5 虚幻炫光</b>：曜石暗夜 / 樱月星光 · 深度磨砂 · 5 款动态图形</sub></td>
    <td width="25%"><img src="docs/media/companions-live.png" alt="桌面透明悬浮宠物与 25%-100% 透明度滑块" /><br/><sub><b>3D 透明桌宠</b>：桌面置顶穿透 · 25%–100% 滑块 · 工坊注册</sub></td>
    <td width="25%"><img src="docs/media/dsh-mcp.png" alt="DSH 启动运行、源码编译与 MCP 跨页签互联" /><br/><sub><b>DSH × MCP</b>：源码编译 · 页签运行 · 独立窗口 · 分级审批</sub></td>
    <td width="25%"><img src="docs/media/package-updates.png" alt="本地 .ndpkg 版本化包管理与自动扫描更新" /><br/><sub><b>版本化插件</b>：本地扫描一键安装 · 多版本共存与版本溯源</sub></td>
  </tr>
</table>

---

## 快速安装（Windows x64）

环境需求：Git、Node.js `>= 22.12`（运行 DSH 需 `>= 24.9`）、Python `>= 3.11`（构建安装包需 Rust + Windows SDK）。也可直接前往 [Releases](https://github.com/utxnimda/MokuDesk/releases) 下载安装器、便携包与独立 `.ndpkg` 插件。

```powershell
# 一键克隆、初始化、构建并安装「独立最小版」
irm https://raw.githubusercontent.com/utxnimda/MokuDesk/main/scripts/quick-install.ps1 | iex
```

| 发行档位 | 包含模块 | 构建命令 |
|---|---|---|
| **`minimal`** | 宿主框架 + 3D 透明桌宠 + `virtual-partner` + `companion-studio` | `npm run build:edition:minimal` |
| **`minimal-dsh`** | `minimal` 全部 + `deepseek-harness`（DSH 源码编译、独立窗口与 MCP 互联） | `npm run build:edition:minimal-dsh` |
| **`full`** | 全部公开白名单模块（含 `ue-launcher` 等） | `npm run build:edition:full` |

---

## 核心模块与特性

| 模块 / 能力 | 核心亮点 | 文档与源码来源 |
|---|---|---|
| **UE5 虚幻炫光工作台** | 实时 WebGL2 光场 + 深度磨砂玻璃 + 5 款 3D/4D 动态图形（有角色自动避让）+ 一键「纯净背景」全屏 | [外观与架构](docs/architecture.md) · [通用 AI](docs/shared-ai.md) |
| **3D 透明桌宠 & 桌宠工坊** (`companion-studio`) | 内置 3D 星月阿沐（用电脑/吃饭动图）、像素穿透与 `25%–100%` 滑块；工坊支持单图/视频绿幕抠图一键注册自定义桌宠 | [桌宠资源说明](docs/companion-assets.md) |
| **DeepSeek Harness** (`deepseek-harness`) | 支持 npm 预编译包或直连本地源码仓（`pnpm install` / `build:artifacts` / `dev:web`）；支持跟随主框架光场或独立风格切换、独立顶层窗口运行及跨页签 MCP 分级审批 | [使用与源码编译](docs/deepseek-harness.md)<br/>官方上游（MIT）：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)<br/>衍生增强仓（基于 `0.2.3-alpha.2`）：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic) |
| **虚拟伙伴** (`virtual-partner`) | 纯本地 SQLite 三层记忆体 + 自主心跳行为引擎（定时逛 B 站/AcFun、防诱导合规回复、自动整理见闻小册子分享） | [虚拟伙伴说明](docs/virtual-partner.md) |

---

## 插件开发与标准化工作流

MokuDesk 将插件契约与日常运维沉淀为 **确定性 CLI 脚本 + 配套 Cursor Skills**（脱离 AI 也可直接运行脚本；详阅 [添加模块](docs/adding-a-module.md)）：

- **双插件模式**：内部原生插件（`hostApi: 1`，Vue + Python stdio RPC）与外部 Web App 嵌入（`hostApi: 2`，本地 `127.0.0.1` 代理 + 可选 `standalone` 独立窗口）。
- **三种外观契约**：`host`（推荐，透出宿主 WebGL2 光场 + `lumen-kit.css`）、`standalone`（独立实底外壳）、`hybrid`（通过 `bridge.host.appearance` 实时双模式切换）。
- **隔离与安全**：运行数据限定在 `OPENDESK_MODULE_DATA_DIR`，密钥走 Windows DPAPI，跨页签写操作强制 Rust 原生逐次审批。

| 场景 | 对应 Skill（直接交给 AI 执行） | 手动脚本命令（无 AI 亦可复现） |
|---|---|---|
| **新建内部 / 外部插件** | [`create-opendesk-plugin`](.cursor/skills/create-opendesk-plugin/SKILL.md) | `npm run plugin:new -- <id> "<名称>" --style host --type internal` |
| **插件体检 / 升版 / 打包 / 导入导出** | [`manage-mokudesk-plugins`](.cursor/skills/manage-mokudesk-plugins/SKILL.md) | `npm run plugin:ops -- list \| doctor \| bump \| build \| import \| export --id <id>` |
| **宿主升版与多档位正式发版** | [`opendesk-edition-release`](.cursor/skills/opendesk-edition-release/SKILL.md) | `npm run version:prepare -- --file <草稿>` · `npm run plugin:ops -- stage --target app` |
| **制作透明循环 3D/2D 桌面宠物** | [`create-companion-pet`](.cursor/skills/create-companion-pet/SKILL.md) | 通过「桌宠工坊」页签上传图片/绿幕视频自动抠图注册 |

```powershell
npm run dev                             # 启动桌面开发模式
npm run check && npm run desktop:test   # 运行全量检查（版本/类型/架构边界/前端/Worker/Rust 单测）
npm run plugin:ops -- list              # 查看全部公开插件版本与构建/暂存状态
```

---

## 文档导航

- **协作与架构**：[AGENTS.md](AGENTS.md) · [工程原则](docs/principles.md) · [架构与边界](docs/architecture.md) · [数据与资源规范](docs/data-and-resources.md) · [AI Rules & Skills](.cursor/)
- **模块与生态**：[添加模块](docs/adding-a-module.md) · [模块包契约](docs/module-packages.md) · [DeepSeek Harness](docs/deepseek-harness.md) · [虚拟伙伴](docs/virtual-partner.md) · [桌宠资源](docs/companion-assets.md) · [通用 AI](docs/shared-ai.md)
- **版本、发布与视频**：[下载索引](docs/downloads.md) · [版本维护](docs/versioning.md) · [发布手册](docs/releasing.md) · [验证记录](docs/verification.md) · [B站介绍视频分镜](docs/bilibili-intro-guide.md)

## 许可与合规说明

- 本仓库源码基于 [MIT License](LICENSE) 开源；内置人物立绘/动图与演示画面仅供本项目演示与个人本地使用，未经授权不得单独提取作商业再分发。
- **第三方集成声明**：`deepseek-harness` 页签包为独立第三方本地启动、反向代理与 MCP 桥接工具，**未打包或再分发 DeepSeek Harness 源码/二进制，且非 DeepSeek AI 官方出品或背书**；官方上游为 MIT 许可的 [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)，本机扩展衍生仓 [utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic) 保留原始 MIT 版权声明。接入第三方 CLI/API 或平台接口（如 B 站 / AcFun / 外部 AI 服务）时，请自觉遵守目标平台服务条款与使用限制。

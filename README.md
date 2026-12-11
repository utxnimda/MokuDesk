# MokuDesk

[![Check](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 **AI 时代** 的本地化、版本化 Windows 桌面工作台框架（Tauri 2 + Vue 3 + Python Worker）。

- 宿主负责桌面视口、光场风格、通用 AI 密钥与代理托管、透明桌面宠物及 `.ndpkg` 生命周期。
- 所有业务能力均作为独立版本化插件按需插拔，不绑死主程序。

> 当前版本：**`v1.2.0`** · [更新日志](CHANGELOG.md) · [下载索引](docs/downloads.md) · [B站完整介绍脚本](docs/bilibili-intro-guide.md) · [文档导航](#文档导航)

---

## 为什么是 MokuDesk？

- **AI 时代的本地桌面中枢**
  - 告别散落的网页标签、多个终端 Agent 与四处粘贴的明文 API Key。
  - 通用 AI 连接与 HTTP/SOCKS5 代理经 Windows DPAPI 一次加密托管，全插件共享。
- **独立版本化 `.ndpkg` 热插拔**
  - 每个业务页签自带隔离运行环境与数据目录，彼此互不污染。
  - 支持本地扫描一键更新、多版本共存切换、SHA-256 校验与损坏拒绝覆盖。
- **统一 UE5 光场美学 × 开发者自由度**
  - 宿主共享唯一 WebGL2 实时光场与纯 CSS `lumen-kit.css` 视觉套件。
  - 插件可自由选择融入主框架、独立外壳或混合双模式（含独立顶层窗口）。
- **脚本 + Skill 双驱动**
  - 建工程、体检、升版、打包、导入、导出全部沉淀为参数化 CLI（`plugin:ops`）。
  - 配套标准 Cursor Skills：AI 可自动编排，脱离 AI 也能手动复现。

---

## 演示

![MokuDesk v1.2.0 UE5 虚幻炫光工作台](docs/media/mokudesk-demo.gif)

> 📺 [4K 超清演示视频 (`docs/media/mokudesk-demo.mp4`)](docs/media/mokudesk-demo.mp4) · [本机录制脚本](scripts/record-demo.ps1)

<table>
  <tr>
    <td width="25%"><img src="docs/media/ui-styles.png" alt="UE5 虚幻炫光工作台" /><br/><sub><b>UE5 虚幻炫光</b><br/>曜石暗夜 / 樱月星光 · 5 款动态图形</sub></td>
    <td width="25%"><img src="docs/media/companions-live.png" alt="3D 透明桌宠" /><br/><sub><b>3D 透明桌宠</b><br/>桌面置顶穿透 · 25%–100% 滑块</sub></td>
    <td width="25%"><img src="docs/media/dsh-mcp.png" alt="DSH 与 MCP 互联" /><br/><sub><b>DSH × MCP</b><br/>源码编译 · 独立窗口 · 分级审批</sub></td>
    <td width="25%"><img src="docs/media/package-updates.png" alt="版本化插件管理" /><br/><sub><b>版本化插件</b><br/>扫描安装 · 多版本共存与溯源</sub></td>
  </tr>
</table>

---

## 快速安装（Windows x64）

- **环境需求**：Git、Node.js `>= 22.12`（运行 DSH 需 `>= 24.9`）、Python `>= 3.11`（自建安装包需 Rust + Windows SDK）。
- **直接下载**：前往 [Releases](https://github.com/utxnimda/MokuDesk/releases) 获取安装器、便携包与独立 `.ndpkg` 插件。

```powershell
# 一键克隆、初始化、构建并安装「独立最小版」
irm https://raw.githubusercontent.com/utxnimda/MokuDesk/main/scripts/quick-install.ps1 | iex
```

| 发行档位 | 包含范围 | 构建命令 |
|---|---|---|
| **`minimal`** | 宿主 + 3D 桌宠 + `virtual-partner` + `companion-studio` | `npm run build:edition:minimal` |
| **`minimal-dsh`** | `minimal` 全部 + `deepseek-harness` | `npm run build:edition:minimal-dsh` |
| **`full`** | 全部公开白名单模块（含 `ue-launcher` 等） | `npm run build:edition:full` |

---

## 核心模块与特性

- **UE5 虚幻炫光工作台**（[架构与边界](docs/architecture.md) · [通用 AI](docs/shared-ai.md)）
  - 实时 WebGL2 光场着色器 + 可叠加深度磨砂玻璃，5 款配色一键联动。
  - 内置 5 款 3D/4D 动态图形（有角色自动避让），支持一键「纯净背景」全屏展示。
- **3D 透明桌宠 & 桌宠工坊**（`companion-studio` · [桌宠资源说明](docs/companion-assets.md)）
  - 内置 3D 星月阿沐（用电脑 / 吃饭循环动图），支持像素级穿透与 `25%–100%` 滑块。
  - 「桌宠工坊」支持上传单图或绿幕视频自动抠图去溢色，一键注册自定义桌宠。
- **DeepSeek Harness**（`deepseek-harness` · [使用与源码编译](docs/deepseek-harness.md)）
  - 支持 npm 预编译包，或直连本地源码仓一键执行依赖安装、构建产物与热开发。
  - 支持跟随主框架光场或独立风格切换，支持脱离宿主以独立顶层窗口持续运行。
  - 自动注入跨页签 MCP 桥接，读/导航/写操作分级授权，写操作强制 Rust 逐次审批。
  - 官方上游（MIT）：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
  - 衍生增强仓（基于 `0.2.3-alpha.2`）：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic)
- **虚拟伙伴**（`virtual-partner` · [虚拟伙伴说明](docs/virtual-partner.md)）
  - 纯本地 SQLite 三层记忆体（核心人设 / 语义事实 / 情景时间线）。
  - 自主心跳逛 B 站与 AcFun，支持多层防诱导合规回复，自动整理见闻小册子分享。
  - 支持未分栏实时进度流，或一键开启「动态分栏（网格模式）」集中浏览互动反馈。

---

## 插件开发与标准化工作流

全部插件契约与日常运维均沉淀为 **CLI 脚本 + Cursor Skills**（详阅 [添加模块](docs/adding-a-module.md)）：

- **双插件模式**
  - 内部原生插件（`hostApi: 1`）：Vue 前端 + Python Worker stdio RPC。
  - 外部应用嵌入（`hostApi: 2`）：本地 `127.0.0.1` 代理 + 可选 `standalone` 独立窗口。
- **三种外观契约**
  - `host`（推荐）：透出宿主 WebGL2 实时光场，直接复用 `lumen-kit.css` 套件。
  - `standalone`：独立实底外壳，完全自主控制视觉风格。
  - `hybrid`：通过 `bridge.host.appearance` 在融合与独立风格间实时切换。
- **数据隔离与安全边界**
  - 运行数据限定在 `OPENDESK_MODULE_DATA_DIR`，互不越权读写。
  - 敏感凭据走 Windows DPAPI 加密，跨页签写操作强制 Rust 原生逐次审批。

### 标准化 Skills 与对应脚本

| 场景 | 对应 Skill | 手动脚本命令（无 AI 亦可复现） |
|---|---|---|
| **新建插件** | [`create-opendesk-plugin`](.cursor/skills/create-opendesk-plugin/SKILL.md) | `npm run plugin:new -- <id> "<名称>" --style host --type internal` |
| **管理与打包** | [`manage-mokudesk-plugins`](.cursor/skills/manage-mokudesk-plugins/SKILL.md) | `npm run plugin:ops -- list \| doctor \| bump \| build \| import \| export --id <id>` |
| **版本与发版** | [`opendesk-edition-release`](.cursor/skills/opendesk-edition-release/SKILL.md) | `npm run version:prepare -- --file <草稿>` |
| **制作桌宠** | [`create-companion-pet`](.cursor/skills/create-companion-pet/SKILL.md) | 通过「桌宠工坊」上传图片或绿幕视频自动抠图注册 |

```powershell
npm run dev                             # 启动桌面开发模式
npm run check && npm run desktop:test   # 运行全量检查与 Rust 单测
npm run plugin:ops -- list              # 查看全部公开插件版本与构建状态
```

---

## 文档导航

- **协作与架构**：[AGENTS.md](AGENTS.md) · [工程原则](docs/principles.md) · [架构与边界](docs/architecture.md) · [数据与资源规范](docs/data-and-resources.md) · [AI Rules & Skills](.cursor/)
- **模块与生态**：[添加模块](docs/adding-a-module.md) · [模块包契约](docs/module-packages.md) · [DeepSeek Harness](docs/deepseek-harness.md) · [虚拟伙伴](docs/virtual-partner.md) · [桌宠资源](docs/companion-assets.md) · [通用 AI](docs/shared-ai.md)
- **版本与发布**：[下载索引](docs/downloads.md) · [版本维护](docs/versioning.md) · [发布手册](docs/releasing.md) · [验证记录](docs/verification.md) · [B站介绍视频分镜](docs/bilibili-intro-guide.md)

## 许可与合规说明

- **本仓库许可**
  - 源码基于 [MIT License](LICENSE) 开源。
  - 内置人物立绘、动图与演示画面仅供本项目演示与个人本地使用，未经授权不得单独商业再分发。
- **第三方集成与合规声明**
  - `deepseek-harness` 页签仅为第三方本地启动、反向代理与 MCP 桥接封装，**非 DeepSeek AI 官方出品或背书**。
  - 包体内未打包或再分发 DSH 源码及二进制；上游 [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) 与衍生仓 [utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic) 均保留原始 MIT 版权声明。
  - 接入 B 站、AcFun 或外部 AI 服务时，请自觉遵守目标平台服务条款与频率限制。

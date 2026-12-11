# MokuDesk

[![Check](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 **AI 时代** 的本地化、版本化 Windows 桌面工作台框架（**Tauri 2 + Vue 3 / TypeScript + Python Worker**）。宿主聚焦桌面视口、光场风格、通用 AI 密钥与代理托管、透明桌面宠物及 `.ndpkg` 生命周期；所有业务能力作为独立版本化插件按需插拔。

> 当前版本：**`v1.2.0`** · [更新日志](CHANGELOG.md) · [下载索引](docs/downloads.md) · [B站完整介绍脚本](docs/bilibili-intro-guide.md) · [文档导航](#文档导航)

---

## 为什么是 MokuDesk？

- **AI 时代的本地桌面中枢**：告别散落的几十个网页标签、终端 Agent 与到处明文粘贴的 API Key——通用 AI 连接与 HTTP/SOCKS5 代理经 Windows DPAPI 一次加密托管，全插件共享。
- **独立版本化 `.ndpkg` 热插拔**：每个业务页签自带隔离运行环境与数据目录，支持本地扫描一键更新、多版本共存切换、SHA-256 校验与损坏拒绝覆盖。
- **统一 UE5 光场美学 × 开发者自由度**：宿主共享唯一 WebGL2 实时光场与纯 CSS `lumen-kit.css`，插件开发者可自由选择「融入主框架」「完全独立外壳」或「混合双模式（含独立窗口）」。
- **脚本 + Skill 双驱动**：插件建工程、体检、升版、打包、导入、导出全部沉淀为参数化 CLI（`plugin:ops`）并外包标准 Skill——AI Agent 可自动编排，脱离 AI 也能手动复现。

---

## 演示

![MokuDesk v1.2.0 UE5 虚幻炫光工作台：3D 阿沐 · 动态图形 · 深度磨砂 · DSH 源码编译与 MCP · 虚拟伙伴自主行为 · 自动更新](docs/media/mokudesk-demo.gif)

> 📺 [高清演示视频 (`docs/media/mokudesk-demo.mp4`)](docs/media/mokudesk-demo.mp4) · [本机录制脚本](scripts/record-demo.ps1)

<table>
  <tr>
    <td width="25%"><img src="docs/media/ui-styles.png" alt="UE5 虚幻炫光与 3D 透明桌宠" /><br/><sub><b>UE5 虚幻炫光</b>：深度磨砂 · 5 款 3D/4D 动态图形 · 纯净背景</sub></td>
    <td width="25%"><img src="docs/media/dsh-mcp.png" alt="DSH 源码编译、风格切换与 MCP 跨页签互联" /><br/><sub><b>DSH × MCP</b>：源码编译 · 双模式风格 · 独立窗口 · 分级审批</sub></td>
    <td width="25%"><img src="docs/media/companions-live.png" alt="桌面透明悬浮宠物与 25%-100% 透明度滑块" /><br/><sub><b>3D 透明桌宠</b>：桌面置顶穿透 · 25%–100% 透明度滑块 · 工坊注册</sub></td>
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

- **UE5 虚幻炫光工作台**：无边框实时 WebGL2 光场着色器 + 可叠加 **深度磨砂玻璃** + **5 款实时 3D/4D 动态图形**（星轨星盘 / 莫比乌斯结 / 极光音律 / 星云漩涡 / 四维超立方），有角色时自动像素避让至左上/右上角，「纯净背景」一键全屏展示。
- **3D 透明桌宠「星月 阿沐」& 桌宠工坊（`companion-studio`）**：内置 3D 质感用电脑 / 吃饭循环动图、像素级点击穿透与 **`25%–100%` 连续拖动透明度滑块**；「桌宠工坊」支持单图/视频自动绿幕抠图去溢色并一键注册自定义桌宠。
- **DeepSeek Harness（`deepseek-harness`）**：支持 npm 预编译包或直连 **本地源码仓**（`pnpm install` / `build:artifacts` / `dev:web` 热开发）；支持 **跟随主框架动态光场 / 独立配色 / DSH 原生** 实时无刷新切换与 **独立窗口运行**（退出 MokuDesk 继续工作，自带悬浮风格切换钮）；零配置自动注入 **MokuDesk 跨页签 MCP 桥接**（只读 / 导航 / 写操作逐次原生审批）[详情](docs/deepseek-harness.md)。
  - 官方上游：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) · 增强源码仓：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic)
- **虚拟伙伴（`virtual-partner`）**：全本地 SQLite **三层记忆体**（核心人设 / 语义事实 / 情景时间线）+ **自主心跳行为引擎**——定时逛 B 站（热门/推荐/专栏，支持自动点赞收藏与评论公开可见回读核验）、B 站消息多层防诱导合规回复、逛 AcFun（送香蕉/评论/动态）并主动整理小册子来找你分享 [详情](docs/virtual-partner.md)。

---

## 插件架构规范与开发方式

MokuDesk 明确区分**内部原生插件**与**外部 Web App 嵌入插件**，并支持 3 种外观契约自由选择（详阅 [添加模块](docs/adding-a-module.md)）：

| 维度 | 内部插件（`hostApi: 1`） | 外部应用嵌入（`hostApi: 2`, `webApp: true`） |
|---|---|---|
| 目录与通信 | `apps/features/<snake>/`，Vue 前端 + Python Worker stdio RPC | `plugins/<id>/integrations/opendesk/`，本地回环 HTTP/WS 代理 + 可选 `standalone` 独立窗口交接 |
| 外观契约（`--style`） | `host`（推荐：`backdrop: 'transparent'` 透出宿主 WebGL2 光场 + `lumen-kit.css` 流光按钮与磨砂卡） / `standalone`（实底外壳） | 支持 `hybrid` 混合模式：通过 `bridge.host.appearance` 实时同步主题与透底，或切换独立/原生风格 |
| 数据与安全 | 严格隔离在 `OPENDESK_MODULE_DATA_DIR`，密钥走 DPAPI，短 RPC `< 8s` / `< 64 KiB` | 回环 `127.0.0.1` + 精确 `Host` 校验 + 服务端换票（令牌不进浏览器 URL） |

---

## 常用命令与标准化 Skills

全部核心操作均已封装为确定性参数化脚本（脱离 AI 亦可直接执行），配套 Cursor Skills 位于 `.cursor/skills/`：

```powershell
npm run dev                                                            # 桌面开发模式
npm run check && npm run desktop:test                                  # 全量检查与 Rust 单测
npm run plugin:new -- my-tool "我的工具" --style host --type internal    # 5 分钟生成插件脚手架（支持 standalone/hybrid、external）
npm run plugin:ops -- list                                             # 查看全部公开插件与构建状态
npm run plugin:ops -- doctor --id <id>                                 # 校验插件契约、SDK 与架构边界
npm run plugin:ops -- bump --id <id> --type patch                      # 安全升版（不覆盖已有摘要）
npm run plugin:ops -- build --id <id>                                  # 隔离构建 .ndpkg 包体
npm run plugin:ops -- import --id <id>                                 # 投递到本机收件箱触发一键安装
npm run plugin:ops -- export --id <id> --out <dir>                     # 导出含 SHA-256 与说明的可分享目录
npm run plugin:ops -- stage --target app                               # 暂存干净正式 Release（亦支持 --target module --id <id>）
```

- **配套 AI Skills**：[`create-opendesk-plugin`](.cursor/skills/create-opendesk-plugin/SKILL.md)（新建内部/外部插件） · [`manage-mokudesk-plugins`](.cursor/skills/manage-mokudesk-plugins/SKILL.md)（管理/导入/导出/打包） · [`opendesk-edition-release`](.cursor/skills/opendesk-edition-release/SKILL.md)（版本与发版） · [`create-companion-pet`](.cursor/skills/create-companion-pet/SKILL.md)（透明桌宠制作）

---

## 文档导航

- **协作与架构**：[AGENTS.md](AGENTS.md) · [工程原则](docs/principles.md) · [架构与边界](docs/architecture.md) · [数据与资源规范](docs/data-and-resources.md) · [AI Rules & Skills](.cursor/)
- **模块与生态**：[添加模块](docs/adding-a-module.md) · [模块包契约](docs/module-packages.md) · [DeepSeek Harness](docs/deepseek-harness.md) · [虚拟伙伴](docs/virtual-partner.md) · [桌宠资源](docs/companion-assets.md) · [通用 AI](docs/shared-ai.md)
- **版本、发布与视频**：[下载索引](docs/downloads.md) · [版本维护](docs/versioning.md) · [发布手册](docs/releasing.md) · [验证记录](docs/verification.md) · [B站介绍视频分镜](docs/bilibili-intro-guide.md)

## 许可与合规说明

- 本仓库源码基于 [MIT License](LICENSE) 开源；内置人物立绘/动图与演示画面仅供本项目演示与个人本地使用，未经授权不得单独提取作商业再分发。
- 涉及第三方平台接口的独立模块（如 B 站 / AcFun 等）仅供个人学习与本地辅助，请自觉遵守目标平台服务条款与频率限制。

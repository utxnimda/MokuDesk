# MokuDesk

[![Check](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

面向 **AI 时代** 的本地化、版本化 Windows 桌面工作台框架（Tauri 2 + Vue 3 + Python Worker）。

- 宿主负责桌面视口、光场风格、通用 AI 密钥与代理托管、透明桌面宠物及 `.ndpkg` 生命周期。
- 所有业务能力均作为独立版本化插件按需插拔，不绑死主程序。

> 当前版本：**`v1.9.3`** · [更新日志](CHANGELOG.md) · [下载索引](docs/downloads.md) · [文档导航](#文档导航)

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
    <td width="20%"><img src="docs/media/mobile-remote.png" alt="跨平台手机远程控制" /><br/><sub><b>手机远程控制 (v1.9)</b><br/>iOS / Android 一键扫码 · AI 留电脑</sub></td>
    <td width="20%"><img src="docs/media/ui-styles.png" alt="UE5 虚幻炫光工作台" /><br/><sub><b>UE5 虚幻炫光</b><br/>曜石暗夜 / 樱月星光 · 5 款动态图形</sub></td>
    <td width="20%"><img src="docs/media/companions-live.png" alt="3D 透明桌宠" /><br/><sub><b>3D 透明桌宠</b><br/>桌面置顶穿透 · 25%–100% 滑块</sub></td>
    <td width="20%"><img src="docs/media/dsh-mcp.png" alt="DSH 与 MCP 互联" /><br/><sub><b>DSH × MCP</b><br/>源码编译 · 独立窗口 · 分级审批</sub></td>
    <td width="20%"><img src="docs/media/package-updates.png" alt="版本化插件管理" /><br/><sub><b>版本化插件</b><br/>扫描安装 · 多版本共存与溯源</sub></td>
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

宿主已安装但插件投递中断时，保留原工程和构建产物，解决冲突后在原仓库执行 `.\scripts\quick-install.ps1 -Profile minimal -Resume`（档位须与上次相同）。脚本离线核验安装位置和整批包，只补缺项。导入和启用仍需在应用内确认。详见[快速安装与重试](docs/releasing.md#quick-resume)。

| 发行档位 | 包含范围 | 构建命令 |
|---|---|---|
| **`minimal`** | 宿主 + 3D 桌宠 + `virtual-partner` + `companion-studio` | `npm run build:edition:minimal` |
| **`minimal-dsh`** | `minimal` 全部 + `deepseek-harness` | `npm run build:edition:minimal-dsh` |
| **`full`** | 全部公开白名单模块（含 `ue-launcher` 等） | `npm run build:edition:full` |

---

## 核心模块与特性

- **跨平台手机远程访问（iOS / Android PWA · v1.9+）**
  - 默认关闭零端口监听；支持 **一键 Cloudflare 出站隧道**（同 T3 原理，免 VPN/账号/命令）、**局域网直连** 与 **Tailscale HTTPS** 三模式。
  - 120 秒一次性扫码配对、按插件显式白名单开放（首批支持虚拟伙伴、T3 Code、DeepSeek Harness），AI 密钥、本地代理与数据全部保留在桌面电脑。
- **UE5 虚幻炫光工作台**（[架构](docs/architecture.md) · [通用 AI](docs/shared-ai.md)）
  - WebGL2 实时光场、深度磨砂玻璃、5 款配色与 5 款 3D/4D 动态图形（含一键纯净背景）。
- **3D 透明桌宠 & 桌宠工坊**（`companion-studio` · [桌宠说明](docs/companion-assets.md)）
  - 内置 3D 阿沐（用电脑 / 吃饭）、透明穿透与 `25%–100%` 滑块；工坊支持单图或视频自动抠图注册。
  - 宿主 1.3.1 优化阿沐的线条和常驻循环。工坊 0.5.1 支持 4096×4096 透明动图母版，可同时生成尺寸适配桌面的播放版，保留 256 / 384 / 512 / 768 像素画布。
- **游戏资源库**（`game-assets` · [使用说明](docs/game-assets.md)）
  - 浏览和索引本地游戏资源，预览模型、材质与贴图。选中角色即可查看关联动作，点击切换 FBX、Unity `.anim` 或 ActorX PSA。UE 工程的原始骨骼网格体需要先在编辑器中[导出预览](docs/game-assets-unreal.md)。
- **T3 Code**（`t3-code` · [使用与源码编译](docs/t3-code.md)）
  - 统一编排本机 Claude Code / Codex / OpenCode / Cursor / Antigravity 等 Coding Agents；支持本地 Fork 源码仓一键编译与热开发、双模式光场融合、独立顶层窗口运行及跨页签 MCP 桥接。
  - 上游（MIT）：[pingdotgg/t3code](https://github.com/pingdotgg/t3code) · 推荐 Fork 仓：[utxnimda/t3code](https://github.com/utxnimda/t3code)
- **DeepSeek Harness**（`deepseek-harness` · [使用与源码编译](docs/deepseek-harness.md)）
  - 支持预编译包或本地源码仓编译、风格切换、独立窗口运行与跨页签 MCP 分级审批。
  - 上游（MIT）：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) · 衍生仓：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic)
- **虚拟伙伴**（`virtual-partner` · [使用说明](docs/virtual-partner.md)）
  - 本地三层记忆体 + 自主逛 B 站 / AcFun + 动态分栏（网格视图）查看互动反馈。
  - 宿主 1.4.0 与虚拟伙伴 1.11.0 可在「设置 → 宠物陪伴」开启智能陪伴。点桌宠头像可就地输入和回复，悬停可互动、查看外出进度或追问见闻。独立小窗保留完整对话与见闻，关闭伙伴页签后仍按原有行为配置运行。
  - 宿主 1.5.0 与虚拟伙伴 1.12.1 在对话和见闻中显示媒体卡片。可点击封面在小窗播放 B 站视频，或打开 AcFun 视频和文章的原页。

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

| 行为场景 | Skill 名 | 手动方式 |
|---|---|---|
| **新建插件** | [`create-opendesk-plugin`](.cursor/skills/create-opendesk-plugin/SKILL.md) | `npm run plugin:new -- <id> "<名称>"` |
| **管理与打包** | [`manage-mokudesk-plugins`](.cursor/skills/manage-mokudesk-plugins/SKILL.md) | `npm run plugin:ops -- <动作> --id <id>` |
| **版本与发版** | [`opendesk-edition-release`](.cursor/skills/opendesk-edition-release/SKILL.md) | `npm run version:prepare -- --file <草稿>` |
| **制作桌宠** | [`create-companion-pet`](.cursor/skills/create-companion-pet/SKILL.md) | 在「桌宠工坊」页签上传图片或绿幕视频一键注册 |

> `plugin:new` 支持 `--style host|standalone|hybrid` 与 `--type internal|external`；`plugin:ops` 支持 `list / doctor / bump / build / import / export / stage`。

```powershell
npm run dev                             # 启动桌面开发模式
npm run check && npm run desktop:test   # 运行全量检查与 Rust 单测
npm run plugin:ops -- list              # 查看全部公开插件版本与构建状态
```

---

## 文档导航

- **使用与下载**：[下载索引](docs/downloads.md) · [通用 AI 连接](docs/shared-ai.md) · [DeepSeek Harness](docs/deepseek-harness.md) · [T3 Code](docs/t3-code.md) · [虚拟伙伴](docs/virtual-partner.md) · [桌宠资源](docs/companion-assets.md)
- **开发与架构**：[添加模块](docs/adding-a-module.md) · [架构与边界](docs/architecture.md) · [模块包契约](docs/module-packages.md) · [数据与资源规范](docs/data-and-resources.md) · [工程原则](docs/principles.md)
- **协作入口**：[AGENTS.md](AGENTS.md) · [AI Rules & Skills](.cursor/)

## 许可与合规说明

- **本仓库许可**
  - 源码基于 [MIT License](LICENSE) 开源。
  - 内置人物立绘、动图与演示画面仅供本项目演示与个人本地使用，未经授权不得单独商业再分发。
- **第三方集成与合规声明**
  - `deepseek-harness` 页签仅为第三方本地启动、反向代理与 MCP 桥接封装，**非 DeepSeek AI 官方出品或背书**。
  - `t3-code` 页签仅为第三方本地启动、反向代理、样式融合与 MCP 桥接封装，**非 T3 Tools Inc 官方出品或背书**；包体内未打包或再分发 T3 Code 源码及二进制，上游 [pingdotgg/t3code](https://github.com/pingdotgg/t3code) 保留原始 MIT 版权声明。
  - 包体内未打包或再分发 DSH 源码及二进制；上游 [deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) 与衍生仓 [utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic) 均保留原始 MIT 版权声明。
  - 接入 B 站、AcFun 或外部 AI 服务时，请自觉遵守目标平台服务条款与频率限制。

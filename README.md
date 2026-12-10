# MokuDesk

[![Check](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-pink.svg)](LICENSE)

面向 Windows 的本地化、版本化桌面工具台框架（**Tauri 2 + Vue 3 / TypeScript + Python Worker**）。宿主只负责窗口、主题、通用 AI、透明桌面宠物与 `.ndpkg` 生命周期，业务能力作为独立版本化模块按需插拔。

> 当前版本：**`v1.0.0`** · [更新日志](CHANGELOG.md) · [下载索引](docs/downloads.md) · [文档导航](#文档导航)

---

## 演示

![MokuDesk v1.0.0 二次元樱花风格演示：4 大内置页签 · DSH 源码编译与 MCP 互联 · 透明桌宠 · 自动扫描更新](docs/media/mokudesk-demo.gif)

> 📺 [4K 演示视频 (`docs/media/mokudesk-demo.mp4`)](docs/media/mokudesk-demo.mp4) · [本机录制脚本](scripts/record-demo.ps1)

<table>
  <tr>
    <td width="25%"><img src="docs/media/ui-styles.png" alt="MokuDesk 独立工作台框架" /><br/><sub><b>UE5 虚幻炫光</b>：5 款配色 · 插件同步</sub></td>
    <td width="25%"><img src="docs/media/dsh-mcp.png" alt="DSH 源码编译与 MCP 跨页签互联" /><br/><sub><b>DSH 集成</b>：源码编译 & MCP 互联</sub></td>
    <td width="25%"><img src="docs/media/companions-live.png" alt="透明桌面宠物与动态注册" /><br/><sub><b>透明桌宠</b>：星月 阿沐 + 工坊动态注册</sub></td>
    <td width="25%"><img src="docs/media/package-updates.png" alt="本地功能包自动扫描与切换" /><br/><sub><b>版本更新</b>：本地扫描一键切换</sub></td>
  </tr>
</table>

---

## 快速安装（Windows x64）

环境需求：Git、Node.js `>= 22.12`（运行 DSH 需 `>= 24.9`）、Python `>= 3.11`（构建安装包需 Rust + Windows SDK）。

```powershell
# 一键克隆、初始化、构建并安装「独立最小版」
irm https://raw.githubusercontent.com/utxnimda/MokuDesk/main/scripts/quick-install.ps1 | iex
```

按发行档位选择（克隆后执行 `.\scripts\quick-install.ps1 -Profile <档位> -Mode install|dev`）：

| 档位 | 包含模块 | 构建命令 |
|---|---|---|
| **`minimal`** | 宿主框架 + 透明桌宠 + `virtual-partner` + `companion-studio` | `npm run build:edition:minimal` |
| **`minimal-dsh`** | `minimal` 全部 + `deepseek-harness`（DSH 协同与 MCP 互联） | `npm run build:edition:minimal-dsh` |
| **`full`** | 全部公开白名单模块 | `npm run build:edition:full` |

---

## 核心特性

- **轻薄三层架构**：Vue/TS 负责界面、Rust/Tauri 负责窗口与包体权威、Python Worker 负责业务与 AI；通用 AI 密钥经 Windows DPAPI 加密托管。
- **双 UE5 实时着色器风格 + 5 款配色主题**：提供 **UE5 虚幻炫光（`lumen`）** 与 **UE5 分形深潜（`fractal`，内置曼德盒 3D / 门格海绵 / 阿波罗 3D / 曼德博 / 朱利亚 / 牛顿晶体 6 种可切换无限嵌套函数）** 两套无边框晶透毛玻璃风格，配 **星月 阿沐 AI 工作实景动画** 与 5 款全联动配色（海盐极光 / 樱月星光 / 晴空晶白 / 曜石暗夜 / 跟随系统），实时同步至全部功能插件与桌面宠物。
- **DeepSeek Harness（DSH）深度集成**：支持一键安装 `@deepseek-ai/dsh` 或接入本地源码仓（`pnpm install` / `build:artifacts` / `dev:web` 热开发），托管隔离模式零配置自动注入 **MokuDesk 跨页签 MCP 桥接**（[官方文档](docs/deepseek-harness.md)）。
  - 上游仓库：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) · 配套增强源码仓：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic)
- **透明桌宠 & 版本化 `.ndpkg` 插件**：内置透明「星月 阿沐」（待机 / 挥手 / 电脑前 AI 工作）+ `companion-studio` 单图/视频动态注册桌宠；本地目录自动扫描更新、SHA-256 校验、多版本共存与一键切换。

---

## 常用命令

```powershell
npm run dev                              # 桌面开发模式
npm run check                            # 类型、架构边界、前端与后端全量检查
npm run desktop:test                     # Rust 宿主单元测试
npm run build                            # 构建宿主 NSIS 安装器与便携目录
npm run plugin:new -- my-id "名称"        # 5 分钟新建自定义 .ndpkg 插件脚手架
npm run build:module -- deepseek-harness # 独立构建指定模块 .ndpkg（支持 virtual-partner 等）
```

---

## 文档导航

- **协作与架构**：[AGENTS.md](AGENTS.md) · [工程原则](docs/principles.md) · [架构与边界](docs/architecture.md) · [数据与资源规范](docs/data-and-resources.md) · [AI Rules & Skills](.cursor/)
- **模块与生态**：[DeepSeek Harness 集成与源码编译](docs/deepseek-harness.md) · [添加模块](docs/adding-a-module.md) · [模块包契约](docs/module-packages.md) · [桌宠资源](docs/companion-assets.md) · [虚拟伙伴](docs/virtual-partner.md) · [通用 AI](docs/shared-ai.md)
- **版本与发布**：[版本维护](docs/versioning.md) · [发布手册](docs/releasing.md) · [验证记录](docs/verification.md)

## 许可与合规说明

- 本仓库源码基于 [MIT License](LICENSE) 开源；内置人物立绘/动图与演示画面仅供本项目演示与个人本地使用，未经授权不得单独提取作商业再分发。
- 涉及第三方平台接口的独立模块（如 B 站 / AcFun / 豆瓣 / TMDB / Wikipedia）仅供个人学习与本地辅助，请自觉遵守目标平台服务条款与频率限制。

# MokuDesk

[![Check](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/utxnimda/MokuDesk/actions/workflows/check.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-pink.svg)](LICENSE)

面向 Windows 的本地化、版本化桌面工具台框架（**Tauri 2 + Vue 3 / TypeScript + Python Worker**）。宿主只负责窗口、主题、通用 AI、透明桌面宠物与 `.ndpkg` 生命周期，业务能力作为独立版本化模块按需插拔。

> 当前版本：**`v1.0.0`** · [更新日志](CHANGELOG.md) · [下载索引](docs/downloads.md) · [文档导航](#文档导航)

---

## 演示

![MokuDesk v1.0.0 二次元樱花风格演示：4 大内置页签 · 透明桌宠 · 本地模块自动扫描更新](docs/media/mokudesk-demo.gif)

> 📺 [4K 演示视频 (`docs/media/mokudesk-demo.mp4`)](docs/media/mokudesk-demo.mp4) · [本机录制脚本](scripts/record-demo.ps1)

<table>
  <tr>
    <td width="33%"><img src="docs/media/ui-styles.png" alt="MokuDesk 独立工作台框架" /><br/><sub><b>独立框架</b>：9 风格 × 8 配色实时预览</sub></td>
    <td width="33%"><img src="docs/media/companions-live.png" alt="透明桌面宠物与动态注册" /><br/><sub><b>透明桌宠</b>：内置阿沐 + 桌宠工坊动态注册</sub></td>
    <td width="33%"><img src="docs/media/package-updates.png" alt="本地功能包自动扫描与切换" /><br/><sub><b>版本更新</b>：本地扫描、一键安装与切换</sub></td>
  </tr>
</table>

---

## 快速安装（Windows x64）

环境需求：Git、Node.js `>= 22.12`、Python `>= 3.11`（构建安装包需 Rust + Windows SDK）。

```powershell
# 一键克隆、初始化、构建并安装「独立最小版」
irm https://raw.githubusercontent.com/utxnimda/MokuDesk/main/scripts/quick-install.ps1 | iex
```

按发行档位选择（克隆后执行 `.\scripts\quick-install.ps1 -Profile <档位> -Mode install|dev`）：

| 档位 | 包含模块 | 构建命令 |
|---|---|---|
| **`minimal`** | 宿主框架 + 透明桌宠 + `virtual-partner` + `companion-studio` | `npm run build:edition:minimal` |
| **`minimal-dsh`** | `minimal` 全部 + `deepseek-harness`（DSH 协同） | `npm run build:edition:minimal-dsh` |
| **`full`** | 全部公开白名单模块 | `npm run build:edition:full` |

---

## 核心特性

- **轻薄三层架构**：Vue/TS 负责界面、Rust/Tauri 负责窗口与包体权威、Python Worker 负责业务与 AI；通用 AI 密钥经 Windows DPAPI 加密托管。
- **9 风格 × 8 配色**：支持二次元、薄荷奶油、星图远征、深海透明、Codex、Cursor 等 9 套布局，实时预览并同步到页签包。
- **透明桌宠 & 桌宠工坊**：内置透明「阿沐」（骑行 / 托腮思考），`companion-studio` 支持单图 / 视频生成透明循环 APNG 并三窗口动态注册，无需重编译宿主。
- **版本化 `.ndpkg` 插件**：每个页签自带前端与冻结 Worker；本地目录自动扫描更新、SHA-256 校验、多版本共存与一键切换，支持 `virtual-partner`、`deepseek-harness`、`program-index`、`ue-launcher` 等独立模块。

---

## 常用命令

```powershell
npm run dev                         # 桌面开发模式
npm run check                       # 类型、架构边界、前端与后端全量检查
npm run desktop:test                # Rust 宿主单元测试
npm run build                       # 构建宿主 NSIS 安装器与便携目录
npm run plugin:new -- my-id "名称"   # 5 分钟新建自定义 .ndpkg 插件脚手架
npm run build:module -- <id>        # 独立构建指定模块 .ndpkg
```

---

## 文档导航

- **协作与架构**：[AGENTS.md](AGENTS.md) · [工程原则](docs/principles.md) · [架构与边界](docs/architecture.md) · [数据与资源规范](docs/data-and-resources.md) · [AI Rules & Skills](.cursor/)
- **模块与功能**：[添加模块](docs/adding-a-module.md) · [模块包契约](docs/module-packages.md) · [桌宠资源说明](docs/companion-assets.md) · [虚拟伙伴](docs/virtual-partner.md) · [DSH](docs/deepseek-harness.md) · [通用 AI](docs/shared-ai.md)
- **版本与发布**：[版本维护](docs/versioning.md) · [发布手册](docs/releasing.md) · [验证记录](docs/verification.md)

## 许可与合规说明

- 本仓库源码基于 [MIT License](LICENSE) 开源；内置人物立绘/动图与演示画面仅供本项目演示与个人本地使用，未经授权不得单独提取作商业再分发。
- 涉及第三方平台接口的独立模块（如 B 站 / AcFun / 豆瓣 / TMDB / Wikipedia）仅供个人学习与本地辅助，请自觉遵守目标平台服务条款与频率限制。

# App 与页签下载

最新 Windows x64 宿主为 **[MokuDesk v1.0.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.0.0)**。安装器与便携包均不随附业务页签；需要的独立模块包可下载对应 `.ndpkg` 后在「功能管理 → 导入 .ndpkg」导入，或放入 `%AppData%\net.nimda.opendesk\module-packages\inbox\` 触发自动扫描一键安装。

## App

| 版本 | Windows x64 下载 | 随附页签 |
|---|---|---|
| [MokuDesk 1.0.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.0.0) | [安装器](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_x64-setup.exe) · [便携包](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_windows-x64_portable.zip) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/SHA256SUMS.txt) | 无（内置透明桌宠「阿沐」+ 动态自定义桌宠注册） |

## 独立模块包

| 模块 | 说明 | 构建命令 |
|---|---|---|
| `virtual-partner`（虚拟伙伴） | 三层统一记忆体、共享 AI 连接、自主外出心跳与 B 站 / AcFun 互动 | `npm run build:module -- virtual-partner` |
| `companion-studio`（桌宠工坊） | 单图 / 参考视频生成透明循环 APNG 并一键动态注册桌宠 | `npm run build:module -- companion-studio` |
| `deepseek-harness`（DeepSeek Harness） | `hostApi: 2` Web App 承载原生 `dsh web` 与跨页签协同 | `npm run build:module -- deepseek-harness` |
| `program-index`（程序索引） | 本地程序与便携工具索引检索 | `npm run build:module -- program-index` |
| `ue-launcher`（UE 启动器） | 标准通用 Unreal Engine 工程发现、启动与 `BuildCookRun` 打包 | `npm run build:module -- ue-launcher` |
| `nimda-workspace`（作品管理器） | 独立作品目录与章节资料管理页签 | `npm run build:module -- nimda-workspace` |

> 也可直接使用 `npm run build:edition:minimal` / `minimal-dsh` / `full` 或 [`scripts/quick-install.ps1`](../scripts/quick-install.ps1) 按档位一键构建和安装。

## 维护方式

App 标签使用 `v<版本>`；独立模块标签使用 `modules/<模块ID>/v<版本>`。所有正式附件均从隔离暂存目录 `dist/releases/` 上传并附 `SHA256SUMS.txt`。详见[发布手册](releasing.md)与[验证记录](verification.md)。

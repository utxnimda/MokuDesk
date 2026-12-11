# App 与页签下载

最新 Windows x64 宿主为 **[MokuDesk v1.2.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.2.0)**（`2026-12-11`，干净提交 `1f94fef7c10888e1b229b17294cdd768c13f4e0c`）。安装器与便携包均不随附业务页签；[桌宠工坊 0.3.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fcompanion-studio%2Fv0.3.0)、[虚拟伙伴 1.9.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fvirtual-partner%2Fv1.9.0)、[DeepSeek Harness 0.6.1](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.6.1) 与 [UE 启动器 0.2.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fue-launcher%2Fv0.2.0) 同期独立发布，5 个 Release 共 21 个远端附件已重新下载并逐项核对字节大小与 SHA-256。

## App

| 版本 | Windows x64 下载 | 随附页签 |
|---|---|---|
| [MokuDesk 1.2.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.2.0) | [安装器](https://github.com/utxnimda/MokuDesk/releases/download/v1.2.0/MokuDesk_1.2.0_x64-setup.exe) · [便携包](https://github.com/utxnimda/MokuDesk/releases/download/v1.2.0/MokuDesk_1.2.0_windows-x64_portable.zip) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/v1.2.0/SHA256SUMS.txt) | 无（内置 3D 透明桌宠「星月 阿沐」+ 5 款动态图形 + 深度磨砂玻璃） |
| [MokuDesk 1.0.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.0.0) | [安装器](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_x64-setup.exe) · [便携包](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_windows-x64_portable.zip) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/SHA256SUMS.txt) | 无（历史基线） |

- `MokuDesk_1.2.0_x64-setup.exe`（`33,576,932 bytes`）：SHA-256 `f9335ab2551d34eb29c6b59b5e84983e9c7f4cab487294f25c0c56eb6a7956d0`
- `MokuDesk_1.2.0_windows-x64_portable.zip`（`37,276,494 bytes`）：SHA-256 `c746cac9643720310df6f67e2a695765dc55de5299d678018fe6f0b1c4a0c42b`

## 正式独立页签包

### virtual-partner / 虚拟伙伴

| 版本 | 独立下载 | 契约 |
|---|---|---|
| [1.9.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fvirtual-partner%2Fv1.9.0) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fvirtual-partner%2Fv1.9.0/virtual-partner-1.9.0.ndpkg) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fvirtual-partner%2Fv1.9.0/SHA256SUMS.txt) | Windows x64、`hostApi: 1`、`dataSchema: 2` |

- `virtual-partner-1.9.0.ndpkg`（`11,106,794 bytes`）：SHA-256 `7468b8e96ecaa98e626e94fc9398d83d45c4c492aa9d2c4ef1b92109a98e3e89`。[使用说明](virtual-partner.md)

### companion-studio / 桌宠工坊

| 版本 | 独立下载 | 契约 |
|---|---|---|
| [0.3.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fcompanion-studio%2Fv0.3.0) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fcompanion-studio%2Fv0.3.0/companion-studio-0.3.0.ndpkg) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fcompanion-studio%2Fv0.3.0/SHA256SUMS.txt) | Windows x64、`hostApi: 1`、`dataSchema: 1` |

- `companion-studio-0.3.0.ndpkg`（`16,131,699 bytes`）：SHA-256 `2f913e5aa146fafbc1c742007c561914639a2505f7d3964fe96525408482d39d`。[宠物资源说明](companion-assets.md)

### deepseek-harness / DeepSeek Harness

| 版本 | 独立下载 | 契约 |
|---|---|---|
| [0.6.1](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.6.1) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fdeepseek-harness%2Fv0.6.1/deepseek-harness-0.6.1.ndpkg) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fdeepseek-harness%2Fv0.6.1/SHA256SUMS.txt) | Windows x64、`hostApi: 2`、`webApp: true`、`dataSchema: 1` |

- `deepseek-harness-0.6.1.ndpkg`（`15,093,816 bytes`）：SHA-256 `ed5de1cd92f7d63ca920fb4ce812fb5b48166e0047fb6c6377b97a9720ac9b9e`。[集成与源码编译说明](deepseek-harness.md) · [官方上游](https://github.com/deepseek-ai/deepseek-harness) · [增强源码仓](https://github.com/utxnimda/DeppSeekHarnessMagic)

### ue-launcher / UE 启动器

| 版本 | 独立下载 | 契约 |
|---|---|---|
| [0.2.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fue-launcher%2Fv0.2.0) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fue-launcher%2Fv0.2.0/ue-launcher-0.2.0.ndpkg) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fue-launcher%2Fv0.2.0/SHA256SUMS.txt) | Windows x64、`hostApi: 2`、`webApp: true`、`dataSchema: 1` |

- `ue-launcher-0.2.0.ndpkg`（`9,487,091 bytes`）：SHA-256 `a427db7e2b384702f653c8c098e2505cfabc090a1bbc435a913c176fe8d5f8da`。[使用说明](../plugins/ue-launcher/README.md)

### 其他可按需自建模块

| 模块 | 说明 | 构建命令 |
|---|---|---|
| `nimda-workspace`（作品管理器 `0.4.0`） | 独立作品目录与章节资料管理页签（源码已接入主框架统一风格） | `npm run build:module -- nimda-workspace` |

> 也可直接使用 `npm run build:edition:minimal` / `minimal-dsh` / `full` 或 [`scripts/quick-install.ps1`](../scripts/quick-install.ps1) 按档位一键构建和安装。

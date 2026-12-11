# 下载索引（Windows x64）

最新稳定宿主为 **[MokuDesk v1.2.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.2.0)**（`2026-12-11`）。

- 宿主安装包与便携包默认不随附业务页签，请按需下载下方 `.ndpkg` 插件导入启用。
- 全部 5 个 Release 的 21 个远端附件均已复核字节大小与 SHA-256。

---

## 1. 宿主 App

| 版本 | 下载链接 | 说明 |
|---|---|---|
| **[MokuDesk 1.2.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.2.0)** | [安装器](https://github.com/utxnimda/MokuDesk/releases/download/v1.2.0/MokuDesk_1.2.0_x64-setup.exe) · [便携包](https://github.com/utxnimda/MokuDesk/releases/download/v1.2.0/MokuDesk_1.2.0_windows-x64_portable.zip) · [SHA256](https://github.com/utxnimda/MokuDesk/releases/download/v1.2.0/SHA256SUMS.txt) | 推荐：3D 阿沐、深度磨砂、5 款动态图形与新版 SDK |
| [MokuDesk 1.0.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.0.0) | [安装器](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_x64-setup.exe) · [便携包](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_windows-x64_portable.zip) · [SHA256](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/SHA256SUMS.txt) | 历史基线 |

- `MokuDesk_1.2.0_x64-setup.exe`（`33,576,932 B`）：`f9335ab2551d34eb29c6b59b5e84983e9c7f4cab487294f25c0c56eb6a7956d0`
- `MokuDesk_1.2.0_windows-x64_portable.zip`（`37,276,494 B`）：`c746cac9643720310df6f67e2a695765dc55de5299d678018fe6f0b1c4a0c42b`

---

## 2. 独立 `.ndpkg` 插件包

| 模块 | 最新版本 | 下载链接 | 契约 | 使用说明 |
|---|---|---|---|---|
| **虚拟伙伴** (`virtual-partner`) | [1.9.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fvirtual-partner%2Fv1.9.0) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fvirtual-partner%2Fv1.9.0/virtual-partner-1.9.0.ndpkg) · [SHA256](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fvirtual-partner%2Fv1.9.0/SHA256SUMS.txt) | `hostApi: 1` · `dataSchema: 2` | [虚拟伙伴](virtual-partner.md) |
| **桌宠工坊** (`companion-studio`) | [0.3.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fcompanion-studio%2Fv0.3.0) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fcompanion-studio%2Fv0.3.0/companion-studio-0.3.0.ndpkg) · [SHA256](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fcompanion-studio%2Fv0.3.0/SHA256SUMS.txt) | `hostApi: 1` · `dataSchema: 1` | [桌宠资源](companion-assets.md) |
| **DeepSeek Harness** (`deepseek-harness`) | [0.6.1](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.6.1) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fdeepseek-harness%2Fv0.6.1/deepseek-harness-0.6.1.ndpkg) · [SHA256](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fdeepseek-harness%2Fv0.6.1/SHA256SUMS.txt) | `hostApi: 2` · `webApp: true` | [DSH 说明](deepseek-harness.md) |
| **UE 启动器** (`ue-launcher`) | [0.2.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fue-launcher%2Fv0.2.0) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fue-launcher%2Fv0.2.0/ue-launcher-0.2.0.ndpkg) · [SHA256](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fue-launcher%2Fv0.2.0/SHA256SUMS.txt) | `hostApi: 2` · `webApp: true` | [UE 启动器](../plugins/ue-launcher/README.md) |

### 独立插件包 SHA-256

- `virtual-partner-1.9.0.ndpkg`（`11,106,794 B`）：`7468b8e96ecaa98e626e94fc9398d83d45c4c492aa9d2c4ef1b92109a98e3e89`
- `companion-studio-0.3.0.ndpkg`（`16,131,699 B`）：`2f913e5aa146fafbc1c742007c561914639a2505f7d3964fe96525408482d39d`
- `deepseek-harness-0.6.1.ndpkg`（`15,093,816 B`）：`ed5de1cd92f7d63ca920fb4ce812fb5b48166e0047fb6c6377b97a9720ac9b9e`
- `ue-launcher-0.2.0.ndpkg`（`9,487,091 B`）：`a427db7e2b384702f653c8c098e2505cfabc090a1bbc435a913c176fe8d5f8da`

---

## 3. 本地按需自建

- **作品管理器**（`nimda-workspace` `0.4.0`）：执行 `npm run build:module -- nimda-workspace`。
- **多档位组合打包**：执行 `npm run build:edition:minimal`、`minimal-dsh` 或 `full`。

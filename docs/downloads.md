# App 与页签下载

最新 Windows x64 宿主为 **[MokuDesk v1.0.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.0.0)**（`2026-12-10`，干净提交 `2501046963bec189a950c390836eac67cee8fa8a`）。安装器与便携包均不随附业务页签；[虚拟伙伴 1.7.7](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fvirtual-partner%2Fv1.7.7) 与 [桌宠工坊 0.1.2](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fcompanion-studio%2Fv0.1.2) 同期独立发布，三个 Release 共 13 个远端附件已重新下载并逐项核对大小与 SHA-256。

## App

| 版本 | Windows x64 下载 | 随附页签 |
|---|---|---|
| [MokuDesk 1.0.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.0.0) | [安装器](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_x64-setup.exe) · [便携包](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/MokuDesk_1.0.0_windows-x64_portable.zip) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/v1.0.0/SHA256SUMS.txt) | 无（内置透明桌宠「阿沐」+ 动态自定义桌宠注册） |

- `MokuDesk_1.0.0_x64-setup.exe`（`57,957,916 bytes`）：SHA-256 `e8acbae8a6a30b0cf792974eae76401ddb9588b201fc458bde9821a6a7f04f16`
- `MokuDesk_1.0.0_windows-x64_portable.zip`（`61,056,483 bytes`）：SHA-256 `9cb26cda934214063b8ed4e025bc8997c2d56f9e9562e09ffb2d16e1d1f75efb`

## 正式独立页签包

### virtual-partner / 虚拟伙伴

| 版本 | 独立下载 | 契约 |
|---|---|---|
| [1.7.7](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fvirtual-partner%2Fv1.7.7) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fvirtual-partner%2Fv1.7.7/virtual-partner-1.7.7.ndpkg) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fvirtual-partner%2Fv1.7.7/SHA256SUMS.txt) | Windows x64、`hostApi: 1`、`dataSchema: 2` |

- `virtual-partner-1.7.7.ndpkg`（`11,097,588 bytes`）：SHA-256 `c196215eadc191e8114912dbda415c7a981a3dd2e82b6b75caa5553cd699848d`。[使用说明](virtual-partner.md)

### companion-studio / 桌宠工坊

| 版本 | 独立下载 | 契约 |
|---|---|---|
| [0.1.2](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fcompanion-studio%2Fv0.1.2) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fcompanion-studio%2Fv0.1.2/companion-studio-0.1.2.ndpkg) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fcompanion-studio%2Fv0.1.2/SHA256SUMS.txt) | Windows x64、`hostApi: 1`、`dataSchema: 1` |

- `companion-studio-0.1.2.ndpkg`（`16,122,837 bytes`）：SHA-256 `362b4e7127f01de10d899159e7470af23d5ea7a9671e232d1b75c20a5f0a2ff8`。[宠物资源说明](companion-assets.md)

### deepseek-harness / DeepSeek Harness

| 版本 | 独立下载 | 契约 |
|---|---|---|
| [0.5.3](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.5.3) | [页签包](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fdeepseek-harness%2Fv0.5.3/deepseek-harness-0.5.3.ndpkg) · [校验清单](https://github.com/utxnimda/MokuDesk/releases/download/modules%2Fdeepseek-harness%2Fv0.5.3/SHA256SUMS.txt) | Windows x64、`hostApi: 2`、`webApp: true`、`dataSchema: 1` |

- `deepseek-harness-0.5.3.ndpkg`（`15,071,880 bytes`）：SHA-256 `860b4095acd25b4fdbfa50b6c27166046ebe995e2d8aa2de7cb547b30ceb1dad`。[集成与源码编译说明](deepseek-harness.md) · [官方上游](https://github.com/deepseek-ai/deepseek-harness) · [增强源码仓](https://github.com/utxnimda/DeppSeekHarnessMagic)

### 其他可按需自建模块

| 模块 | 说明 | 构建命令 |
|---|---|---|
| `program-index`（程序索引） | 本地程序与便携工具索引检索 | `npm run build:module -- program-index` |
| `ue-launcher`（UE 启动器） | 标准通用 Unreal Engine 工程发现、启动与 `BuildCookRun` 打包 | `npm run build:module -- ue-launcher` |
| `nimda-workspace`（作品管理器） | 独立作品目录与章节资料管理页签 | `npm run build:module -- nimda-workspace` |

> 也可直接使用 `npm run build:edition:minimal` / `minimal-dsh` / `full` 或 [`scripts/quick-install.ps1`](../scripts/quick-install.ps1) 按档位一键构建和安装。

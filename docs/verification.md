# 验证记录

本文件记录 **MokuDesk** 公开版本的自动化测试、架构边界、打包审计与发布核验结果。

## 2026-12-10 · MokuDesk v1.0.0、虚拟伙伴 1.7.7 与桌宠工坊 0.1.2 首次公开开源发布

- **公开仓库与安全脱敏审计**：
  - 公开仓库 `https://github.com/utxnimda/MokuDesk` 以干净单提交（`2501046963bec189a950c390836eac67cee8fa8a`，GitHub noreply 邮箱）建立，全仓零历史泄漏、零特定内部项目配方（`plugins/ue-launcher` 仅保留标准通用 UE 配方）、零本机用户名或私密路径、零凭据/密钥，并附根目录 MIT `LICENSE`。
  - 应用品牌升级为 **MokuDesk**，换装「阿沐·星月」512px 圆角高清图标与多尺寸 Windows `.ico`（16–256 px），并重录 4K 10 幕全脱敏演示视频（`docs/media/mokudesk-demo.mp4`）。
- **远端 Release 与 SHA-256 逐字节核验**（共 3 个 Release、13 个远端附件全部重新下载核验通过）：
  - [MokuDesk 1.0.0](https://github.com/utxnimda/MokuDesk/releases/tag/v1.0.0)（`latest=true`）：`MokuDesk_1.0.0_x64-setup.exe`（`57,957,916 bytes`，`e8acbae8a6a30b0cf792974eae76401ddb9588b201fc458bde9821a6a7f04f16`）、`MokuDesk_1.0.0_windows-x64_portable.zip`（`61,056,483 bytes`，`9cb26cda934214063b8ed4e025bc8997c2d56f9e9562e09ffb2d16e1d1f75efb`，66 个运行文件全校验）、`app-manifest.json`、`release-manifest.json`、`SHA256SUMS.txt`。
  - [虚拟伙伴 1.7.7](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fvirtual-partner%2Fv1.7.7)（`latest=false`）：`virtual-partner-1.7.7.ndpkg`（`11,097,588 bytes`，`c196215eadc191e8114912dbda415c7a981a3dd2e82b6b75caa5553cd699848d`）及清单校验文件共 4 个附件。
  - [桌宠工坊 0.1.2](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fcompanion-studio%2Fv0.1.2)（`latest=false`）：`companion-studio-0.1.2.ndpkg`（`16,122,837 bytes`，`362b4e7127f01de10d899159e7470af23d5ea7a9671e232d1b75c20a5f0a2ff8`）及清单校验文件共 4 个附件。
  - [DeepSeek Harness 0.5.3](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.5.3)（`latest=false`，来源提交 `bed0dae243134966947fb77514c94115b48cdf42`）：`deepseek-harness-0.5.3.ndpkg`（`15,071,880 bytes`，`860b4095acd25b4fdbfa50b6c27166046ebe995e2d8aa2de7cb547b30ceb1dad`，283 文件含冻结回环代理/独立窗口验收通过）及清单校验文件共 4 个附件。
- **本机自动化测试与安装实测**：
  - `npm run check`、`npm run desktop:test`（Rust 85 项通过，2 项按既有条件忽略）全部通过；本机静默安装 `MokuDesk_1.0.0_x64-setup.exe`（退出码 `0`）并拉起验证 `host.starting (1.0.0)` → `frontend.ready` → `companion.ready`。
- **未验证项**：安装器未进行商业代码签名；未在另一台全新 Windows 机器上做冷机安装实测。

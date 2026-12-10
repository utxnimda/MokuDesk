# 验证记录

本文件记录 **MokuDesk** 公开版本的自动化测试、架构边界、打包审计与发布核验结果。

## 2026-12-10 · MokuDesk v1.0.0 首次公开开源版本

- **安全与脱敏审计**：
  - 全仓清理所有特定内部项目构建配方与私有代号（`plugins/ue-launcher` 仅保留标准通用 UE 配方）、移除个人路径与邮箱痕迹、补充根目录 MIT `LICENSE` 与素材/第三方接口合规说明。
  - 全仓扫描确认零真实 API Key、Token、Cookie、私钥或私密业务数据。
- **产品品牌与图标升级**：
  - 应用名称升级为 **MokuDesk**（`tauri.conf.json`、`App.vue`、托盘、对话框与发行脚本同步更新），并换装「阿沐·星月」512px 圆角高清图标与多尺寸 Windows `.ico`（16–256 px）。
- **本机自动化检查**：
  - `npm run check`（`version:check`、`vue-tsc`、`test:architecture`、前端全部测试、Worker / 虚拟伙伴 / 桌宠工坊 / DSH / UE 启动器测试、版本与档位测试）：待本次干净提交后最终实测记录。
  - `npm run desktop:test`（Rust 宿主单元测试）：待本次干净提交后最终实测记录。
- **未验证项**：安装器未进行商业代码签名；未在其他全新 Windows 机器做冷机安装实测。

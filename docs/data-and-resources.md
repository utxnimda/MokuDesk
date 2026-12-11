# 数据管理与资源规范

本文定义 MokuDesk 的数据根目录解析、目录所有权、持久化规则与打包资源卫生。

---

## 1. 数据根解析优先级（不依赖工作目录）

| 优先级 | 来源 | 典型路径 | 适用场景 |
|---|---|---|---|
| 1 | 环境变量 `OPENDESK_DATA_DIR`（须为绝对路径） | 自定义隔离目录 | 自动化测试 / 多实例隔离 |
| 2 | 可执行文件同级 `opendesk.portable.json` | `<repo>/runtime` | 便携包 / 统一开发工程 |
| 3 | 系统默认应用数据目录 | `%AppData%\net.nimda.opendesk` | 标准 Windows 安装版 |

> 若 `opendesk.portable.json` 损坏则直接拒绝启动，绝不静默回退到默认目录覆盖其他实例数据。

---

## 2. 目录结构与单一拥有者

```text
<data_root>/
├── config/
│   ├── framework/settings.json         # [Rust] 外观、桌宠偏好、自动扫描设置
│   └── ai/
│       ├── settings.json               # [SharedAI] 通用 AI 地址、模型与代理（无明文 Key）
│       └── credentials/                # [DPAPI] 通用 AI 加密凭据
├── companions/
│   └── custom-<id>/                    # [Rust] 动态自定义桌宠（只读回环服务）
├── module-packages/
│   ├── registry.json                   # [Rust] 已安装版本、个人选择与导入回执
│   ├── store/<id>/<version>/<digest>/  # 不可变已验证包目录（启动前复核摘要）
│   ├── imports/<receipt-id>/           # 原始 .ndpkg 与回执保留
│   └── inbox/                          # 本地自动扫描收件箱
├── modules/<module-id>/data/           # [各模块 Worker] 业务数据库、模块 DPAPI 凭据与导出资源
└── logs/framework.jsonl                # 结构化诊断日志（禁止记录密钥与私密正文）
```

---

## 3. 持久化与安全硬规则

- **格式必带版本**
  - JSON 文件必带 `schemaVersion`，SQLite 使用 `PRAGMA user_version` + `application_id`。
  - 遇到未知新版本直接报错并保留原件，绝不静默重置为默认值。
- **原子替换与 SQLite 外键保护**
  - JSON 通过同目录临时文件 + `fsync` + 原子重命名替换。
  - SQLite 3.26+ 原位重建表时须同时开启 `foreign_keys = OFF` 与 `legacy_alter_table = ON`，结束后复核 `foreign_key_check`。
- **代码与数据解耦**
  - `dataSchema` 不兼容直接拒绝激活；停用或切换版本绝不删除 `modules/<id>/data/`。
- **密钥统一走 DPAPI**
  - 所有 API Key、Cookie 与 Token 均经 `WindowsSecretStore` 按模块命名空间加密保存，配置文件仅存引用 ID。

---

## 4. 资源归属与打包卫生

| 资源类型 | 存放位置 | 进 Git | 进安装包 / `.ndpkg` |
|---|---|---|---|
| 宿主前端与内置桌宠（星月阿沐） | `apps/features/companion/assets/` | 是 | 仅被显式引用的运行资源 |
| 模块源码、锁文件与单测 | `apps/features/<folder>/` | 是 | 冻结产物进入 `.ndpkg` |
| 用户自定义桌宠与工坊原片 | `<data_root>/companions/` | 否 | 否 |
| 测试夹具、缓存、临时录制文件 | `.cache/`、`.local/`、`dist/module-fixtures/` | 否 | 严禁混入公开包 |
| 本机运行数据与快捷方式 `.lnk` | `runtime/`、`workspaces/`、`/*.lnk` | 否 | 否 |

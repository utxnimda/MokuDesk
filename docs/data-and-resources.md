# MokuDesk 数据管理与资源管理规范

本文统一梳理 MokuDesk 宿主的运行数据根、持久化格式、密钥隔离、模块数据与桌宠资源边界，供宿主维护者与插件开发者查阅。

## 1. 数据根解析优先级（不依赖进程 cwd）

| 优先级 | 来源 | 典型路径 | 适用场景 |
|---|---|---|---|
| 1 | 环境变量 `OPENDESK_DATA_DIR`（必须为绝对路径） | 自定义测试目录 | `--smoke-test` / `--module-smoke` / 多环境隔离 |
| 2 | 可执行文件同级 `opendesk.portable.json` | `<repo>/runtime` | 统一工程 / 便携运行（相对路径经防逃逸解析） |
| 3 | 系统平台默认应用数据目录 | `%AppData%\net.nimda.opendesk` | 标准 Windows 安装版 |

> 损坏的 `opendesk.portable.json` 会直接拒绝启动，绝不静默回退到默认目录覆盖其他实例数据。

## 2. 应用数据目录结构与单一拥有者

```text
<data_root>/
├── config/
│   ├── framework/
│   │   └── settings.json               # [Rust 唯一拥有] 外观/风格/宠物偏好/包体自动扫描设置 (schemaVersion: 1)
│   └── ai/
│       ├── settings.json               # [SharedAI 拥有] 通用 AI 地址、提供商、模型（不含明文 Key）
│       └── credentials/                # [Windows DPAPI] opendesk.shared-ai 加密凭据
├── companions/
│   └── custom-<id>/                    # [Rust CompanionStore 拥有] 动态自定义桌宠（只读回环 nonce 服务）
│       ├── manifest.json               # schemaVersion: 1, actions, primaryAction
│       ├── still.png                   # <= 4 MiB, PNG 魔数校验
│       ├── idle.png                    # <= 32 MiB, APNG (disposal=1, blend=0)
│       └── <walk|wave|sleep|thinking>.png|.webm
├── module-packages/
│   ├── registry.json                   # [Rust ModuleManager 拥有] 已安装版本、个人选择、dataSchema 记录、导入回执
│   ├── store/<id>/<version>/<digest>/  # 不可变已验证包目录（每次启动前校验文件摘要与反符号链接）
│   ├── imports/<receipt-id>/           # 保留原始 .ndpkg 与 receipt.json（失败包亦保留）
│   └── inbox/                          # 内置本地待装目录（自动扫描提示一键安装）
├── modules/
│   └── <module-id>/
│       └── data/                       # [各模块 worker 拥有] 经 OPENDESK_MODULE_DATA_DIR 传入
│           ├── ...                     # 模块业务库（如 brain.sqlite3 / projects.json）
│           ├── credentials/            # 模块独立 DPAPI 命名空间凭据（禁止明文落盘）
│           └── companion-exports/      # 可选：待宿主 companion_install_from_module 核验导入的桌宠包
└── logs/
    └── framework.jsonl                 # 诊断日志（操作名、关联 ID、耗时、错误类别；禁止记入密钥或私密正文）
```

## 3. 持久化与兼容性规则

1. **格式必须带版本**：JSON 持久化对象带 `schemaVersion`，SQLite 使用 `PRAGMA user_version` + `PRAGMA application_id`。未知的新版本一律报错并保留原文件，绝不静默重置为默认值。
2. **原子写入**：JSON 文件通过同目录临时文件 + `fsync` + `MoveFileExW(REPLACE_EXISTING | WRITE_THROUGH)` 原子替换；SQLite 使用独占锁与事务。
3. **SQLite 原位升级保护外键**：在 SQLite 3.26+ 执行 `CREATE TABLE ..._v2` → `DROP TABLE` → `ALTER TABLE ... RENAME` 原位修改表约束时，**必须同时设置** `PRAGMA foreign_keys = OFF` 与 `PRAGMA legacy_alter_table = ON`（结束后恢复并校验 `PRAGMA foreign_key_check`），防止子表外键被静默改写。
4. **代码与数据解耦**：`dataSchema` 不兼容时直接拒绝激活，不自动降级或删改用户数据；禁用或卸载模块版本不删除 `modules/<id>/data/`。
5. **敏感凭据隔离**：所有 API Key、Cookie、Token 必须经 `opendesk_worker.secrets.WindowsSecretStore` 以模块专属命名空间（如 `opendesk.shared-ai`、`opendesk.<module-id>`）通过 Windows DPAPI 加密保存，配置文件仅存 `credentialRef`。

## 4. 资源管理与打包卫生

| 资源类型 | 存放位置 | 是否进 Git | 是否进安装包 / `.ndpkg` |
|---|---|---|---|
| 宿主前端与内置宠物运行媒体（阿沐） | `apps/features/companion/assets/` | 是 | 仅被前端显式引用的运行资源 |
| 用户自定义桌宠与工坊中间原片 | `<data_root>/companions/`、`modules/companion-studio/data/` | 否 | 否 |
| 模块源码、锁文件、单测、文档 | `apps/features/<folder>/` | 是 | 构建冻结产物进入 `.ndpkg` |
| 测试夹具（`test-lab`）、本地缓存、临时目录 | `.cache/`、`.local/`、`dist/module-fixtures/` | 否 | 禁止进入公开版本或档位包 |
| 真实业务数据、SVN 工作副本、快捷键 `.lnk` | `workspaces/`、`runtime/`、`/*.lnk` | 否 | 否 |

### 透明桌宠媒体规范（APNG / WebM）
- 静态图 `still.png` 必需；循环动画 `idle.png` 必需；额外动作（`walk` / `wave` / `sleep` / `thinking`）必须各自对应独立文件，不得复用同一资源冒充多动作。
- **Pillow 封装透明 APNG 必设 `disposal=1`（`APNG_DISPOSE_OP_BACKGROUND`）与 `blend=0`**（注意：GIF 的清透明值为 `2`，APNG 中 `2` 为 `OP_PREVIOUS`，误用会导致残影或跳帧）。
- 同角色所有动作与静态图共享同一联合包围盒与贴底基线，确保暂停与点击互动切换时 **0 像素抖动**；交付前必须在**棋盘底 / 浅色底 / 深色底**与 **96 / 160 / 256 px** 下核验边缘。

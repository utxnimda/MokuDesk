# 添加一个版本化插件模块

先读 [AGENTS.md](../AGENTS.md)、[工程原则](principles.md) 与 [模块包契约](module-packages.md)。

---

## 1. 最快开始：脚手架与标准化 Skills

- **使用脚本一键生成**
  ```powershell
  npm run plugin:new -- my-tool "我的工具" --style host --type internal
  ```
  - `--type`：`internal`（`hostApi: 1` 原生 Vue + Python）或 `external`（`hostApi: 2` 外部 Web App 嵌入）。
  - 新建和登记时保留 `workspace`、`settings`、`version`、`diagnostics`、`packages` 与 CLI 别名。历史同名包仍可导入，宿主分开处理内置页和插件导航。外部模板的只读预览与停机握手见[Web App 接入](module-web-apps.md)。
  - `--style`：`host`（融入主框架光场，推荐）、`standalone`（独立实底外壳）或 `hybrid`（运行时双模式切换）。
- **直接交给 AI 执行**
  - 新建插件调用 [`create-opendesk-plugin`](../.cursor/skills/create-opendesk-plugin/SKILL.md) Skill。
  - 日常体检、升版、打包、导入与导出调用 [`manage-mokudesk-plugins`](../.cursor/skills/manage-mokudesk-plugins/SKILL.md) Skill。

---

## 2. 目录与 `manifest.json` 规范

- **目录划分**
  - 内部插件位于 `apps/features/<snake_id>/`（含 `manifest.json`、`frontend/` 与可选 `backend/`）。
  - 外部应用集成位于 `plugins/<id>/integrations/opendesk/`。
  - 磁盘目录、模块 ID 与中文显示名分开管理（例如 `companion_studio` 对应 `companion-studio`）。
- **`manifest.json` 关键字段**
  - 声明 `schemaVersion: 1`、`id`、`label`、`version`、`hostApi`、`target`、`frontend`、`worker`、`methods`、`dataSchema`。
  - 无后台的纯页面使用 `worker: null`、`methods: []`。
  - 业务 `methods` 必须为具名方法，禁止 `runtime.*`、`module.*` 或通用 `exec` / `shell`。

---

## 3. 前端 SDK 与三种外观模式

前端使用独立 Vite 构建（`base: './'`），先调用 `createModuleBridge()` 完成身份握手，再通过 `bridge.host.callWorker()` 通信。

- **三种外观契约（按插件特性自选）**
  - **主框架融合模式（`transparent` + `lumen-kit.css`，推荐）**
    - 在 `createModuleBridge({ backdrop: 'transparent' })` 中声明透出宿主实时 WebGL2 光场。
    - 引入 `@opendesk/module-sdk/src/surface.css` 与 `lumen-kit.css`，零依赖复用 `.md-card`、`.md-btn-primary`（含 UE5 扫光）与包含 `dusk` 的五套配色。
  - **完全独立外壳模式（`opaque`）**
    - 宿主提供不透明容器，插件完全自主控制布局与主题，适合独立 Web 应用。
  - **混合可切换模式（`hybrid`，如 `deepseek-harness`）**
    - 通过 `bridge.host.appearance.getSnapshot() / onChange()` 同步宿主主题与深度磨砂开关。
    - 运行时调用 `bridge.host.appearance.setBackdrop('transparent' | 'opaque')` 动态切换透底。
- **UI 适配与性能自查**
  - 严禁硬编码单一明暗背景色或低对比度灰字，须在浅色（`ocean`/`sakura`）与暗夜（`dark`）下双验。
  - 仅在大容器/顶栏/弹窗使用 `backdrop-filter`，避免在长列表逐行滥用模糊影响帧率。
  - 页面不直接导入 `@tauri-apps/*`，不挂 `window` 全局注册表，不跨页签读取 DOM。

---

## 4. 后台、数据隔离与安全边界

- **Python Worker 边界**
  - 向 `MethodRegistry` 显式注册具名业务方法，并在执行边界重新校验参数。
  - `stdout` 仅用于 stdio RPC 协议帧，日志写 `stderr` 且严禁输出密钥或完整私密文本。
  - 构建时通过 PyInstaller 冻结独立 `module-worker.exe`，不要求使用者安装 Python。
- **数据与版本解耦**
  - 运行数据固定写入宿主传入的 `OPENDESK_MODULE_DATA_DIR`，不与代码包混放。
  - `dataSchema` 不兼容时宿主直接拒绝激活，绝不静默降级或覆盖新版本数据。
  - 敏感凭据统一走 Windows DPAPI 命名空间托管，不得明文落盘。

---

## 5. 注册、验证与打包发布

- **本地登记与构建**
  - 先执行生成器输出的登记命令。`config/module-sources.json` 记录构建入口。命令会检查源码、manifest、后端入口、别名、发行档位和公开范围。写入失败时自动还原已经替换的配置，回滚失败时按提示检查备份。
  - 已有同一份定义可重复登记。若定义冲突，先审阅原记录。新增登记默认不修改 `config/distribution.json` 或 `config/profiles.json`。

  ```powershell
  # 内部模板
  npm run plugin:ops -- register --id my-tool
  # 外部模板示例，按实际生成的路径替换
  npm run plugin:ops -- register --id my-web --source-path plugins/my-web/integrations/opendesk --python-path plugins/my-web/backend --backend my_web.service
  npm run plugin:ops -- doctor --id my-tool
  npm run plugin:ops -- build --id my-tool
  npm run plugin:ops -- import --file .cache/local-modules/my-tool/0.1.0/my-tool-0.1.0.ndpkg
  ```

- **公开范围**
  - 首次加入公开清单需要显式使用 `register --id <id> --public`。可同时指定 `--profile <档位>`。这只改本地配置，不会发布。测试模块和私人模块不要使用此选项。
  - 公开模块继续使用 `dist/modules/<id>/<版本>/`、`import --id <id>`、`bump --id <id> --type patch` 和 `stage --target module --id <id>`。独立发布与随附清单仍分别管理。
  - 运行 `node scripts/check-boundaries.mjs --self-test` 验证反向依赖检查。Windows x64 安装冻结构建依赖后，可在 PowerShell 中设置 `$env:OPENDESK_TEST_FREEZE='1'` 再运行 `node --test tests/versioning/plugin-registration.test.mjs`。测试在临时项目中创建、登记、打包两种模板，并校验冻结 Worker 的身份和停机响应。
- **本地测试入口**
  - `node scripts/python.mjs --help` 列出受支持的模式。`test` 运行框架 Worker 测试，`test-partner` 运行虚拟伙伴测试，`test-companion-studio` 运行桌宠工坊测试，`test-game-assets` 运行[游戏资源库](game-assets.md)测试，`bundle` 在 Windows x64 上构建 Worker。
- **发布提醒**
  - 构建和暂存仅产生本地产物，不自动执行 Git 提交、打标签或远端发布。
  - 正式模块按 `modules/<id>/v<版本>` 独立发布并同步更新 [下载索引](downloads.md)。

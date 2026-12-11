# 本地模块包契约（`.ndpkg`）

MokuDesk 全部业务页签均遵循统一版本化 `.ndpkg` 契约，支持本地导入、多版本共存与安全切换（不包含在线市场或静默远程更新）。

---

## 1. 包体格式与 `manifest.json`

`.ndpkg` 为标准 ZIP 压缩包，仅允许普通文件，禁止符号链接、路径穿越与大小写冲突：

```text
manifest.json
frontend/index.html
frontend/assets/...
worker/module-worker.exe      # 无后台页面可省略
worker/_internal/...
```

```json
{
  "schemaVersion": 1,
  "id": "my-plugin",
  "label": "示例插件",
  "version": "1.0.0",
  "hostApi": 1,
  "target": "windows-x64",
  "frontend": "frontend/index.html",
  "worker": "worker/module-worker.exe",
  "methods": ["demo.hello"],
  "dataSchema": 1,
  "source": { "commit": null, "dirty": true, "repository": null }
}
```

- **两套宿主契约**
  - `hostApi: 1`：静态 Vue 前端 + 受管 Python Worker（stdio JSON-RPC v1）。
  - `hostApi: 2`（`webApp: true`）：嵌入本地 HTTP/WS Web 应用，支持 `module.prepareShutdown` 优雅停用与可选 `standalone` 独立顶层窗口交接（详见 [Web App 接入](module-web-apps.md)）。
- **方法与来源限制**
  - `methods` 必须为精确具名业务方法，禁止 `runtime.*` 或 `module.*`。
  - `source.repository` 仅允许净化后的 HTTPS URL 或 `null`，不得包含凭据或查询参数。

---

## 2. 导入、本地扫描与版本切换

- **原件保留与冲突拒绝**
  - 导入先保存原件再校验结构、身份、平台、`hostApi` 与 `dataSchema`；失败保留原件与原因，不覆盖可用版本。
  - 同 ID + 同版本 + 同摘要视为重复包；同 ID + 同版本 + 异摘要视为冲突，直接拒绝覆盖。
- **精确版本选择**
  - 选择结果绑定精确版本与 SHA-256 摘要，不保存自动漂移的 `latest`。
  - App 升级绝不静默重置用户的版本选择。
- **本地目录自动扫描（无联网下载）**
  - 扫描 `module-packages/inbox`、应用 `packages` 目录及用户在「设置 → 包体与更新」登记的本地目录（最多 32 个）。
  - 仅提示比当前更高版本的兼容新包，执行安装时重新复核 SHA-256；篡改包体以 `PACKAGE_DIGEST_MISMATCH` 拒绝。
  - 安装与切换分步确认，用户可随时在设置中关闭自动弹窗提示。

---

## 3. 通信身份与外观同步协议

- **双向身份校验**
  - 前端经 `createModuleBridge()` 完成握手后调用 `bridge.host`，宿主按当前包身份与 `manifest.methods` 二次校验。
  - 冻结的 Worker 通过构建时烘焙的 `module.identity` 汇报真实 `{ id, version, hostApi }`，不信任环境变量或外部参数。
- **实时外观与透底协商**
  - 宿主通过 `appearance` 消息向插件同步 `uiStyle`（`lumen`）、`theme`（`ocean` / `sakura` / `light` / `dark`）、`frosted`（深度磨砂）与 `stageVisual`。
  - 插件可通过 `createModuleBridge({ backdrop: 'transparent' })` 或运行时 `bridge.host.appearance.setBackdrop()` 切换是否透出宿主 WebGL2 光场。
  - iframe 固定占满宿主内容区，业务页面在自身 `body` 滚动；宿主不跨边界读取或篡改插件 DOM。

---

## 4. 数据与安全边界

- **代码与数据分离**
  - 业务数据存放在包外 `modules/<id>/data/`；`dataSchema` 不兼容时直接拒绝激活，不自动降级或清空新数据。
  - 停用模块或切换版本不会删除用户业务数据。
- **信任模型说明**
  - SHA-256 摘要用于内容身份校验而非代码签名；`.ndpkg` 隔离不是安全沙箱，请只导入来自可信来源的包体。

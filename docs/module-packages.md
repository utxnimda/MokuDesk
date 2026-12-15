# 本地模块包契约（`.ndpkg`）

MokuDesk 全部业务页签均遵循统一版本化 `.ndpkg` 契约，支持本地导入、官方静态插件库、个人链接源、多版本共存与安全切换（仅做非静默版本检测，绝不后台静默下载或静默安装；可在设置中一键关闭联网检测退回纯离线模式）。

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
- **静态插件库（官方 / 个人源）与非静默版本检测**
  - **官方源**：主仓库通过 `.github/workflows/publish-catalog.yml` 与 `scripts/catalog.mjs` 在发布 Release 后自动聚合宿主与 `config/distribution.json` 中的 `publicModules`，生成 `schemaVersion: 1` 的静态 `catalog.json` 并推送至 `gh-pages`（默认地址 `https://utxnimda.github.io/MokuDesk/catalog.json`，内置 `raw.githubusercontent.com` 回退，并支持设置自定义镜像 URL）。
  - **个人源**：在「功能管理 → 插件库」支持通过两种链接添加：标准静态 `catalog.json`（仅允许 `https://`，本机调试允许 `127.0.0.1`/`localhost`）或 GitHub 仓库地址（如 `https://github.com/owner/repo` / `github:owner/repo`，自动解析 Releases 中的 `.ndpkg` 与 `SHA256SUMS.txt`/`manifest.json`）。
  - **来源归属绑定（Source Pinning）**：已安装的包记录 `originSourceId`，防止个人源中同名模块 ID 自动向官方已装模块推送更新；不同源在 UI 中独立浏览，不混排。
  - **检测与校验边界**：默认开启（启动 10 秒后延迟检查 + 默认 6 小时 TTL 缓存 + `If-None-Match` ETag 条件请求），并顺带检测 MokuDesk 宿主新版本；发现更新仅展示徽章与非侵入提醒（支持「忽略此版本」）。仅当用户显式点击下载后，由 Rust 宿主执行可取消的流式下载，并强制核验字节上限、SHA-256、ZIP 安全边界与包内 `manifest.id/version` 身份一致性后才原子入库。可在「设置 → 包体与更新」随时关闭联网检测退回纯离线模式。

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

## 5. 智能陪伴扩展 v1

带有受管 Worker 的非 Web App 包可在 `manifest.methods` 同时声明下列四项具名能力。缺少任一方法、未启用或未选中的版本都不提供该入口。宿主只为已确认开启的提供方运行后台时钟，选择另一提供方时不会继承原授权。保留方法不经普通页签或辅助页面的 `modules_call` 转发。

| 方法 | 参数 | 语义 |
| --- | --- | --- |
| `companion.control` | `enabled, paused` | 幂等声明调度所有权和暂停状态，重新连接时可重发 |
| `companion.snapshot` | `tick, topicId?` | 返回带 `v: 1` 的有界快照。关闭状态下的预览只需摘要。仅由已启用且未暂停的提供方在收到心跳后判断是否到期 |
| `companion.send` | `topicId, text, requestId, focusEpisodeId?` | 在指定话题发起聊天，未确认成功时保留草稿，不自动重试 |
| `companion.source` | `url` | 仅在用户点击后打开本次快照列出的来源，提供方须按自身记录和平台规则复核 |

宿主 1.5.0 另支持可选的保留方法 `companion.media`，旧提供方仍可使用已有四项能力。在 `messages[]` 和 `events[]` 中可附带 `media`，包含 `episodeId`、`type`（video 或 article）、`title`、`inline`，可选 `author`、`source`、`duration` 和 `views`。仅可见且未锁屏的独立小窗可针对当前快照的条目提交 `{episodeId, action}`。提供方再检查记录是否仍然可用。封面按需请求 `cover`，返回受限的栅格图 `coverDataUrl`。点击播放才请求 `stream`，返回临时本机环回地址 `streamUrl` 和可选的 `quality`。点击原页请求 `open`，由提供方重建规范链接并返回 `opened`。轮询快照不包含封面、上游视频地址或临时播放令牌。

快照类型见 `apps/framework/frontend/src/companions/smart.ts`。正在进行的行程与完成事件共用 ID，聊天记录通过 `messageId` 关联，`readingTopicId` 表示当前前台阅读的话题。宿主通过原生时钟通常每 3 秒获取一次快照，流式回答时缩短到 400 毫秒。提供方独立控制实际业务执行频率。调度、聊天及存储均借用同一受管进程，关闭页签时撤销该页面令牌。

只有主窗可调用 `smart_request`。其他窗口仅通过 `smart_surface` 读取各自的展示数据和发送白名单内的意图。菜单操作额外核验当前代次。小窗无包令牌、Worker 通用调用或文件访问权限。

宿主 1.4.0 的头像气泡使用 `quickSend` 转交输入。桌宠仅提交当前话题、请求标识、文本和可选的提醒标识。宿主校验可见性、锁屏状态、字段和文本长度，主窗根据快照解析原话题或见闻后调用现有 `companion.send`。桌宠收到的摘要至多含一条回答和六条动态，隐藏预览时不下发消息或动态正文。

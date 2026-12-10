# DeepSeek Harness 独立页签

`deepseek-harness` 是 OpenDesk 的独立 `hostApi: 2`（`webApp: true`）页签包，用于承载 DeepSeek Harness 的原生 Web 应用及 Cordis 插件。0.5.2 支持嵌入 OpenDesk 或以独立窗口运行，独立入口需要 OpenDesk 0.23.0 或更新版本。[下载 0.5.2](https://github.com/utxnimda/OpenDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.5.2) · [DeepSeek Harness 项目](https://github.com/deepseek-ai/deepseek-harness)

关于未来通过 DSH 自然语言操作 OpenDesk 其他页签的端到端架构规划，见 [DSH × OpenDesk 页签操控链路统一规划](dsh-opendesk-automation-plan.md)。

App 默认随附清单为空；`deepseek-harness` 属于按需独立构建、导入并启用的独立页签。

## 工作原理

1. **监督 Worker（`module-worker.exe`）**：遵循 OpenDesk `hostApi: 2` stdio 控制协议，管理配置持久化、环境探测、本机 `dsh` 子进程（托管模式）或外部连接（外部模式），以及 `module.prepareShutdown` 优雅排空。
2. **本地 HTTP / WebSocket 反向代理**：
   - 仅绑定 `127.0.0.1:<随机端口>`，严格校验请求 `Host`；
   - 服务端捕获 `dsh web` 启动输出的 `?token=...` 并在进程内存中完成会话 Cookie 换票，启动令牌不进入浏览器地址栏，避免 WebView2 嵌套 iframe 的 `SameSite=Strict` 鉴权拦截；
   - `0.4.3` 区分端口监听与登录就绪：需要鉴权的实例在换票成功前保持启动中，同次启动晚到的令牌仍会处理；无令牌的自定义实例必须实际返回可访问首页后才能通过兜底就绪检查。旧进程、停止中实例及其他端口的通知不能替换当前会话；
   - 转发请求时重写 `Host` / `Origin` / `Referer` 为上游回环地址并注入受管会话 Cookie；
   - 剥离上游阻断 iframe 的 `X-Frame-Options`、`Content-Security-Policy`、`COOP` / `COEP` 响应头，保持 HTTP 流式（SSE、chunked、文件上传下载）与 WebSocket（`/api/remote.mux` 及插件 WS）全双工透传。
3. **包装页与控制面板**：
   - 遵循 OpenDesk 主题与外观变量；就绪后全屏展示原生 `dsh web` iframe，并提供可收起的极窄顶部控制条（设置与日志、刷新、重启、停止、外部浏览器打开）；
   - 所有控制操作均走 manifest 白名单 RPC（`dsh.status`、`dsh.probe`、`dsh.configure`、`dsh.start`、`dsh.stop`、`dsh.restart`、`dsh.install`、`dsh.install.cancel`、`dsh.source.install`、`dsh.source.build`、`dsh.source.cancel`、`dsh.logs`、`dsh.browser.open`、`dsh.mcp.sync`、`dsh.mcp.poll`、`dsh.mcp.respond`），不暴露通用 shell/exec 接口。
4. **本地源码开发工作流（`0.3.0` 新增）**：
   - 将「DSH 程序来源」设为「本地源码仓 / 自定义入口」并指向本地 `deepseek-harness` 克隆目录（建议平级独立仓库，如 `D:\MyWorkspace\deepseek-harness`）；
   - 自动识别源码仓版本、Git 分支/修改态、`pnpm` / `corepack pnpm` 工具链、依赖与产物构建状态；
   - 支持页签内一键执行受控白名单动作：`pnpm install`、`pnpm run build:artifacts`（支持完成后自动重启）、随时取消（Windows Job Object 回收）；
   - 支持两种源码运行模式：**已构建产物模式（`built`）**（启动快，修改源码后点顶栏「重建并重启」立即生效）与 **源码热开发模式（`dev`）**（运行 `pnpm run dev:web`，开启 `tsc` + `tsdown` + `vite` 监听自动热重建前端与插件源码）。
5. **OpenDesk 跨页签操控桥接（MCP，阶段 1–4 已打通，`0.4.0`）**：
   - 托管隔离模式下自动启动 `127.0.0.1:<随机端口>/mcp`（精确 `Host` + 会话随机 `Bearer` + SSE `notifications/tools/list_changed`），并通过 `--patch` 零配置注入到 DSH（令牌仅经 `OPENDESK_MCP_TOKEN` 环境变量传递不落盘）同时自动写入 `DSH_HOME/skills/opendesk-workbench/SKILL.md` 路由技能；
   - 配合支持 `moduleToolsV2: 1` 的最新 OpenDesk 宿主，自动暴露 `opendesk_list_modules` 与 `opendesk_open_module` 元工具，支持按需经用户原生确认唤醒未打开页签；
   - 同时支持 v1 无参只读工具与 v2 参数化 `read` / `ui-navigate` / `write` 工具（写操作由 Rust 宿主强制逐次弹出原生审批框展示实际参数摘要）。
6. **本地源码仓扩展建议（独立平级仓库，不混入 OpenDesk Git）**：
   - 将 `deepseek-harness` 克隆至独立平级目录（如 `D:\MyWorkspace\deepseek-harness`）后，可在该源码仓内自行扩展模型与子代理插件（例如接入本机 Cursor CLI ACP、WorkBuddy CLI ACP、多上下文窗口与推理档位），在 OpenDesk 页签顶栏点击「重建并重启」即可快速编译生效。

## 运行模式与数据隔离

- **独立应用（`0.5.0` 新增）**：顶栏「独立运行」先停止当前托管实例并交出数据锁，再由宿主按已验证包的 `standalone` 声明启动 `module-worker.exe --standalone`。独立进程使用自己的顶层 WebView2 窗口和 HTTP/WebSocket 代理，没有 OpenDesk iframe/SDK 桥接；会话、插件、模型配置、工作区和显式选择的 `DSH_HOME` 保持原路径。退出 OpenDesk、停用页签及切换包不会关闭独立应用；关闭独立窗口时由它停止自己拥有的 DSH 进程树。外部模式仍只断开外部实例，不结束用户进程。
- **单实例与返回**：嵌入和独立入口共用同一数据锁。重复打开经随机令牌认证的本机私有控制端点唤起已有窗口；控制端点只提供状态和唤起，不提供执行、配置或停止功能。OpenDesk 在独立应用运行期间只显示状态；关闭独立窗口后，点击「返回 OpenDesk」重新取得数据锁并启动嵌入实例。安装/源码任务进行中拒绝交接，启动失败可恢复原托管实例，未确认的独立启动不会被误报为成功。
- **权限与跨页签工具**：独立窗口不继承 OpenDesk iframe 的 sandbox/Permissions Policy，仍遵守 Windows 当前用户权限、WebView2 的浏览器规则及 DSH 自身的授权设置。独立运行不注入依赖 OpenDesk 存活的 MCP 跨页签桥接，DSH 自身安装的插件和 MCP 配置继续由原 profile 管理。独立窗口的浏览器缓存位于模块数据目录的 `desktop-webview`，与嵌入视图的临时界面状态分别管理。
- **托管模式（`managed`，默认）**：
  - 由插件拉起并管理 `dsh --profile <profile> --host 127.0.0.1 --port <空闲端口> --no-open`，并通过 Windows Job Object 绑定进程树所有权；
  - `DSH_HOME` 默认隔离到 `OPENDESK_MODULE_DATA_DIR/dsh-home`（`DSH_AGENTS_HOME` 到 `dsh-agents`），不静默读写本机 `~/.dsh`；用户可在设置中显式切换为复用本机 `~/.dsh` 或自定义绝对目录；
  - 若本机 `PATH` 与指定 Node 目录中均未安装全局 `pnpm`，托管启动与源码仓任务会在隔离数据目录 `OPENDESK_MODULE_DATA_DIR/runtime-shims` 生成受控 `pnpm` 兜底垫片（优先复用已配置源码仓内的 `node_modules/pnpm`，否则回退到 Node 自带的 `corepack pnpm` 并禁用交互下载提示）并**追加到子进程 `PATH` 末尾**，既保证 DSH 插件市场安装插件与源码嵌套脚本可用，又不覆盖系统已有的全局 `pnpm`；
  - 停用页签、切换版本或退出 OpenDesk 时，`module.prepareShutdown` 会先排空并回收插件拥有的 `dsh` 进程树，确认退出后才报告 `ready: true`。
- **外部模式（`external`）**：
  - 连接本机已独立运行的 `http://127.0.0.1:<端口>`（支持带可选 `?token=...`）；
  - 外部进程归用户所有，断开连接或退出 OpenDesk 时**不会终止**外部 `dsh` 进程；适合需要脱离 OpenDesk 7×24 运行定时任务的场景。

## 先决条件与安全边界

- 需要本机安装 **Node.js >= 24.9.0**（DeepSeek Harness 最低版本要求）。
- 启动阶段绝不自动联网安装依赖。若本机未检测到 `dsh`，可在页签内显式点击「安装 `@deepseek-ai/dsh` 到插件数据目录」，通过本机 `npm` 安装到 `OPENDESK_MODULE_DATA_DIR/runtime-cli`（支持取消），或指定本机已构建的 `deepseek-harness` 源码仓 / 入口文件。
- **安全提示**：DeepSeek Harness 处于 Developer Preview 阶段，官方 `SAFETY.md` 明确提示其尚未完成安全审计、可执行模型生成的命令并安装第三方插件。OpenDesk 的 `.ndpkg` 隔离、回环代理与 iframe **不是安全沙箱**；请仅在受控工作区、审慎权限策略下运行，并只安装可信插件。
- **剪贴板策略**：当前源码的宿主 `PackageFrame` 已针对宿主核验为 `webApp: true` 的模块放行 `allow="clipboard-write"`（静态 `hostApi: 1` 页签继续保持 `allow=""`）。若在旧版 0.21.0 宿主安装器中运行并遇到剪贴板写入受限，可使用顶栏「浏览器打开」在系统默认浏览器中访问同一本地代理地址。

## 开发与构建

```powershell
npm run test:dsh
python -m pip install --no-build-isolation -r plugins/deepseek-harness/packaging/requirements-desktop.txt
npm run build:module -- deepseek-harness
```

构建产物位于 `dist/modules/deepseek-harness/<版本>/`。0.5.2 的 `.ndpkg` 来自干净提交 `69d6eee00ddb8bab52cc9a169fbc51ef62645341`，SHA-256 为 `6b13a5b112e8852881c0b0ad2533857b7ef007ec7003ba2aff7f973b7db6a070`。包内冻结 worker 的协议、回环代理和关闭排空已通过本地复验。0.4.1 的联调与历史摘要见[下载索引](downloads.md)和[验证记录](verification.md)。

2026-12-01 本地 `0.4.3` 修复托管自动登录：通过 Vue 类型检查、4 项前端测试和 25 项 Python 测试，覆盖真实子进程先监听、后输出令牌的顺序，以及旧进程通知、换票失败、鉴权超时和已有会话保护。冻结包身份、代理、参数校验及关闭排空检查通过。已在本机 OpenDesk 导入并选择 `0.4.3`，确认新 Worker 启动；无需手填 token 的代理请求返回 HTTP 200，未登录的直连请求仍返回 401，并在浏览器实际看到 DSH 主界面。该包仅本地更新，未创建 Release 或上传附件。

2026-12-01 本地 `0.5.1` 与宿主 `0.23.0` 的类型、自动化、冻结包及隔离原生窗口验证通过；最终包原生窗口在宿主关闭后仍显示 DSH，关闭窗口后进程退出。用户选择保留安装器和模块包、稍后手动更新，本机仍保留已安装宿主 `0.22.0` 与 DSH `0.4.3`，没有将源码版本冒充本机已激活版本。详细证据、摘要与未验证范围见 [验证记录](verification.md)。

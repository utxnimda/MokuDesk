# MokuDesk 架构与边界

本文说明 MokuDesk 桌面工作台的三层职责、模块加载链路、状态所有权与窗口隔离边界。

---

## 1. 三层职责与依赖方向

```mermaid
flowchart TB
    A["App 宿主索引<br/>核心版本与默认随附清单"]
    I["本地导入存储<br/>原件、校验回执、不可变包目录"]
    S["个人版本选择<br/>精确版本与启用状态"]
    H["Tauri / Rust 宿主<br/>窗口、设置权威、包校验与进程托管"]
    U["插件前端<br/>独立 iframe 与 module-sdk"]
    W["插件 Worker<br/>独立冻结进程与业务运行依赖"]
    A --> H
    I --> H
    S --> H
    H --> U
    U -->|受控消息| H
    H -->|stdio v1 / 本地代理| W
```

- **依赖硬约束**
  - `apps/composition/` 是组合根，负责装配框架与内置能力。
  - `apps/framework/` 不得导入任何 `apps/features/` 或 `plugins/` 业务代码。
  - 所有模块仅依赖 `apps/framework/module-sdk/` 公开契约。
- **三层所有权**
  - **Vue / TypeScript**：交互展示、草稿预览与用户反馈；除 `core/host.ts` 外严禁导入 `@tauri-apps/*`。
  - **Tauri / Rust**：窗口生命周期、设置权威、包体校验/激活、DPAPI 凭据边界与子进程回收；保持轻薄，不复制 Python 业务逻辑。
  - **Python Worker**：业务处理、AI/HTTP 适配与本地数据读写；不操纵桌面窗口或前端 DOM。

### 宿主内部职责

- 前端由 `App.vue` 装配[导航](../apps/framework/frontend/src/core/use-navigation.ts)、[设置与预览](../apps/framework/frontend/src/core/use-shell-settings.ts)、[包更新](../apps/framework/frontend/src/core/use-package-updates.ts)。[HostAdapter](../apps/framework/frontend/src/core/host.ts) 组合桌面、设置、更新、桌宠、插件、辅助窗口和工具接口，调用名称保持兼容。原生订阅失败可单独重试。
- Rust 在 [lib.rs](../apps/framework/desktop/src-tauri/src/lib.rs) 装配状态并注册命令。[命令适配](../apps/framework/desktop/src-tauri/src/commands/mod.rs)处理窗口及参数校验，[窗口事件](../apps/framework/desktop/src-tauri/src/window_events.rs)处理窗口、托盘和退出。包会话的锁和选择仍由同一个 `ModuleManager` 管理。
- [managed_io.rs](../apps/framework/desktop/src-tauri/src/managed_io.rs)负责受管进程启动、有界 JSONL 帧和 stderr 排空。框架 Worker 传输超时后停止，Web App 按会话保留在途响应，两者均不自动重放请求。[atomic_file.rs](../apps/framework/desktop/src-tauri/src/atomic_file.rs)提供同目录单文件替换。安装目录、回执和注册表之间的恢复仍由包仓库负责。

---

## 2. 宿主核心标识与数据隔离

- **稳定目录与环境变量**
  - 保持内部数据目录标识 `net.nimda.opendesk` 与 `OPENDESK_*` 协议环境变量稳定兼容。
  - 宿主在启动受管 Worker 时显式注入绝对路径 `OPENDESK_DATA_DIR`、`OPENDESK_AI_CONFIG_DIR` 与 `OPENDESK_MODULE_DATA_DIR`。
- **通用 AI 共享层**
  - 宿主经 `ai.settings.get/save` 管理共享 AI 与独立代理，密钥由 Windows DPAPI 加密保护。
  - 插件在 Python 端通过 `opendesk_worker.ai.SharedAI` 复用同一配置与代理，详见 [通用 AI](shared-ai.md)。

---

## 3. 插件包加载与版本事实

- **三份独立的版本事实**
  - `config/version.json`：宿主与核心能力版本历史。
  - 包内 `manifest.json`：独立插件版本与契约声明。
  - `registry.json`：本机安装记录、个人选择版本及激活状态。
- **公开分发白名单**
  - `config/distribution.json` 显式限定 `bundledModules`（当前为空）与 `publicModules`。
  - 绝不依据本机已安装目录或构建缓存推导公开上传清单。
- **导入与激活原则**
  - 先保留原件再做完整校验；校验失败、不兼容或同版本异摘要冲突均拒绝执行且不覆盖可用版本。
  - 同一插件支持多版本并存，但只激活当前启用版本；App 升级绝不静默重置用户个人选择。
  - 独立目录与独立进程可减少故障传播，但**不是安全沙箱**，只应导入可信来源的代码包。

---

## 4. 状态权威与外观同步

- **单一状态权威**
  - Rust 是宿主设置与包选择的唯一写入权威，前端草稿不充当第二写入者。
  - `selectCompanion`、`saveAppearance`、`updateCompanion` 均做有界局部合并与校验，失败显式报错不伪造成功。
- **UE5 光场与跨页签外观同步**
  - 宿主渲染单实例 WebGL2 `LumenBackdrop`，通过 SDK 向插件同步 `uiStyle`（`lumen`）、配色（`ocean` / `sakura` / `light` / `dusk` / `dark`）与深度磨砂开关。
  - 主文档隐藏时暂停光场，恢复后按最新配色重绘。减少动态效果时保留静态画面。插件使用实底时导航仍可见，因此不按插件背景关闭整个光场。工作台的指针光效每帧只使用最后一次位置。
  - 宿主保留已打开的 iframe。支持[可见性协商](module-packages.md#module-visibility)的页面可按选中状态与文档可见性暂停展示轮询，后台任务和智能陪伴独立调度。
  - 融合模式插件声明 `backdrop: 'transparent'` 即可直接透出底层动态光场，无需重复创建 WebGL 上下文。

---

## 5. 扩展窗口与进程所有权

- **透明桌面宠物窗（`companion` / `companion-menu`）**
  - 独立无边框透明原生窗，支持像素级点击穿透、连续透明度滑块与三窗口实时事件同步。
- **智能陪伴（`companion-panel`）**
  - [可选桌面扩展](module-packages.md#5-智能陪伴扩展-v1) 使用同一插件会话。Rust 管理版本化设置、原生时钟、显示器工作区和窗口权限，插件负责执行与存储，宿主前端统一计算提醒级别和本次会话未读。桌宠、菜单和小窗只接收各自所需的显示数据。
  - 宿主在 `config/framework/companion-feedback.json` 单独保存反馈设置，按提供方 ID 绑定用户选择。保存失败显式报告。停用时不删除伙伴数据库。
- **模块第二视图（`module-surface`）**
  - 通过 `LimitedHost.surface` 仅允许已认证主页面申请独立透明辅助窗，借用主页面同一 Worker。
- **独立顶层应用窗口（`standalone`）**
  - `hostApi: 2` Web App 插件可声明包内有界 `standalone` 入口，交出数据锁后独立运行，退出宿主后仍保持存活。
- **可选手机远程访问（`remote_access` / `remote_gateway` / `remote_tunnel`）**
  - 默认关闭（零端口监听），配置保存于 `config/framework/remote-access.json`。开启后支持三种通道：**一键托管官方 `cloudflared` 出站 HTTP/2 隧道**（Windows Job Object 回收进程树，SHA-256 验签按需下载）、**局域网直连**与 **Tailscale Serve**。
  - 所有 AI 密钥、本地代理与业务数据始终保留在桌面主机；仅向已配对设备（120 秒一次性二维码 + `HttpOnly` Cookie + 随时一键撤销）开放声明了 `manifest.mobile.supported: true` 且经桌面端勾选的插件，借用同一受管 Worker（`remote_leases` 多视图租约），Web App 独立隧道经 30 秒一次性票据安全跳转。
- **进程回收边界**
  - 宿主仅管理并回收自己启动的子进程树（Windows Job Object），绝不按进程名误杀外部应用。

# DeepSeek Harness 独立页签

`deepseek-harness` 是 MokuDesk 的独立 `hostApi: 2`（`webApp: true`）页签包，用于完整承载 DeepSeek Harness 原生 Web 应用、本地源码仓编译、独立窗口运行与 MokuDesk 跨页签 MCP 操控桥接。

- **独立页签下载**：[DeepSeek Harness 0.6.1](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.6.1)
- **官方上游项目（MIT License）**：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
- **配套衍生增强源码仓（基于上游 `0.2.3-alpha.2`）**：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic)
- **第三方声明**：本页签仅提供本地启动、反向代理、样式注入与 MCP 桥接封装，不打包再分发 `@deepseek-ai/dsh` 源码或二进制，亦非 DeepSeek AI 官方项目。
- **跨页签操控架构**：[DSH × MokuDesk 页签操控链路统一规划](dsh-opendesk-automation-plan.md)
- **双模式外观与独立窗口**：支持「跟随主框架风格（透出 WebGL2 动态光场 + 深度磨砂 + UE5 扫光按钮）」与「独立控制（含 DSH 原生 / 4 套配色）」实时无刷新切换；独立窗口自动沿用配色并内置右下角悬浮风格切换钮。

App 默认随附清单为空；`deepseek-harness` 属于按需独立构建、导入并启用的独立页签（也包含在 `minimal-dsh` 与 `full` 发行档位中）。

---

## 快速上手：安装、打开与设置

1. **导入并启用页签**：在 MokuDesk 进入「功能管理 → 导入 .ndpkg」导入 `deepseek-harness-0.6.1.ndpkg`（或放入 `%AppData%\net.nimda.opendesk\module-packages\inbox\` 经自动扫描弹窗一键安装），启用后点击顶部「DeepSeek Harness」打开页签。
2. **安装运行环境（二选一）**：
   - **预编译包方式**：需本机已安装 Node.js `>= 24.9.0`。在页签「DeepSeek Harness 运行环境」卡片点击 **「安装 `@deepseek-ai/dsh` 到插件数据目录」**（仅安装到模块隔离数据目录，不修改全局环境），完成后点击 **「启动 DeepSeek Harness」**。
   - **本地源码仓方式**：在设置卡片将「DSH 程序来源」切为 **本地源码仓 / 自定义入口** 并填入克隆路径（详见下文）。
3. **打开控制面板**：DSH 画面就绪后全屏显示，点击极窄顶栏的 **「设置与日志」** 即可随时展开环境探测、源码构建、MCP 跨页签授权、运行模式与脱敏日志面板。

---

## DSH 本地源码克隆与编译

建议将 DeepSeek Harness 源码克隆为独立平级目录（不混入 MokuDesk Git）：

```powershell
# 克隆配套增强源码仓（或替换为官方上游 https://github.com/deepseek-ai/deepseek-harness.git）
git clone https://github.com/utxnimda/DeppSeekHarnessMagic.git D:\Workspaces\deepseek-harness
```

1. 在 DSH 页签「设置与日志」中将 **DSH 程序来源** 设为 **本地源码仓 / 自定义入口**，填写目录路径并点击 **保存配置**。
2. 面板自动识别仓库版本、Git 分支/提交、`pnpm` / `corepack pnpm` 工具链与产物构建状态。
3. 直接在页签「DeepSeek Harness 本地源码工作区」卡片中执行受控白名单动作（均支持随时取消与进程树回收）：
   - **`1. 安装依赖 (pnpm install)`**
   - **`2. 构建产物 (build:artifacts)`** 或 **`构建并启动 / 重启`**
4. 两种源码运行模式随时切换：
   - **已构建产物模式（`built`，推荐）**：启动快、省资源，修改源码后点顶栏 **「重建并重启」** 生效。
   - **源码热开发模式（`dev`）**：运行 `pnpm run dev:web`（`tsc` + `tsdown` + `vite` 自动热重建前端与插件源码）。

---

## 与 MokuDesk 的 MCP 跨页签互联

- **零配置自动注入**：在默认 **托管模式 + 独立隔离 `DSH_HOME`** 下，插件自动启动 `127.0.0.1:<随机端口>/mcp`（精确 `Host` + 会话随机 `Bearer` + SSE `notifications/tools/list_changed`），通过 `--patch` 自动注入到 DSH（令牌仅经 `OPENDESK_MCP_TOKEN` 环境变量传递不落盘），并写入 `DSH_HOME/skills/opendesk-workbench/SKILL.md` 路由技能。
- **页签目录发现与授权**：在 DSH 设置页「**MokuDesk 跨页签操控桥接（MCP）**」卡片中：
  1. 实时展示已启用的 MokuDesk 兄弟页签及状态（DSH 可通过 `opendesk_list_modules` / `opendesk_open_module` 经你确认按需唤醒目标页签）；
  2. 勾选目标页签导出的工具后点击 **「请求宿主授权并同步到 MCP」**；
  3. 支持 `read` / `ui-navigate` / `write` 分级工具，所有写操作均由 Rust 宿主强制逐次弹出原生审批框展示实际参数摘要；
  4. 也可点击「复制 MCP 配置 JSON」手动接入其他外部 MCP 客户端，关闭页签或退出 MokuDesk 时令牌立即失效。

---

## 工作原理、独立运行与安全边界

1. **监督 Worker + 本地反向代理**：`module-worker.exe` 遵循 `hostApi: 2` 协议与 `module.prepareShutdown` 优雅排空；内置回环代理仅监听 `127.0.0.1:<随机端口>`，在服务端完成 `?token=...` 会话 Cookie 换票，支持 SSE 与 WebSocket 全双工透传并避免 iframe 鉴权拦截。
2. **独立应用窗口（「独立运行」）**：先优雅停用托管实例并交出数据锁，再由宿主按包内 `standalone` 声明启动独立顶层 WebView2 窗口，退出 MokuDesk 后继续运行；关闭独立窗后点「返回 MokuDesk」无缝接回。
3. **托管 vs 外部模式**：托管模式（默认）使用独立 `DSH_HOME` 并通过 Windows Job Object 回收子进程树；外部模式仅连接已运行的 `http://127.0.0.1:<端口>`，断开或退出时绝不终止用户外部进程。
4. **安全提示**：DeepSeek Harness 处于 Developer Preview 阶段，可执行模型生成的命令并安装插件。`.ndpkg` 隔离、回环代理与 iframe **不是安全沙箱**，请在受控工作区、审慎权限策略下运行并只安装可信插件。

## 插件本身开发与构建

```powershell
npm run test:dsh
python -m pip install --no-build-isolation -r plugins/deepseek-harness/packaging/requirements-desktop.txt
npm run build:module -- deepseek-harness
```

产物输出位于 `dist/modules/deepseek-harness/<版本>/`。

# T3 Code 独立页签

`t3-code` 是 MokuDesk 的外部 Web App 集成页签（`hostApi: 2`、`webApp: true`），用于在 MokuDesk 工作台内无缝运行开源 Coding Agents 控制面 **[T3 Code](https://t3.codes/)**。

- **独立页签下载**：[T3 Code 0.3.0](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Ft3-code%2Fv0.3.0)
- **官方上游（MIT）**：[pingdotgg/t3code](https://github.com/pingdotgg/t3code)
- **推荐配套 Fork 仓**：[utxnimda/t3code](https://github.com/utxnimda/t3code)
- **第三方与商标合规声明**
  - 本页签仅封装本地启动、源码仓编译调度、反向代理、样式融合、独立窗口交接与跨页签 MCP 桥接，**非 T3 Tools Inc 官方项目或背书**。
  - `.ndpkg` 包体内不包含也不再分发 T3 Code 源码或二进制；源码与衍生 Fork 均遵循 MIT 许可与上游商标规范。

---

## 1. 推荐方式：本地 Fork 源码仓克隆与一键编译（无需下载预编译 EXE）

与 `deepseek-harness` 一致，推荐将 Fork 源码克隆到独立平级目录（绝不混入 MokuDesk Git）：

```powershell
# 1. 安装 Vite+ 工具链（如本机尚未安装 vp）
irm https://vite.plus/ps1 | iex

# 2. 克隆推荐 Fork 源码仓（开启长路径并浅克隆以加快检出）
git clone --depth 1 -c core.longpaths=true https://github.com/utxnimda/t3code.git D:\MyWorkspace\t3code
```

- **在 MokuDesk 中启用本地源码仓**
  1. 在「设置与日志 → 运行与隔离配置」将 **T3 Code 程序来源** 切换为 **「本地源码仓 / 自定义入口」**，填入源码仓库根目录（例如 `D:\MyWorkspace\t3code`）并点击 **保存配置**。
  2. 面板自动识别当前版本、Git 分支/提交、`vp` 工具链、依赖与产物构建状态。
  3. 在 **「T3 Code 本地源码工作区」** 卡片中一键执行（均支持随时取消与进程树回收）：
     - **`1. 安装依赖 (vp install)`**
     - **`2. 构建产物 (vp run --filter t3 build)`**（自动先编 `@t3tools/web` 再打包 `apps/server/dist/bin.mjs` + `dist/client/`）
     - **`构建并启动 / 重启`**
- **两种源码运行模式**
  - **已构建产物模式（`built`，推荐）**：冷启动仅约 2–3 秒、占用低；改完源码后点击顶栏 **「重建并重启」** 一键重新编译并无缝重启。
  - **源码热开发模式（`dev`）**：运行 `vp run dev`，适合高频调整前端界面时热更新。

---

## 2. 备选方式：预编译 `t3.exe` 或外部实例

- **备选预编译官方 CLI**：若不想本地编译，点击页签内的「备选：下载官方 `t3.exe`」，插件会从官方 GitHub Releases 拉取自包含压缩包并核对 `SHA256SUMS`，安装到插件隔离目录（不修改全局 PATH）。
- **外部模式**：将「运行方式」切为「外部模式」，粘贴已独立运行的本机 `t3 serve` 或 `t3 pair` 链接（支持 `http://127.0.0.1:<port>/pair#token=...`），断开时绝不终止用户外部进程。

---

## 3. 外观融合、独立窗口与跨页签 MCP 桥接

- **双模式外观（实时无刷新切换）**
  - **跟随主框架**：映射 `--app-theme-*` 变量并透出底层 WebGL2 光场，同步 4 套配色与深度磨砂。
  - **独立控制**：可一键切回 **T3 原生**（100% 卸载注入样式，完整保留 T3 Code 内置主题 / VS Code 主题 / `t3 theme`）或独立选定 4 套配色。
- **独立顶层窗口（「独立运行」）**
  - 点击顶栏「独立运行」交出数据锁后，以独立 WebView2 顶层窗口运行；退出 MokuDesk 后仍继续运行，右下角提供悬浮「风格」按钮实时切换主题。
- **MokuDesk 跨页签 MCP 桥接**
  - 默认「托管模式 + 独立隔离 `T3CODE_HOME`」下自动启动 `127.0.0.1:<随机端口>/mcp`，并将 `mcpServers.opendesk` 非破坏性合并到隔离目录的 `userdata/settings.json`（令牌仅以 `${OPENDESK_MCP_TOKEN}` 占位符经子进程环境变量传入，**永不落盘**）。
  - 在「设置与日志」勾选并授权目标页签工具后，T3 Code 编排的 Claude Code / Codex / OpenCode / Antigravity 等均可在 Rust 原生逐次写审批保护下安全操作 MokuDesk 其他页签。

---

## 4. 安全边界与插件自建

- **进程所有权**：托管模式与源码编译任务均经 Windows Job Object 回收子进程树；外部模式只断开代理连接，绝不终止外部进程。
- **回环鉴权边界**：配对凭证仅由本地代理在服务端换取 `t3_session` 会话 Cookie，日志自动脱敏 `Token:`、`#token=`、`t3_session*=`、`sk-` 密钥并自动过滤终端 QR 码输出。
- **隔离声明**：本地回环代理与 iframe 不是安全沙箱，请在受控工作区中运行并审慎选择每个线程的权限模式。

```powershell
npm run test:t3-code
npm run plugin:ops -- doctor --id t3-code
npm run plugin:ops -- build --id t3-code
npm run plugin:ops -- import --id t3-code
```

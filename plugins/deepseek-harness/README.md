# DeepSeek Harness 页签（`deepseek-harness`）

独立的 MokuDesk `hostApi: 2`（`webApp: true`）页签包（当前源码版本 `0.5.3`），完整承载原生 `dsh web`（Cordis 插件树、MCP、Subagents、Plan、定时任务与多模型路由），并打通 **本地源码仓编译** 与 **MokuDesk 跨页签 MCP 互联**。

- 官方上游仓库：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
- 配套增强源码仓：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic)
- 完整架构与安全说明：[docs/deepseek-harness.md](../../docs/deepseek-harness.md) · [跨页签操控规划](../../docs/dsh-opendesk-automation-plan.md)

## 安装与打开（3 步）

1. **构建或下载页签包**：
   ```powershell
   npm run test:dsh
   python -m pip install --no-build-isolation -r plugins/deepseek-harness/packaging/requirements-desktop.txt
   npm run build:module -- deepseek-harness   # 或别名：npm run build:module -- dsh
   ```
   产物输出到 `dist/modules/deepseek-harness/0.5.3/deepseek-harness-0.5.3.ndpkg`（也可直接从 [MokuDesk Releases](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.5.3) 下载）。
2. **在 MokuDesk 导入并打开**：进入「功能管理 → 导入 .ndpkg」（或放入 `%AppData%\net.nimda.opendesk\module-packages\inbox\` 触发自动扫描弹窗一键安装），启用后点击顶部「DeepSeek Harness」页签。
3. **就绪运行（两种程序来源二选一）**：
   - **npm 预编译包**：在页签内点击「安装 `@deepseek-ai/dsh` 到插件数据目录」（需本机 Node.js `>= 24.9.0`，不污染全局环境），完成后点击「启动 DeepSeek Harness」。
   - **本地源码仓编译**（见下方）。

## 本地源码仓编译与热开发

```powershell
# 克隆上游或配套增强源码仓到独立平级目录
git clone https://github.com/utxnimda/DeppSeekHarnessMagic.git D:\Workspaces\deepseek-harness
# 或官方上游：git clone https://github.com/deepseek-ai/deepseek-harness.git D:\Workspaces\deepseek-harness
```

1. 打开 DSH 页签顶栏「设置与日志」，将 **DSH 程序来源** 切换为「本地源码仓 / 自定义入口」，填入源码仓库根目录（如 `D:\Workspaces\deepseek-harness`）并保存。
2. 在「DeepSeek Harness 本地源码工作区」卡片中依次点击：
   - **`1. 安装依赖 (pnpm install)`**（缺少全局 `pnpm` 时插件自动生成隔离 `corepack pnpm` 垫片）
   - **`2. 构建产物 (build:artifacts)`** 或 **`构建并启动 / 重启`**（支持随时取消）
3. 修改前端/插件源码时可切换为 **源码热开发模式（`pnpm run dev:web`）** 自动热重建；日常使用推荐 **已构建产物模式（`built`）**。

## 与 MokuDesk 的 MCP 跨页签互联

- 在**托管隔离模式**下，页签自动在 `127.0.0.1:<随机端口>/mcp` 启动受控 Streamable HTTP MCP 桥接，通过 `--patch` 自动注入 `mcp__opendesk__*` 与 `opendesk-workbench` 路由技能（随机令牌仅经环境变量 `OPENDESK_MCP_TOKEN` 传递，关闭页签自动失效）。
- 打开 DSH 页签「设置与日志 → **MokuDesk 跨页签操控桥接（MCP）**」：
  1. 查看所有已启用的 MokuDesk 页签，可点「后台打开」预拉起目标页签；
  2. 勾选需要开放的页签工具，点击 **「请求宿主授权并同步到 MCP」**（只读/导航会话级授权，写操作强制经 Rust 宿主逐次弹出原生审批框）；
  3. 回到 DSH 对话界面即可用自然语言发现、唤醒并调用其他页签的已授权工具。
- 顶栏 **「独立运行」** 可将当前 DSH 实例交接为独立顶层 WebView2 窗口（退出 MokuDesk 后仍继续运行，关闭独立窗后可点「返回 MokuDesk」无缝接回）。

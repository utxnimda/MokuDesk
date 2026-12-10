# DeepSeek Harness 页签（`deepseek-harness`）

独立的 OpenDesk `hostApi: 2`（`webApp: true`）页签包，当前本地源码版本 `0.5.2`，独立应用入口需要 OpenDesk `0.23.0` 或更新宿主。

顶栏「独立运行」会先停止托管实例，再由宿主启动包内的独立 WebView2 应用。独立窗口接管同一数据目录，保留会话、插件及模型配置；退出 OpenDesk 后继续运行，关闭独立窗口时停止其拥有的 DSH 后台。重复打开会唤起现有窗口；窗口关闭后可在页签点击「返回 OpenDesk」。

`0.5.1` 让独立启动失败时立即显示控制面板中的错误，避免原有嵌入画面遮住诊断信息。此前本地 `0.5.0` 候选包保留原字节。

`0.5.2` 用于提交源码后的重新构建，沿用 `0.5.1` 的运行行为；已生成并验证的旧版本包继续保留，不以新摘要覆盖。

`0.4.3` 修复托管启动时端口早于登录令牌就绪的竞态：需要鉴权的 DSH 在服务端换取会话成功前保持启动中；同次启动晚到的令牌仍可完成登录，后续无令牌日志不覆盖已有会话。

通过包内冻结的 Python 监督 Worker、纯标准库 `asyncio` HTTP/WebSocket 本地反向代理、本地源码开发工作流（`pnpm install` / `build:artifacts` / `dev:web` 热开发）以及可选的 OpenDesk 只读工具受控 Streamable HTTP MCP 桥接，完整承载原生 `dsh web`（Cordis 全插件树、动态前端插件、HMR、MCP、Subagents、Plan、定时任务与多模型路由）。详细说明、权限与安全边界见 [DeepSeek Harness 页签说明](../../docs/deepseek-harness.md)，跨页签操控链路长期规划见 [DSH × OpenDesk 页签操控链路统一规划](../../docs/dsh-opendesk-automation-plan.md)。

## 开发与构建

```powershell
npm run test:dsh
# 构建环境额外需要锁定的桌面依赖（运行阶段不自动安装）：
python -m pip install --no-build-isolation -r plugins/deepseek-harness/packaging/requirements-desktop.txt
npm run build:module -- deepseek-harness
# 或使用别名：
npm run build:module -- dsh
```

独立产物输出到 `dist/modules/deepseek-harness/<版本>/`，在 OpenDesk「功能管理」中导入、选择并启用。

- 运行 `dsh` 需要本机安装 **Node.js >= 24.9.0**。
- 插件不会在启动时自动联网安装依赖；若本机未检测到 `dsh`，可在页签控制面板中显式点击安装到模块隔离数据目录，或指定本地源码仓/入口文件，或连接本机已独立运行的 `dsh web`。
- 默认使用 `OPENDESK_MODULE_DATA_DIR/dsh-home` 作为独立 `DSH_HOME`，不静默读写本机 `~/.dsh`。

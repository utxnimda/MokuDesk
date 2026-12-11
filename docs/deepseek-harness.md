# DeepSeek Harness 独立页签

`deepseek-harness` 是 MokuDesk 的外部 Web App 集成页签（`hostApi: 2`、`webApp: true`）。

- **独立页签下载**：[DeepSeek Harness 0.6.1](https://github.com/utxnimda/MokuDesk/releases/tag/modules%2Fdeepseek-harness%2Fv0.6.1)
- **官方上游（MIT）**：[deepseek-ai/deepseek-harness](https://github.com/deepseek-ai/deepseek-harness)
- **衍生增强仓（基于 `0.2.3-alpha.2`）**：[utxnimda/DeppSeekHarnessMagic](https://github.com/utxnimda/DeppSeekHarnessMagic)
- **第三方声明**
  - 本页签仅封装本地启动、反向代理、样式注入与 MCP 桥接，**非 DeepSeek AI 官方项目**。
  - 包体内不包含也不再分发 `@deepseek-ai/dsh` 源码或二进制。

---

## 1. 快速上手

- **导入并启用**
  - 在 MokuDesk 进入「功能管理 → 导入 .ndpkg」导入 `deepseek-harness-0.6.1.ndpkg`。
  - 也可放入 `%AppData%\net.nimda.opendesk\module-packages\inbox\`，切回主程序一键安装。
- **选择运行来源（需 Node.js `>= 24.9.0`）**
  - **预编译包方式**：在页签点击「安装 `@deepseek-ai/dsh` 到插件数据目录」，再点「启动」。
  - **本地源码仓方式**：将「DSH 程序来源」切为「本地源码仓 / 自定义入口」并填入克隆路径。
- **随时展开设置**
  - DSH 就绪后全屏显示，点击顶部极窄工具栏的「设置与日志」即可展开全部配置与日志。

---

## 2. 本地源码仓克隆与编译

建议将 DSH 源码克隆到独立目录（不混入 MokuDesk Git）：

```powershell
# 克隆衍生增强仓（或替换为官方上游 https://github.com/deepseek-ai/deepseek-harness.git）
git clone https://github.com/utxnimda/DeppSeekHarnessMagic.git D:\Workspaces\deepseek-harness
```

- **自动识别仓库状态**
  - 填好目录并保存后，面板自动识别当前版本、Git 分支/提交、`pnpm` 工具链与构建状态。
- **内置一键编译操作（支持取消与进程回收）**
  - `1. 安装依赖 (pnpm install)`
  - `2. 构建产物 (build:artifacts)` 与 `构建并启动 / 重启`
- **两种运行模式随时切换**
  - **已构建产物模式（`built`，推荐）**：启动快、占用低，改代码后点顶栏「重建并重启」生效。
  - **热开发模式（`dev`）**：运行 `pnpm run dev:web`，自动监听前端与插件源码热重建。

---

## 3. 外观风格与独立窗口运行

- **双模式外观（实时无刷新切换）**
  - **跟随主框架**：透出 MokuDesk 实时 WebGL2 光场，同步深度磨砂与全部配色主题。
  - **独立控制**：可切回 DSH 原生风格或任选 4 套独立配色，不受主页面切换影响。
- **独立顶层窗口（「独立运行」）**
  - 点击顶栏「独立运行」后优雅交出数据锁，启动独立 WebView2 顶层窗口。
  - 退出 MokuDesk 后独立窗口继续运行，右下角提供悬浮「风格」按钮实时切换主题。
  - 关闭独立窗口后，点击页签内的「返回 MokuDesk」即可无缝接回。

---

## 4. MCP 跨页签操控桥接

- **零配置自动注入**
  - 默认「托管模式 + 独立隔离 `DSH_HOME`」下自动启动 `127.0.0.1:<随机端口>/mcp`。
  - 仅允许精确 `Host` 与随机 `Bearer` 令牌访问，令牌经环境变量传入不落盘，退出即失效。
  - 自动写入 `DSH_HOME/skills/opendesk-workbench/SKILL.md` 路由技能。
- **分级授权与写审批**
  - 在设置页「MokuDesk 跨页签操控桥接」中勾选目标页签导出的工具并授权同步。
  - 支持 `read` / `ui-navigate` / `write` 三级权限，**所有写操作强制由 Rust 宿主逐次弹出原生审批框**。
  - 也可复制 MCP 配置 JSON 给其他外部客户端接入（详见 [跨页签操控规划](dsh-opendesk-automation-plan.md)）。

---

## 5. 安全边界与插件自建

- **进程与隔离边界**
  - 托管模式使用独立 `DSH_HOME` 并经 Windows Job Object 回收子进程树。
  - 外部模式仅连接已运行的本地端口，断开或退出时绝不终止用户外部进程。
  - 回环代理与 iframe **不是安全沙箱**，请在受控工作区运行并只安装可信插件。

```powershell
npm run test:dsh
python -m pip install --no-build-isolation -r plugins/deepseek-harness/packaging/requirements-desktop.txt
npm run build:module -- deepseek-harness
```

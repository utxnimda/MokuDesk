# OpenDesk 通用 AI

在 OpenDesk 0.25.0 的「功能管理 → 导入 .ndpkg」中，按需导入 `virtual-partner-0.12.1.ndpkg` 或 `ai-workbench-0.6.1.ndpkg`，选择「使用此版本」并启用。两个页签可以单独使用。在「设置 → 通用 AI」选择连接并保存，AI 工作台会直接使用它，伙伴可在模型连接页切换来源。

| 连接 | 配置 |
|---|---|
| OpenAI 兼容 API | 输入基础地址和 API Key（无需在此固定模型 ID）。支持点击「检测可用性」或在点击保存时自动检测当前地址与 Key 的连通性及权限；具体模型列表在实际使用的页签内拉取并由用户自行选择。更换地址时重新输入对应密钥；同一地址可保留已保存的 Key。 |
| Cursor ACP | 安装支持 `acp` 的 Cursor Agent CLI，并在 CLI 中完成登录。自动发现 Windows 用户的 `cursor-agent` 安装，也可指定包含原生入口或 `node.exe`、`index.js` 的安装目录。 |
| Codex ACP | 安装 Codex 的 ACP 适配器，并完成 Codex 登录。支持 `@agentclientprotocol/codex-acp` 的 npm 安装布局和包含适配器与 Codex 可执行文件的独立发行目录。单独安装 Codex 桌面应用不一定包含 ACP 适配器。[适配器及安装说明](https://github.com/agentclientprotocol/codex-acp) |

点击保存后，新请求使用选定的连接。ACP 的检测结果表示找到了本地启动文件；登录、额度、协议兼容性在发起对话时核对。模型计算和会话保留方式取决于相应的代理或 API 服务商。

**虚拟伙伴。** 在「伙伴设置 → 模型连接 → 连接来源」选「跟随 OpenDesk 通用 AI」。私聊使用本轮的人格、历史与相关记忆，外出拟稿继续只用选中的公开资料和来评。已有的伙伴专用 API 和 DSH 可以随时切回。更新页签后保留原来的连接选择。

**AI 工作台。** 打开独立的「AI 工作台」页签可直接使用同一连接聊天、停止生成、查看或接续历史对话。原 0.5.x 工作台的对话可从历史列表打开；续写时建立使用通用 AI 的对话。工作台的对话和伙伴记忆分别保存在各自的模块数据目录。

**数据与执行。** 配置位于当前宿主数据根的 `config/ai/settings.json`，密钥由当前 Windows 用户的 DPAPI 保护。模块调用共享的 Python 推理接口，界面只读取提供方、就绪状态等显示信息。ACP 每轮启动独立进程，在临时目录中创建新会话，使用 Cursor 的 ask 或 Codex 的 read-only 模式；OpenDesk 客户端拒绝文件、终端和权限请求。代理自身沿用它的账号和保留策略。[ACP v1 协议](https://agentclientprotocol.com/protocol/v1/initialization)

## 在页签中调用

宿主 worker 的 `ai.settings.get` 返回当前提供方、模型与就绪状态，`ai.settings.test` 检测 OpenAI 兼容 API 地址与 Key 的可用性（不落盘草稿凭据），`ai.settings.save` 保存用户在宿主设置页提交的选择。宿主启动页签 worker 时，将同一配置目录传入 `OPENDESK_AI_CONFIG_DIR`。页签为自己的界面提供具名业务方法，并在 Python 端调用共享客户端。

```python
from opendesk_worker.ai import SharedAI

def answer(text, on_delta, cancelled):
    messages = [{"role": "user", "content": text}]
    return SharedAI().reply(messages, on_delta, cancelled)
```

`on_delta` 接收新增文本，`cancelled` 是本轮的 `threading.Event`，返回值为完整答复。工作台和伙伴分别组装自己的历史上下文。需要在用户确认或排队时固定连接的操作，可用 `target()` 记录提供方与配置修订号，在调用时传入 `expected_target`。配置已变更时会返回 `CONNECTION_CHANGED`。

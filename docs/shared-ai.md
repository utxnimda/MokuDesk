# MokuDesk 通用 AI

在 MokuDesk 的「设置 → 通用 AI」选择连接并保存。要让虚拟伙伴使用该连接，请在「功能管理」中导入并启用兼容的 `virtual-partner` 页签包，再到伙伴的模型连接页切换来源。

| 连接 | 配置 |
|---|---|
| OpenAI 兼容 API | 输入基础地址和 API Key（无需在此固定模型 ID）。支持点击「检测可用性」或在点击保存时自动检测当前地址与 Key 的连通性及权限；具体模型列表在实际使用的页签内拉取并由用户自行选择。更换地址时重新输入对应密钥；同一地址可保留已保存的 Key。 |
| Cursor ACP | 安装支持 `acp` 的 Cursor Agent CLI，并在 CLI 中完成登录。自动发现 Windows 用户的 `cursor-agent` 安装，也可指定包含原生入口或 `node.exe`、`index.js` 的安装目录。 |
| Codex ACP | 安装 Codex 的 ACP 适配器，并完成 Codex 登录。支持 `@agentclientprotocol/codex-acp` 的 npm 安装布局和包含适配器与 Codex 可执行文件的独立发行目录。单独安装 Codex 桌面应用不一定包含 ACP 适配器。[适配器及安装说明](https://github.com/agentclientprotocol/codex-acp) |

点击保存后，新请求使用选定的连接。ACP 的检测结果表示找到了本地启动文件；登录、额度、协议兼容性在发起对话时核对。模型计算和会话保留方式取决于相应的代理或 API 服务商。

## 通过本机代理连接 API

1. 在「设置 → 通用 AI」选择「OpenAI 兼容 API」，保持服务商的 API 基础地址不变。同一地址可以沿用已保存的 Key。
2. 在「网络代理」中选择「手动代理」，填入代理客户端实际监听的地址。例如 HTTP 端口可以填 `http://127.0.0.1:7890`，SOCKS5 端口可以填 `socks5://127.0.0.1:1080`。端口以本机代理软件为准。仅支持无需认证的代理，地址中不要写入账号、密码、路径或查询参数。
3. 点击「检测可用性」检查模型列表。检测只使用草稿，确认后点击「保存 AI 连接」。改回「直连」并保存可关闭代理。

代理仅用于通用 AI 的远程 HTTPS API 请求。本机回环地址始终直连。代理负责解析目标域名，客户端仍校验模型服务的 TLS 证书。代理故障时不会自动改走直连。若连接失败，请先检查代理客户端是否启动、端口和协议是否匹配。Cursor、Codex、伙伴专用连接和工坊独立渠道保留各自的网络设置。

页签包自带请求代码。使用代理前请配套更新到宿主 1.1.0、虚拟伙伴 1.8.0 和桌宠工坊 0.2.0，按需更新实际使用的页签。虚拟伙伴 1.8.0 沿用 `dataSchema: 2`，不能直接替换仍在使用 `dataSchema: 1` 的旧伙伴数据。旧版通用 AI 配置默认直连。启用代理后使用配置格式 2，旧版客户端会拒绝读取该配置，以免意外直连。在新宿主改回直连并保存后，配置恢复为兼容的格式 1。

**虚拟伙伴。** 在「伙伴设置 → 模型连接 → 连接来源」选「跟随 MokuDesk 通用 AI」。私聊使用本轮的人格、历史与相关记忆，外出拟稿继续只用选中的公开资料和来评。已有的伙伴专用 API 和 DSH 可以随时切回。更新页签后保留原来的连接选择。

**数据与执行。** 配置位于当前宿主数据根的 `config/ai/settings.json`，密钥由当前 Windows 用户的 DPAPI 保护。模块调用共享的 Python 推理接口，界面只读取提供方、就绪状态等显示信息。ACP 每轮启动独立进程，在临时目录中创建新会话，使用 Cursor 的 ask 或 Codex 的 read-only 模式；MokuDesk 客户端拒绝文件、终端和权限请求。代理自身沿用它的账号和保留策略。[ACP v1 协议](https://agentclientprotocol.com/protocol/v1/initialization)

## 在页签中调用

宿主 worker 的 `ai.settings.get` 返回当前提供方、模型、就绪状态和 `proxyUrl`。`ai.settings.test` 用草稿检测连通性，不落盘。`ai.settings.save` 保存用户提交的选择。两者在 API 模式下均接受 `proxyUrl`，省略时沿用已存值，空字符串表示直连。切换 ACP 时保留已保存的 API 代理。宿主启动页签 worker 时，将同一配置目录传入 `OPENDESK_AI_CONFIG_DIR`。页签为自己的界面提供具名业务方法，并在 Python 端调用共享客户端。

```python
from opendesk_worker.ai import SharedAI

def answer(text, on_delta, cancelled):
    messages = [{"role": "user", "content": text}]
    return SharedAI().reply(messages, on_delta, cancelled)
```

`on_delta` 接收新增文本，`cancelled` 是本轮的 `threading.Event`，返回值为完整答复。各页签自行组装历史上下文。需要在用户确认或排队时固定连接的操作，可用 `target()` 记录提供方与配置修订号，在调用时传入 `expected_target`。配置已变更时会返回 `CONNECTION_CHANGED`。

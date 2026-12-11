# 通用 AI 连接与代理配置

在 MokuDesk「设置 → 通用 AI」配置一次连接，所有兼容插件即可直接共享，无需四处粘贴 API Key。

---

## 1. 支持的三种连接方式

- **OpenAI 兼容 API**
  - 填写基础地址与 API Key（无需在此锁死单一模型，具体模型可在各页签随时切换）。
  - 支持点击「检测可用性」或保存时自动探测连通性与模型目录。
  - 同地址可沿用已保存 Key；更换地址需重新输入对应密钥。
- **Cursor ACP**
  - 自动探测本机已登录的 `cursor-agent` 安装目录，也可手动指定原生入口。
- **Codex ACP**
  - 支持 `@agentclientprotocol/codex-acp` npm 布局或独立发行目录（详见 [codex-acp](https://github.com/agentclientprotocol/codex-acp)）。

> ACP 检测仅确认本地可执行文件存在；账号登录与额度在实际对话时核验。

---

## 2. 通过本机代理连接 API

- **配置步骤**
  1. 在「设置 → 通用 AI」选择「OpenAI 兼容 API」，保持服务商地址不变。
  2. 在「网络代理」选「手动代理」，填入代理监听地址（如 `http://127.0.0.1:7890` 或 `socks5://127.0.0.1:1080`）。
  3. 点击「检测可用性」确认拉取模型成功，再点击「保存 AI 连接」。
- **代理约束与安全行为**
  - 仅支持本机免认证代理，地址内不得包含账号、密码、路径或查询参数。
  - 代理仅作用于远程 HTTPS API；本机回环地址始终直连。
  - 代理故障时绝不静默降级直连，避免意外暴露网络出口；改回「直连」并保存即可关闭。
  - 开启代理后自动升至配置格式 2，旧版未适配插件会明确拒绝读取而非静默绕过代理。

---

## 3. 数据隔离与执行安全

- **配置与密钥**
  - 配置文件保存在 `<data_root>/config/ai/settings.json`，不含明文密钥。
  - API Key 由当前 Windows 用户 DPAPI 加密保护。
- **ACP 执行边界**
  - 每轮启动独立进程，在空临时目录创建新会话（Cursor 使用 `ask`、Codex 使用 `read-only`）。
  - MokuDesk 宿主拒绝 ACP 发起的文件读写、终端执行与提权请求。
- **在虚拟伙伴中使用**
  - 前往「伙伴设定 → 模型连接 → 连接来源」，选择「跟随 MokuDesk 通用 AI」即可生效。

---

## 4. 在自研插件中调用

宿主启动模块 worker 时自动注入 `OPENDESK_AI_CONFIG_DIR`，Python 端直接复用共享客户端：

```python
from opendesk_worker.ai import SharedAI

def answer(text, on_delta, cancelled):
    messages = [{"role": "user", "content": text}]
    return SharedAI().reply(messages, on_delta, cancelled)
```

- `on_delta` 接收流式增量文本，`cancelled` 为本轮 `threading.Event`，返回值为完整答复。
- 需防并发切换连接时，可用 `target()` 捕获当前提供方与修订号并传入 `expected_target`。

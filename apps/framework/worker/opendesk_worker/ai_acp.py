"""Read-only ACP v1 conversations with locally installed Cursor Agent or Codex ACP."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import tempfile

from .ai_errors import AiError
from ._windows_process_tree import WindowsProcessTree


TIMEOUT = 120
FRAME_LIMIT = 512 * 1024
WIRE_LIMIT = 4 * 1024 * 1024
REPLY_LIMIT = 8192


@dataclass(frozen=True)
class _Launch:
    command: tuple[str, ...]
    codex_binary: str | None = None


def _root(name):
    value = os.environ.get(name, '')
    return Path(value) if value and Path(value).is_absolute() else None


def _cursor(base):
    flags = ('--disable-auto-update', '--mode', 'ask', 'acp')
    for name in ('cursor-agent.exe', 'agent.exe'):
        if (base / name).is_file():
            return _Launch((str(base / name), *flags))
    folders = [base]
    versions = base / 'versions'
    if versions.is_dir():
        folders += sorted((d for d in versions.iterdir() if d.is_dir() and re.fullmatch(
            r'\d{4}\.\d{1,2}\.\d{1,2}(?:-\d{2}-\d{2}-\d{2})?-[0-9a-f]+', d.name)), reverse=True)
    for folder in folders:
        if (folder / 'node.exe').is_file() and (folder / 'index.js').is_file():
            return _Launch((str(folder / 'node.exe'), str(folder / 'index.js'), *flags))
    return None


def _codex(base):
    programs = _root('ProgramFiles')
    # Official global prefix, or the package directory itself. A custom
    # prefix may also have a colocated node.exe (e.g. a portable install).
    package = base if base.name == 'codex-acp' and base.parent.name == '@agentclientprotocol' else (
        base / 'node_modules/@agentclientprotocol/codex-acp')
    entry = package / 'dist/index.js'
    if entry.is_file():
        nodes = [base / 'node.exe']
        if programs:
            nodes.append(programs / 'nodejs/node.exe')
        for node in nodes:
            if node.is_file():
                return _Launch((str(node), str(entry)))
    adapter, cli = base / 'codex-acp-x64-windows.exe', base / 'codex.exe'
    if adapter.is_file() and cli.is_file():
        return _Launch((str(adapter),), str(cli))
    return None


def _launch(agent, directory=None):
    if agent not in ('cursor', 'codex'):
        raise AiError('INVALID_AGENT', '未知的本地 ACP 代理。')
    if os.name != 'nt':
        return None
    if directory is not None:
        if not isinstance(directory, str) or not directory or '\0' in directory:
            return None
        base = Path(directory)
        if not base.is_absolute() or not base.is_dir():
            return None
        return _cursor(base) if agent == 'cursor' else _codex(base)
    local = _root('LOCALAPPDATA')
    if agent == 'cursor':
        return _cursor(local / 'cursor-agent') if local else None
    roaming = _root('APPDATA')
    result = _codex(roaming / 'npm') if roaming else None
    return result or (_codex(local / 'MokuDesk/agents/codex-acp') if local else None)


def acp_available(agent: str, directory: str | None = None) -> bool:
    """Inspect official installation layouts without launching or authenticating."""
    try:
        return _launch(agent, directory) is not None
    except OSError:
        return False


def _environment(agent, launch):
    # Existing account login belongs to the agent. Do not forward arbitrary
    # Node preload options, override commands, MCP definitions or API traces.
    names = ('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'LOCALAPPDATA', 'APPDATA',
             'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData', 'USERPROFILE',
             'HOME', 'HOMEDRIVE', 'HOMEPATH', 'TEMP', 'TMP', 'PATH',
             'HTTPS_PROXY', 'HTTP_PROXY', 'NO_PROXY')
    env = {k: os.environ[k] for k in names if k in os.environ}
    if agent == 'codex':
        env.update(INITIAL_AGENT_MODE='read-only', NO_BROWSER='1',
                   CODEX_CONFIG=json.dumps({'sandbox_mode': 'read-only', 'approval_policy': 'never',
                                            'web_search': 'disabled', 'features': {'shell_tool': False},
                                            'mcp_servers': {}, 'hooks': {}}))
        if launch.codex_binary:
            env['CODEX_PATH'] = launch.codex_binary
    return env


def _prompt(messages):
    if (not isinstance(messages, list) or not messages or len(messages) > 256
            or any(not isinstance(m, dict) or set(m) != {'role', 'content'}
                   or m['role'] not in ('user', 'assistant', 'system') or not isinstance(m['content'], str)
                   for m in messages) or messages[-1]['role'] != 'user'):
        raise AiError('INVALID_CONTEXT', '本地代理仅接受以用户消息结尾的文本对话。')
    # ACP has one user prompt and no system role. A fixed prefix also keeps
    # leading slash commands in the user's message from entering command mode.
    text = ('请按给定角色和上下文完成最后一条用户消息，只返回文字，无需调用工具。\n'
            + json.dumps(messages, ensure_ascii=False, separators=(',', ':')))
    try:
        if len(text.encode('utf-8')) <= 192 * 1024:
            return text
    except UnicodeEncodeError:
        raise AiError('INVALID_CONTEXT', '本轮消息含有无效字符。') from None
    raise AiError('CONTEXT_LIMIT', '本轮上下文过长，请缩短消息或新建话题。')


def _malformed():
    return AiError('ACP_PROTOCOL', '本地代理返回无效的 ACP 消息，请检查代理版本。')


class _Session:
    def __init__(self, process, mode, on_delta, cancelled):
        self.process = process
        self.mode = mode
        self.on_delta = on_delta
        self.cancelled = cancelled
        self.session_id = None
        self.request_id = 0
        self.received = 0
        self.fragments = []
        self.length = 0

    def send(self, **fields):
        data = json.dumps({'jsonrpc': '2.0', **fields}, ensure_ascii=False).encode('utf-8') + b'\n'
        self.process.stdin.write(data)

    def update(self, params, prompting):
        if self.session_id is not None and params.get('sessionId') != self.session_id:
            raise _malformed()
        update = params.get('update')
        if not isinstance(update, dict) or not isinstance(update.get('sessionUpdate'), str):
            raise _malformed()
        kind = update['sessionUpdate']
        if kind in ('tool_call', 'tool_call_update'):
            raise AiError('ACP_TOOL_DENIED', '本地代理尝试使用工具，已停止本轮纯文本对话。')
        if kind == 'current_mode_update' and update.get('currentModeId') != self.mode:
            raise AiError('ACP_MODE', '本地代理退出只读模式，本轮已停止。')
        if kind != 'agent_message_chunk':
            return
        block = update.get('content')
        if not prompting or not isinstance(block, dict) or block.get('type') != 'text':
            raise _malformed()
        text = block.get('text')
        if not isinstance(text, str) or re.search(r'[\ud800-\udfff]', text):
            raise _malformed()
        self.length += len(text)
        if self.length > REPLY_LIMIT:
            raise AiError('API_LIMIT', '本地代理回复过长，本轮已停止。')
        if text and not self.cancelled.is_set():
            self.fragments.append(text)
            self.on_delta(text)

    async def request(self, method, params):
        self.request_id += 1
        self.send(id=self.request_id, method=method, params=params)
        await self.process.stdin.drain()
        while True:
            try:
                line = await self.process.stdout.readline()
                if not line:
                    raise AiError('ACP_DISCONNECTED', '本地代理提前退出，请检查 CLI 登录状态和版本。')
                self.received += len(line)
                if self.received > WIRE_LIMIT:
                    raise AiError('API_LIMIT', '本地代理输出超过单轮上限。')
                msg = json.loads(line)
            except (ValueError, RecursionError):
                raise _malformed() from None
            if not isinstance(msg, dict) or msg.get('jsonrpc') != '2.0':
                raise _malformed()
            if 'method' in msg:
                if 'id' in msg:
                    if msg['method'] == 'session/request_permission':
                        self.send(id=msg['id'], result={'outcome': {'outcome': 'cancelled'}})
                    else:
                        self.send(id=msg['id'], error={'code': -32601, 'message': 'Client capability unavailable'})
                    await self.process.stdin.drain()
                    raise AiError('ACP_TOOL_DENIED', '本地代理请求了额外能力，本轮已停止。')
                if msg['method'] == 'session/update':
                    if not isinstance(msg.get('params'), dict):
                        raise _malformed()
                    self.update(msg['params'], method == 'session/prompt')
                continue
            if type(msg.get('id')) is not int or msg['id'] != self.request_id:
                raise _malformed()
            if 'error' in msg:
                error = msg['error']
                if isinstance(error, dict) and error.get('code') == -32000:
                    raise AiError('ACP_AUTH', '本地代理需要登录，请在对应 CLI 完成登录后重试。')
                raise AiError('ACP_REQUEST', f'本地代理未完成 {method}，请检查 CLI 登录、额度和只读模式支持。')
            if not isinstance(msg.get('result'), dict):
                raise _malformed()
            return msg['result']

    async def turn(self, directory, prompt):
        info = await self.request('initialize', {'protocolVersion': 1, 'clientCapabilities': {},
                                                 'clientInfo': {'name': 'opendesk', 'version': '1'}})
        if type(info.get('protocolVersion')) is not int or info['protocolVersion'] != 1:
            raise AiError('ACP_VERSION', '此代理不支持所需的 ACP v1，请检查 CLI 版本。')
        result = await self.request('session/new', {'cwd': directory, 'mcpServers': []})
        self.session_id = result.get('sessionId')
        if not isinstance(self.session_id, str) or not self.session_id.strip() or len(self.session_id) > 512:
            raise _malformed()
        await self.request('session/set_mode', {'sessionId': self.session_id, 'modeId': self.mode})
        result = await self.request('session/prompt', {'sessionId': self.session_id,
                                                       'prompt': [{'type': 'text', 'text': prompt}]})
        if result.get('stopReason') == 'cancelled':
            raise AiError('CANCELLED', '本地代理已取消本轮。')
        reply = ''.join(self.fragments)
        if result.get('stopReason') != 'end_turn' or not reply.strip():
            raise AiError('ACP_INCOMPLETE', '本地代理未确认完成文本回答。')
        return reply


async def _run(agent, launch, directory, prompt, on_delta, cancelled):
    windows = os.name == 'nt'
    proc = await asyncio.create_subprocess_exec(*launch.command, cwd=directory, env=_environment(agent, launch),
                                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                                limit=FRAME_LIMIT, start_new_session=not windows,
                                                creationflags=0x08000004 if windows else 0)
    tree = task = None
    try:
        if windows:
            tree = WindowsProcessTree(proc._transport.get_extra_info('subprocess'))
        session = _Session(proc, 'ask' if agent == 'cursor' else 'read-only', on_delta, cancelled)
        task = asyncio.create_task(session.turn(directory, prompt))
        deadline = asyncio.get_running_loop().time() + TIMEOUT
        while not cancelled.is_set():
            if asyncio.get_running_loop().time() >= deadline:
                raise AiError('API_TIMEOUT', '等待本地代理回复超时，已停止本轮。')
            done, _ = await asyncio.wait([task], timeout=.05)
            if done and not cancelled.is_set():
                return task.result()
        if session.session_id and not proc.stdin.is_closing():
            session.send(method='session/cancel', params={'sessionId': session.session_id})
            # Give the provider a bounded opportunity to interrupt its remote
            # turn before stopping the entire owned process tree locally.
            await asyncio.wait([task], timeout=.5)
        raise AiError('CANCELLED', '已停止本地代理回复。')
    finally:
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        try:
            if tree is not None:
                tree.finish()
            elif windows:
                proc.kill()  # Suspended process could not be assigned to its job.
            else:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass  # This child group has already exited.
        finally:
            if tree is not None:
                tree.close()
            proc.stdin.close()
            await asyncio.wait_for(proc.wait(), timeout=5)


def reply_acp(agent: str, messages: list[dict], on_delta, cancelled, directory: str | None = None) -> str:
    """Send one explicit text request; the external agent owns its account and logs."""
    if cancelled.is_set():
        raise AiError('CANCELLED', '已停止本地代理回复。')
    prompt = _prompt(messages)
    try:
        launch = _launch(agent, directory)
        if launch is None:
            raise AiError('ACP_NOT_INSTALLED', '未找到所选 ACP 代理，请按本地 AI 使用说明安装对应 CLI 或适配器。')
        with tempfile.TemporaryDirectory(prefix='opendesk-acp-') as directory:
            return asyncio.run(_run(agent, launch, directory, prompt, on_delta, cancelled))
    except (OSError, TimeoutError):
        raise AiError('ACP_PROCESS', '本地代理进程或临时目录操作失败，请检查安装和本机权限。') from None

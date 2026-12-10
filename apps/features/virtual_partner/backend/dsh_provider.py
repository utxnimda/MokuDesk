"""Single-turn, text-only inference using the official DSH Windows x64 runtime."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import tempfile
import threading
import time

from .api_profiles import ProviderError

RUNTIME_VERSION = '0.2.3a3'
RUNTIME_NAME = 'deepseek-harness-sdk-runtime-win-x64.exe'
RUNTIME_SHA256 = '631e23c0a8c37095456192dbfdfccc0c0f73e7db551f37b145bd82720737d755'
RUNTIME_ENV = 'OPENDESK_PARTNER_DSH_RUNTIME'
BRIDGE = Path(__file__).with_name('dsh_inference.cjs')

# A fresh custom profile has no bundle layers, agent loop, tools, session
# store, retries or telemetry. An empty model catalog disables discovery.
PROFILE_PATCH = """- insert:
    - name: '@deepseek-ai/dsh-llm'
    - name: '@deepseek-ai/dsh-deepseek-auth'
    - name: '@deepseek-ai/dsh-llm-deepseek-api-key'
      config:
        models: []
    - name: './dsh_inference.cjs'
"""


def _runtime():
    setting = os.environ.get(RUNTIME_ENV)
    if setting is not None:
        path = Path(setting)
    else:
        path = (Path(os.environ.get('LOCALAPPDATA', '')) / 'OpenDesk' / 'partner-dsh' / RUNTIME_VERSION
                / 'deepseek_harness_runtime' / 'runtime' / RUNTIME_NAME)
    if not path.is_absolute() or not path.is_file():
        raise ProviderError('DSH_RUNTIME', '找不到 DSH 运行时。请按使用说明安装 Windows x64 版 0.2.3a3，或检查 OPENDESK_PARTNER_DSH_RUNTIME。')
    try:
        with path.open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    except OSError:
        raise ProviderError('DSH_RUNTIME', '无法读取 DSH 运行时，请检查安装路径及其读取权限。') from None
    if digest != RUNTIME_SHA256:
        raise ProviderError('DSH_RUNTIME', 'DSH 运行时摘要不匹配，请使用官方 0.2.3a3 Windows x64 原生程序。')
    return path


def _prepare(root):
    profile = root / 'profiles' / 'partner'
    profile.mkdir(parents=True)
    (profile / 'package.json').write_text('{"name":"partner","private":true,"dsh":{"profile":{"bundles":[]}}}', 'utf-8')
    (profile / 'cordis.yml').write_text('[]', 'utf-8')
    (profile / 'cordis.patch.yml').write_text(PROFILE_PATCH, 'utf-8')
    shutil.copyfile(BRIDGE, profile / BRIDGE.name)


def _exchange(process, body, events):
    """Separate blocking pipe writes and reads from the cancellation owner."""
    try:
        with process.stdin:
            process.stdin.write(body)
        received = 0
        for line in iter(lambda: process.stdout.readline(65537), b''):
            received += len(line)
            if len(line) > 65536 or received > 2 * 1024 * 1024:
                events.put(ProviderError('API_LIMIT', 'DSH 返回的数据超过本轮上限。'))
                return
            value = json.loads(line)
            if not isinstance(value, dict):
                raise ValueError
            events.put(value)
    except (ValueError, OSError, RecursionError):
        events.put(ProviderError('DSH_PROTOCOL', 'DSH 通信中断或协议无效，请核对运行时版本。'))
    finally:
        events.put(None)


def _finish(event):
    kind = event.get('reason')
    if kind == 'stop':
        return
    status = event.get('status')
    if isinstance(status, int) and 100 <= status <= 599:
        raise ProviderError('API_HTTP', f'DSH 模型服务返回 HTTP {status}，请检查地址、Key 和账户权限。')
    code = event.get('code')
    if code == 'TIMEOUT':
        raise ProviderError('API_TIMEOUT', 'DSH 模型服务响应超时。')
    if code == 'TRANSPORT':
        raise ProviderError('API_NETWORK', '无法连接 DSH 模型服务，请检查网络和模型地址。')
    if kind == 'limit':
        raise ProviderError('API_LIMIT', 'DSH 返回的数据超过本轮上限。')
    if kind == 'error' and isinstance(code, str) and re.fullmatch('[A-Z0-9_]{1,64}', code):
        raise ProviderError('DSH_MODEL', f'DSH 模型请求失败（{code}），请检查 Messages 地址和模型。')
    raise ProviderError('API_INCOMPLETE', 'DSH 未正常完成文本回答，请检查模型是否支持 Messages 文本推理。')


def _run(executable, root, env, body, on_delta, cancelled, deadline):
    from .provider import MAX_REPLY, _check_active

    events = Queue()
    _check_active(cancelled, deadline)
    with subprocess.Popen([str(executable), '--profile', 'partner'], cwd=root, env=env,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)) as process:
        io_thread = threading.Thread(target=_exchange, args=(process, body, events), daemon=True)
        io_thread.start()
        chunks = []
        length = 0
        stopped = False
        try:
            while True:
                _check_active(cancelled, deadline)
                try:
                    event = events.get(timeout=.05)
                except Empty:
                    continue
                if isinstance(event, ProviderError):
                    raise event
                if event is None:
                    if stopped and chunks and ''.join(chunks).strip() and process.wait(timeout=3) == 0:
                        _check_active(cancelled, deadline)
                        return ''.join(chunks)
                    raise ProviderError('DSH_INCOMPLETE', 'DSH 运行时退出前未确认完整回复，请检查运行时版本与模型地址。')
                if stopped:
                    raise ProviderError('DSH_PROTOCOL', 'DSH 在结束后返回了额外内容。')
                if 'reason' in event:
                    _finish(event)
                    stopped = True
                    continue
                delta = event.get('delta')
                if not isinstance(delta, str) or re.search(r'[\ud800-\udfff]', delta):
                    raise ProviderError('DSH_PROTOCOL', 'DSH 返回的文本片段无效。')
                length += len(delta)
                if length > MAX_REPLY:
                    raise ProviderError('API_LIMIT', '回复过长，本轮已停止。')
                if delta:
                    chunks.append(delta)
                    on_delta(delta)
        finally:
            if process.poll() is None:
                process.kill()
            process.wait()
            io_thread.join()


def reply(base_url, model, key, messages, on_delta, cancelled):
    from .provider import REPLY_TIMEOUT, _check_active

    deadline = time.monotonic() + REPLY_TIMEOUT
    _check_active(cancelled, deadline)
    executable = _runtime()
    body = json.dumps({'model': model, 'messages': messages}, ensure_ascii=False).encode('utf-8')
    try:
        with tempfile.TemporaryDirectory(prefix='opendesk-partner-dsh-') as directory:
            root = Path(directory)
            _prepare(root)
            # The runtime should see neither host plugins, user cache, Node
            # preload options nor proxy/credential environment from other apps.
            env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR') if k in os.environ}
            env.update(dict.fromkeys(('LOCALAPPDATA', 'APPDATA', 'USERPROFILE', 'HOME', 'TEMP', 'TMP', 'DSH_HOME'), directory))
            env.update(DEEPSEEK_BASE_URL=base_url, DEEPSEEK_API_KEY=key)
            return _run(executable, root, env, body, on_delta, cancelled, deadline)
    except subprocess.TimeoutExpired:
        raise ProviderError('DSH_TIMEOUT', 'DSH 运行时未按时退出。') from None
    except OSError:
        raise ProviderError('DSH_RUNTIME', 'DSH 进程或临时目录操作失败，请检查运行时和本机临时目录权限。') from None

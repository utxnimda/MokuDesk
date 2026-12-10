"""Bounded OpenAI-compatible text transport for the host and local modules."""
from __future__ import annotations

from contextlib import contextmanager
import http.client
import io
import ipaddress
import json
import re
import select
import ssl
import time
from urllib.parse import urlsplit

from .ai_errors import AiError
from .ai_proxy import connect_tunnel, is_loopback, normalize_proxy_url


def _base_url(value: str) -> str:
    invalid = AiError('INVALID_ENDPOINT', '请填写 API 基础地址，例如 https://api.openai.com/v1。')
    if not isinstance(value, str) or len(value) > 2048 or not re.fullmatch(r'[!-~]+', value) or any(c in value for c in '\\?#'):
        raise invalid
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise invalid from None
    if not host or parsed.username is not None or parsed.scheme not in ('http', 'https') or port == 0:
        raise invalid
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is None and not re.fullmatch(r'[a-zA-Z0-9.-]+', host):
        raise invalid
    if parsed.scheme == 'http' and not is_loopback(host):
        raise AiError('INVALID_ENDPOINT', '远程模型地址需要 HTTPS，本机回环地址可以使用 HTTP。')
    if '%' in host or not re.fullmatch(r'[/a-zA-Z0-9._~-]*', parsed.path) or any(p in ('.', '..') for p in parsed.path.split('/')):
        raise invalid
    authority = f'[{host}]' if ':' in host else host
    if port is not None and port != (443 if parsed.scheme == 'https' else 80):
        authority += f':{port}'
    return f'{parsed.scheme}://{authority}{parsed.path.rstrip("/")}'


def _model(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r'[!-~]{1,256}', value):
        raise AiError('INVALID_MODEL', '请填写服务商提供的模型 ID。')
    return value


def _check_key(value):
    if value is not None and (not isinstance(value, str) or not re.fullmatch(r'[!-~]{0,8192}', value)):
        raise AiError('INVALID_KEY', 'Key 格式无效，请重新输入。')


MAX_REPLY = 8192
MAX_WIRE = 2 * 1024 * 1024
MAX_MODELS_BYTES = 1024 * 1024
MAX_MODEL_COUNT = 2000
CONNECT_TIMEOUT = 12
API_TEST_CONNECT_TIMEOUT = 6
API_TEST_TIMEOUT = 10
MODEL_LIST_TIMEOUT = 15
REPLY_TIMEOUT = 120


def _check_active(cancelled, deadline, action='模型回复'):
    if cancelled.is_set():
        raise AiError('CANCELLED', f'已停止{action}。')
    if time.monotonic() >= deadline:
        raise AiError('API_TIMEOUT', f'{action}超时，请稍后重试。')


class _ResponseInput(io.RawIOBase):
    """Supply HTTPResponse with cancellable reads, including its header and chunk framing reads."""

    def __init__(self, sock, check_active):
        self.sock = sock
        self.check_active = check_active

    def makefile(self, mode):
        return io.BufferedReader(self)

    def readable(self):
        return True

    def readinto(self, buffer):
        while True:
            self.check_active()
            try:
                return self.sock.recv_into(buffer)
            except (BlockingIOError, ssl.SSLWantReadError):
                select.select([self.sock], [], [], .1)
            except ssl.SSLWantWriteError:
                select.select([], [self.sock], [], .1)


@contextmanager
def api_connection(base_url, *, connect_timeout, proxy_url='', check_active=None):
    """Yield a connected origin connection. Callers supply origin-form request paths."""
    parsed = urlsplit(_base_url(base_url))
    proxy = normalize_proxy_url(proxy_url)
    host = '127.0.0.1' if parsed.scheme == 'http' and parsed.hostname.rstrip('.') == 'localhost' else parsed.hostname
    if check_active:
        check_active()
    # An explicit port prevents http.client from parsing the last IPv6 field as a port.
    if parsed.scheme == 'https':
        context = ssl.create_default_context()
        context.set_alpn_protocols(['http/1.1'])
        connection = http.client.HTTPSConnection(host, parsed.port or 443, timeout=connect_timeout, context=context)
    else:
        connection = http.client.HTTPConnection(host, parsed.port or 80, timeout=connect_timeout)
    try:
        if parsed.scheme == 'https' and proxy and not is_loopback(host):
            # A closed tunnel must never cause http.client to reconnect directly.
            connection.auto_open = False
            connection.sock = connect_tunnel(proxy, host, connection.port, connect_timeout, context, check_active)
        else:
            connection.connect()
        if check_active:
            check_active()
        yield connection
    finally:
        connection.close()


@contextmanager
def _api_response(base_url, method, path, headers, check_active, body=None, connect_timeout=CONNECT_TIMEOUT, *, proxy_url=''):
    try:
        with api_connection(base_url, connect_timeout=connect_timeout, proxy_url=proxy_url, check_active=check_active) as connection:
            connection.request(method, urlsplit(base_url).path.rstrip('/') + path, body, headers)
            connection.sock.setblocking(False)
            with http.client.HTTPResponse(_ResponseInput(connection.sock, check_active), method=method) as response:
                response.begin()
                check_active()
                if response.status in (401, 403):
                    raise AiError('API_HTTP', f'API Key 无效或没有访问权限（HTTP {response.status}），请检查密钥与余额。')
                if response.status == 404:
                    raise AiError('API_HTTP', '服务商未找到此接口路径（HTTP 404），请检查 API 基础地址（例如是否需要 /v1）。')
                if response.status == 429:
                    raise AiError('API_HTTP', '请求过于频繁或额度不足（HTTP 429），请检查账户配额或稍后重试。')
                if response.status != 200:
                    raise AiError('API_HTTP', f'模型服务返回 HTTP {response.status}，请检查地址、Key 和账户权限。')
                yield response
    except TimeoutError:
        check_active()
        raise AiError('API_TIMEOUT', '连接模型服务超时，请检查网络后重试。') from None
    except (http.client.HTTPException, OSError):
        check_active()
        raise AiError('API_NETWORK', '未收到完整响应，请检查网络和模型服务。') from None


def _events(response, cancelled, deadline):
    fields = []
    size = 0
    while True:
        _check_active(cancelled, deadline)
        line = response.readline(65537)
        _check_active(cancelled, deadline)
        if not line:
            raise AiError('API_INCOMPLETE', '模型连接已断开，未确认回答完成。')
        size += len(line)
        if size > MAX_WIRE or len(line) > 65536:
            raise AiError('API_LIMIT', '模型返回的数据超过本轮上限。')
        line = line.rstrip(b'\r\n')
        if not line and fields:
            yield b'\n'.join(fields)
            fields.clear()
        elif line.startswith(b'data:'):
            fields.append(line[5:].lstrip(b' '))


def _receive(response, on_delta, cancelled, deadline):
    chunks = []
    length = 0
    stopped = False
    invalid = AiError('API_PROTOCOL', '模型未返回有效的 Chat Completions 文本流。')
    for event in _events(response, cancelled, deadline):
        if event == b'[DONE]':
            text = ''.join(chunks)
            if not stopped or not text.strip():
                raise AiError('API_INCOMPLETE', '模型未返回完整的文本回答。')
            return text
        try:
            data = json.loads(event.decode('utf-8'))
        except (ValueError, RecursionError):
            raise invalid from None
        if not isinstance(data, dict) or data.get('error') is not None or not isinstance(data.get('choices'), list):
            raise invalid
        if not data['choices'] and stopped and isinstance(data.get('usage'), dict):
            continue
        if len(data['choices']) != 1 or not isinstance(data['choices'][0], dict) or stopped:
            raise invalid
        choice = data['choices'][0]
        delta = choice.get('delta')
        if choice.get('index') != 0 or not isinstance(delta, dict) or delta.get('role', 'assistant') != 'assistant' or delta.get('tool_calls') or delta.get('function_call'):
            raise invalid
        fragment = delta.get('content')
        if fragment is None or fragment == '':
            fragment = delta.get('refusal')
        if fragment is not None:
            if not isinstance(fragment, str) or re.search(r'[\ud800-\udfff]', fragment):
                raise invalid
            length += len(fragment)
            if length > MAX_REPLY:
                raise AiError('API_LIMIT', '回复过长，本轮已停止。')
            if fragment:
                chunks.append(fragment)
                on_delta(fragment)
        reason = choice.get('finish_reason')
        if reason is not None:
            if reason != 'stop':
                raise AiError('API_INCOMPLETE', '模型未正常完成文本回答。')
            stopped = True


def request_body(model, messages):
    if not isinstance(messages, list) or not messages or not all(
        isinstance(item, dict) and set(item) == {'role', 'content'}
        and item['role'] in ('system', 'user', 'assistant') and isinstance(item['content'], str)
        for item in messages
    ) or messages[-1]['role'] != 'user':
        raise AiError('INVALID_CONTEXT', '请提供以用户消息结尾的文本对话。')
    try:
        body = json.dumps({'model': model, 'messages': messages, 'stream': True}, ensure_ascii=False).encode('utf-8')
    except UnicodeEncodeError:
        raise AiError('INVALID_CONTEXT', '消息包含无效字符。') from None
    if len(body) > 192 * 1024:
        raise AiError('CONTEXT_LIMIT', '本轮上下文过长，请缩短消息或新建话题。')
    return body


def reply_http(base_url, key, body, on_delta, cancelled, deadline, *, proxy_url=''):
    headers = {'Content-Type': 'application/json', 'Accept': 'text/event-stream', 'Authorization': 'Bearer ' + key}
    with _api_response(base_url, 'POST', '/chat/completions', headers,
                       lambda: _check_active(cancelled, deadline), body, proxy_url=proxy_url) as response:
        if response.headers.get_content_type() != 'text/event-stream':
            raise AiError('API_PROTOCOL', '此地址未返回 Chat Completions 流式响应。')
        return _receive(response, on_delta, cancelled, deadline)


def list_models_http(base_url, key, cancelled, deadline, *, connect_timeout=CONNECT_TIMEOUT, proxy_url='') -> list[str]:
    headers = {'Accept': 'application/json', 'Authorization': 'Bearer ' + key}
    check = lambda: _check_active(cancelled, deadline, '模型列表查询')
    with _api_response(base_url, 'GET', '/models', headers, check, connect_timeout=connect_timeout, proxy_url=proxy_url) as response:
        limit_err = AiError('API_LIMIT', '服务商返回的模型列表过大，请手动填写模型 ID。')
        if response.length is not None and response.length > MAX_MODELS_BYTES:
            raise limit_err
        raw = response.read(MAX_MODELS_BYTES + 1)
        if len(raw) > MAX_MODELS_BYTES:
            raise limit_err
        invalid = AiError('API_PROTOCOL', '服务商未返回有效的模型列表，请检查接口或手动填写模型 ID。')
        if response.length not in (None, 0):
            raise invalid
        try:
            data = json.loads(raw.decode('utf-8'))
        except (ValueError, RecursionError):
            raise invalid from None
        if not isinstance(data, dict) or data.get('error') is not None or not isinstance(data.get('data'), list):
            raise invalid
        rows = data['data']
        if len(rows) > MAX_MODEL_COUNT:
            raise limit_err
        models: dict[str, None] = {}
        for row in rows:
            if not isinstance(row, dict):
                raise invalid
            try:
                models[_model(row.get('id'))] = None
            except AiError:
                raise invalid from None
        return list(models)

"""Authenticated AcFun account binding (DPAPI), content discovery, banana throwing, comments, and moment posting."""
from __future__ import annotations

import base64
from http.cookies import SimpleCookie
import http.client
import ipaddress
import json
import os
from pathlib import Path
from queue import Empty, Queue
import random
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlencode, urlsplit
from uuid import uuid4
import webbrowser

from opendesk_worker.ai_http import _ResponseInput
from opendesk_worker.ai_storage import MISSING, config_lock, read_json, write_json
from opendesk_worker.secrets import SecretStoreError, WindowsSecretStore

from . import compliance


_WWW_HOST = 'www.acfun.cn'
_SCAN_HOST = 'scan.acfun.cn'
_ID_HOST = 'id.app.acfun.cn'
_APP_HOST = 'api-ipv6.app.acfun.cn'
_ALLOWED_HOSTS = frozenset({_WWW_HOST, _SCAN_HOST, _ID_HOST, _APP_HOST})
_COVER_HOST_SUFFIXES = ('.acfun.cn', '.aixifan.com', '.kwimgs.com', '.kuaishouzt.com')
_AC_URL_RE = re.compile(r'(?ai:https://www\.acfun\.cn)/(v|a)/ac(\d{1,12})/?(?:\?[^#]*)?(?:#.*)?')
_CANONICAL_ACFUN_OPEN_RE = re.compile(r'^https://www\.acfun\.cn/(?:(?:v|a)/ac\d{1,12}|moment/am\d{1,16})$')
_COOKIE_VAL_RE = re.compile(r'^[!-~]{1,4096}$')
_TOKEN_RE = re.compile(r'^[A-Za-z0-9._~+/-]{8,512}={0,2}$')
_MAX_BYTES = 2 * 1024 * 1024
_MAX_COVER_BYTES = 180 * 1024
_TIMEOUT = 10
_DNS_SLOTS = threading.BoundedSemaphore(4)
_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'

_APP_DEVICE = {
    'market': 'appstore',
    'app_version': '6.79.1.635',
    'appVersion': '6.79.1.635',
    'product': 'ACFUN_APP',
    'sys_version': '17.0',
    'sys_name': 'ios',
    'origin': 'ios',
    'resolution': '1284x2778',
    'acPlatform': 'IPHONE',
    'productId': '2000',
    'deviceType': '0',
    'net': 'WIFI',
    'mod': 'iPhone13,4',
    'userAgent': 'AcFun/6.79.1 (iPhone; iOS 17.0; Scale/3.00)',
}

_DEFAULT_META = {
    'schemaVersion': 1,
    'credentialRef': None,
    'uid': None,
    'uname': '',
    'level': 0,
    'banana': 0,
    'bananaGold': 0,
    'autoBanana': False,
    'bananaCount': 1,
    'autoComment': False,
    'autoReply': False,
    'autoPost': False,
    'replyQuota': 2,
    'minScore': 4,
}


class AcfunAccountError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def format_duration_ms(ms: object) -> str:
    if type(ms) is not int or ms <= 0:
        return ''
    total_sec = ms // 1000
    mins, secs = divmod(total_sec, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f'{hours}:{mins:02d}:{secs:02d}'
    return f'{mins:02d}:{secs:02d}'


def parse_acfun_target(value: object) -> tuple[str, int] | None:
    """Parse ac12345 or https://www.acfun.cn/v/ac12345 or /a/ac12345 into (kind, numeric_id)."""
    if not isinstance(value, str) or len(value) > 2048:
        return None
    text = value.strip()
    m_url = _AC_URL_RE.fullmatch(text)
    if m_url:
        kind = 'article' if m_url.group(1).lower() == 'a' else 'video'
        return kind, int(m_url.group(2))
    if re.fullmatch(r'(?i:ac)\d{1,12}', text):
        return 'video', int(text[2:])
    return None


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    text = re.sub(r'<br\s*/?>', '\n', value, flags=re.I)
    text = re.sub(r'<[^>]{1,80}>', '', text)
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]', '', text).strip()
    return text[:limit]


def _remaining(deadline: float) -> float:
    rem = deadline - time.monotonic()
    if rem <= 0:
        raise TimeoutError
    return rem


def _public_addresses(host: str, deadline: float):
    if host not in _ALLOWED_HOSTS:
        raise AcfunAccountError('ACFUN_HOST', '拒绝访问非 AcFun 官方域名。')
    if not _DNS_SLOTS.acquire(blocking=False):
        raise AcfunAccountError('ACFUN_DNS', 'AcFun 域名解析繁忙，请稍后重试。')
    result: Queue = Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP))
        except OSError as exc:
            result.put(exc)
        finally:
            _DNS_SLOTS.release()

    threading.Thread(target=resolve, name='acfun-dns', daemon=True).start()
    try:
        addresses = result.get(timeout=_remaining(deadline))
    except Empty:
        raise TimeoutError from None
    if isinstance(addresses, OSError):
        raise addresses
    if not addresses:
        raise OSError('DNS returned no addresses')
    for _, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise AcfunAccountError('ACFUN_ADDRESS', 'AcFun 域名解析到了非公网地址，本次操作已中止。')
    return addresses


def _connect(host: str, deadline: float):
    last_err: OSError | None = None
    for family, socktype, protocol, _, addr in _public_addresses(host, deadline):
        with socket.socket(family, socktype, protocol) as raw:
            raw.settimeout(_remaining(deadline))
            try:
                raw.connect(addr)
            except OSError as exc:
                last_err = exc
                continue
            raw.settimeout(_remaining(deadline))
            return ssl.create_default_context().wrap_socket(raw, server_hostname=host)
    raise last_err or OSError('Unable to connect to AcFun')


def _read_json_response(response: http.client.HTTPResponse) -> tuple[dict, list[str]]:
    if response.status != 200:
        raise AcfunAccountError('ACFUN_HTTP', f'AcFun 返回 HTTP {response.status}，请稍后重试。')
    if response.getheader('Content-Encoding', 'identity').lower() != 'identity':
        raise AcfunAccountError('ACFUN_FORMAT', 'AcFun 返回了不支持的压缩响应。')
    if response.length is not None and response.length > _MAX_BYTES:
        raise AcfunAccountError('ACFUN_LIMIT', 'AcFun 返回内容超过安全读取上限。')
    raw = response.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise AcfunAccountError('ACFUN_LIMIT', 'AcFun 返回内容超过安全读取上限。')
    set_cookies = response.headers.get_all('Set-Cookie') or []
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        raise AcfunAccountError('ACFUN_FORMAT', '无法解析 AcFun 返回的 JSON 数据。') from None
    if not isinstance(parsed, dict):
        raise AcfunAccountError('ACFUN_FORMAT', 'AcFun 返回的数据结构异常。')
    return parsed, set_cookies


def _http_json(
    host: str,
    method: str,
    path: str,
    *,
    cookies: dict[str, str] | None = None,
    form: dict[str, object] | None = None,
    referer: str | None = 'https://www.acfun.cn/',
    extra_headers: dict[str, str] | None = None,
    timeout: float = _TIMEOUT,
) -> tuple[dict, list[str]]:
    if host not in _ALLOWED_HOSTS:
        raise AcfunAccountError('ACFUN_HOST', '拒绝访问非 AcFun 官方域名。')
    deadline = time.monotonic() + timeout
    headers = {
        'Accept': 'application/json',
        'Accept-Encoding': 'identity',
        'User-Agent': _USER_AGENT,
    }
    if referer:
        headers['Referer'] = referer
        headers['Origin'] = 'https://www.acfun.cn'
    if cookies:
        pairs = [f'{k}={v}' for k, v in cookies.items() if v]
        if pairs:
            headers['Cookie'] = '; '.join(pairs)
    if extra_headers:
        headers.update(extra_headers)
    body: bytes | None = None
    if form is not None:
        body = urlencode({k: str(v) for k, v in form.items()}).encode('utf-8')
        headers['Content-Type'] = 'application/x-www-form-urlencoded; charset=UTF-8'
    try:
        with _connect(host, deadline) as sock:
            conn = http.client.HTTPSConnection(host)
            conn.sock = sock
            try:
                sock.settimeout(_remaining(deadline))
                conn.request(method, path, body=body, headers=headers)
                sock.setblocking(False)
                with http.client.HTTPResponse(_ResponseInput(sock, lambda: _remaining(deadline)), method=method) as resp:
                    resp.begin()
                    parsed, set_cookies = _read_json_response(resp)
                _remaining(deadline)
                return parsed, set_cookies
            finally:
                conn.close()
    except TimeoutError:
        raise AcfunAccountError('ACFUN_TIMEOUT', '请求 AcFun 超时，请稍后重试。') from None
    except (OSError, http.client.HTTPException):
        raise AcfunAccountError('ACFUN_NETWORK', '未能连接 AcFun 或响应中断，请检查网络后重试。') from None


def _detect_image_mime(raw: bytes) -> str | None:
    if len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'image/webp'
    if raw.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if raw.startswith((b'GIF87a', b'GIF89a')):
        return 'image/gif'
    return None


def _extract_acfun_cover_url(row: dict) -> str:
    """Extract cover URL from AcFun video rank or article feed row (including nested coverImgInfo)."""
    for key in ('coverUrl', 'videoCover'):
        val = row.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    img_info = row.get('coverImgInfo')
    if isinstance(img_info, dict):
        thumb = img_info.get('thumbnailImageCdnUrl')
        if isinstance(thumb, str) and thumb.strip():
            return thumb.strip()
        for sub_key in ('thumbnailImage', 'smallSharedImage', 'originImage'):
            sub = img_info.get(sub_key)
            if isinstance(sub, dict) and isinstance(sub.get('cdnUrls'), list):
                for entry in sub['cdnUrls']:
                    if isinstance(entry, dict) and isinstance(entry.get('url'), str) and entry['url'].strip():
                        return entry['url'].strip()
    cdn_urls = row.get('coverCdnUrls')
    if isinstance(cdn_urls, list):
        for entry in cdn_urls:
            if isinstance(entry, dict) and isinstance(entry.get('url'), str) and entry['url'].strip():
                return entry['url'].strip()
    return ''


_GENERIC_ACFUN_COVER_MARKERS = (
    'SFRyjz5hd3-6FZJbu-UNNZjq-mEvAfi-YJnUJz.png',
    'cover_4229a15d1a703b38a41aade7b02a828f.png',
    'defaultAvatar',
)


def _is_generic_acfun_cover(url: str) -> bool:
    if not url:
        return True
    return any(marker in url for marker in _GENERIC_ACFUN_COVER_MARKERS)


def _acfun_cover_candidates(url: str, host: str) -> list[str]:
    """Prefer WebP/JPEG CDN-resized 480x270 thumbnails so large PNG covers shrink from ~280 KiB to ~25 KiB."""
    if host.endswith(('.aixifan.com', '.acfun.cn')):
        base = url.split('?', 1)[0]
        webp = f'{base}?imageView2/1/w/480/h/270/format/webp/q/80'
        jpg = f'{base}?imageView2/1/w/480/h/270/format/jpg/q/82'
        out = [webp, jpg]
        if url not in out:
            out.append(url)
        return out
    return [url]


def _download_acfun_cover_once(url: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return ''
    host = (parsed.hostname or '').lower()
    if not host or not any(host.endswith(suf) for suf in _COVER_HOST_SUFFIXES) or parsed.username is not None:
        return ''
    path = (parsed.path or '/') + (f'?{parsed.query}' if parsed.query else '')
    deadline = time.monotonic() + 6.0
    try:
        infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
        if not infos:
            return ''
        for _, _, _, _, addr in infos:
            ip = ipaddress.ip_address(addr[0])
            if not ip.is_global or ip.is_multicast or ip.is_reserved:
                return ''
        sock = None
        for family, socktype, protocol, _, addr in infos:
            raw_sock = socket.socket(family, socktype, protocol)
            raw_sock.settimeout(_remaining(deadline))
            try:
                raw_sock.connect(addr)
                sock = ssl.create_default_context().wrap_socket(raw_sock, server_hostname=host)
                break
            except OSError:
                raw_sock.close()
        if sock is None:
            return ''
        with sock:
            conn = http.client.HTTPSConnection(host, port=parsed.port)
            conn.sock = sock
            try:
                conn.request('GET', path, headers={
                    'User-Agent': _USER_AGENT,
                    'Referer': 'https://www.acfun.cn/',
                    'Accept': 'image/webp,image/jpeg,image/png,image/gif,*/*;q=0.5',
                    'Accept-Encoding': 'identity',
                })
                resp = conn.getresponse()
                if resp.status != 200:
                    return ''
                if resp.length is not None and resp.length > _MAX_COVER_BYTES:
                    return ''
                data = resp.read(_MAX_COVER_BYTES + 1)
                if not data or len(data) > _MAX_COVER_BYTES:
                    return ''
                mime = _detect_image_mime(data)
                if not mime:
                    return ''
                return f'data:{mime};base64,' + base64.b64encode(data).decode('ascii')
            finally:
                conn.close()
    except (OSError, http.client.HTTPException, TimeoutError):
        return ''


def fetch_acfun_cover_data_url(pic_url: object) -> str:
    """Safely download an AcFun cover thumbnail as a data: URL for CSP-safe inline display."""
    if not isinstance(pic_url, str):
        return ''
    url = pic_url.strip()
    if url.startswith('//'):
        url = 'https:' + url
    if url.startswith('http://'):
        url = 'https://' + url[7:]
    if not url.startswith('https://') or len(url) > 1024 or any(c in url for c in '\r\n '):
        return ''
    try:
        host = (urlsplit(url).hostname or '').lower()
    except ValueError:
        return ''
    if not host or not any(host.endswith(suf) for suf in _COVER_HOST_SUFFIXES):
        return ''
    for candidate in _acfun_cover_candidates(url, host):
        data_url = _download_acfun_cover_once(candidate)
        if data_url:
            return data_url
    return ''


def fetch_acfun_page_cover_url(ac_id: int, content_type: str = 'video') -> str:
    """Extract canonical cover URL from an AcFun /a/ac... or /v/ac... page when feed/target lacked one."""
    if type(ac_id) is not int or ac_id <= 0:
        return ''
    prefix = 'a' if content_type == 'article' else 'v'
    path = f'/{prefix}/ac{ac_id}'
    deadline = time.monotonic() + 8.0
    try:
        with _connect(_WWW_HOST, deadline) as sock:
            conn = http.client.HTTPSConnection(_WWW_HOST)
            conn.sock = sock
            try:
                conn.request('GET', path, headers={
                    'User-Agent': _USER_AGENT,
                    'Accept': 'text/html,application/xhtml+xml;q=0.9,*/*;q=0.8',
                    'Accept-Encoding': 'identity',
                })
                resp = conn.getresponse()
                if resp.status != 200:
                    return ''
                raw = resp.read(512 * 1024)
            finally:
                conn.close()
        html = raw.decode('utf-8', 'ignore')
        fallback_generic = ''
        for pattern in (
            r'"thumbnailImageCdnUrl"\s*:\s*"(https?://[^"]+)"',
            r'"coverUrl"\s*:\s*"(https?://[^"]+)"',
            r'"videoCover"\s*:\s*"(https?://[^"]+)"',
        ):
            for m in re.finditer(pattern, html):
                found = m.group(1).replace('\\u002F', '/').replace('\\/', '/')
                try:
                    host = (urlsplit(found).hostname or '').lower()
                except ValueError:
                    host = ''
                if not host or not any(host.endswith(suf) for suf in _COVER_HOST_SUFFIXES):
                    continue
                if not _is_generic_acfun_cover(found):
                    return found
                if not fallback_generic:
                    fallback_generic = found
        # For articles whose official cover is AcFun's generic placeholder, use the first real uploaded article image
        if content_type == 'article':
            for m in re.finditer(
                r'https?://(?:imgs\.aixifan\.com|tx-free-imgs\.acfun\.cn)/newUpload/[A-Za-z0-9_./-]+\.(?:png|jpe?g|webp)',
                html,
                flags=re.I,
            ):
                found = m.group(0)
                if not _is_generic_acfun_cover(found):
                    return found
        return fallback_generic
    except (OSError, http.client.HTTPException, TimeoutError, AcfunAccountError):
        return ''


def open_canonical_acfun_url(url: str) -> str:
    if not isinstance(url, str) or not _CANONICAL_ACFUN_OPEN_RE.fullmatch(url):
        raise AcfunAccountError('INVALID_TARGET', '仅允许打开规范的 AcFun 视频、文章或动态链接。')
    try:
        if os.name == 'nt' and hasattr(os, 'startfile'):
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            webbrowser.open(url, new=2)
    except OSError:
        raise AcfunAccountError('OPEN_FAILED', '未能唤起系统浏览器，请复制链接手动打开。') from None
    return url


def parse_acfun_cookie_header(raw: str) -> dict[str, str]:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 16384 or any(c in raw for c in '\r\n'):
        raise AcfunAccountError('INVALID_COOKIE', '请粘贴单行有效的 AcFun 浏览器 Cookie（需包含 acPasstoken 和 auth_key）。')
    text = raw.strip()
    if text.lower().startswith('cookie:'):
        text = text[7:].strip()
    found: dict[str, str] = {}
    for chunk in text.split(';'):
        part = chunk.strip()
        if '=' not in part:
            continue
        name, val = part.split('=', 1)
        name, val = name.strip(), val.strip().strip('"')
        if name in ('acPasstoken', 'auth_key', '_did', 'safety_id', 'ac_username', 'gid') and val:
            if not _COOKIE_VAL_RE.fullmatch(val):
                raise AcfunAccountError('INVALID_COOKIE', f'Cookie 中的 {name} 包含非法字符，请重新复制。')
            found[name] = val
    if not found.get('acPasstoken') or not found.get('auth_key'):
        raise AcfunAccountError('INVALID_COOKIE', 'Cookie 中缺少必需的 acPasstoken 或 auth_key 字段。')
    return found


def _extract_set_cookies(set_cookies: list[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for header in set_cookies:
        jar = SimpleCookie()
        try:
            jar.load(header)
        except Exception:
            continue
        for key in ('acPasstoken', 'auth_key', '_did', 'safety_id', 'gid'):
            if key in jar and jar[key].value:
                found[key] = jar[key].value
    return found


def _gen_app_token_header() -> str:
    """Protobuf{1:1, 2:'<13-digit ms timestamp>'} base64 header expected by AcFun app moment API."""
    ts = str(int(time.time() * 1000)).encode('ascii')
    raw = bytes([0x08, 0x01, 0x12, len(ts)]) + ts
    return base64.b64encode(raw).decode('ascii')


def _map_acfun_error(code: object, action: str, msg: object = '') -> AcfunAccountError:
    c = code if type(code) is int else -1
    known = {
        -1: ('ACFUN_AUTH', 'AcFun 登录状态无效或已过期，请前往「设定与连接」重新扫码或更新 Cookie。'),
        100: ('ACFUN_AUTH', 'AcFun 未登录或凭据已失效，请重新登录。'),
        401: ('ACFUN_AUTH', 'AcFun 登录态已过期，请重新扫码或更新 Cookie。'),
        100400002: ('ACFUN_QR_EXPIRED', 'AcFun 二维码已过期，请刷新重新扫码。'),
        100400004: ('ACFUN_QR_CANCELLED', '已在手机端取消扫码登录。'),
        104002: ('ACFUN_ALREADY', '已经给这条稿件投过香蕉了。'),
        104001: ('ACFUN_NO_BANANA', '当前账号香蕉余额不足。'),
        102003: ('ACFUN_COMMENT_CLOSED', '该稿件评论区已关闭或禁止回复。'),
    }
    if c in known:
        return AcfunAccountError(*known[c])
    return AcfunAccountError('ACFUN_REMOTE', f'AcFun {action}失败（代码 {c}），请检查登录状态或稍后重试。')


class AcfunAccount:
    """Manages AcFun login (DPAPI secrets), discovery, throwing bananas, comments/replies, and posting moments."""

    def __init__(self, directory: Path, *, vault=None):
        self._root = Path(directory)
        self._file = self._root / 'acfun-account.json'
        self._lock = self._root / 'acfun-account.lock'
        self._vault = vault if vault is not None else WindowsSecretStore(
            self._root / 'credentials', 'opendesk.virtual-partner.acfun'
        )

    def _read_meta(self) -> dict:
        data = read_json(self._file, 64 * 1024)
        if data is MISSING:
            return dict(_DEFAULT_META)
        if not isinstance(data, dict) or data.get('schemaVersion') != 1:
            raise AcfunAccountError('ACFUN_CONFIG', 'acfun-account.json 格式无效，原文件已保留。')
        merged = dict(_DEFAULT_META)
        merged.update({k: data[k] for k in _DEFAULT_META if k in data})
        return merged

    def _write_meta(self, meta: dict) -> None:
        write_json(self._file, meta)

    def _read_cookies(self, meta: dict) -> dict[str, str]:
        ref = meta.get('credentialRef')
        if not ref or not self._vault.has(ref):
            raise AcfunAccountError('ACFUN_NOT_LOGGED_IN', '请先在「设定与连接 → AcFun 账号」扫码登录或绑定 Cookie。')
        try:
            raw = self._vault.get(ref)
            parsed = json.loads(raw)
        except (SecretStoreError, OSError, ValueError):
            raise AcfunAccountError('ACFUN_KEY_UNAVAILABLE', '无法解密已保存的 AcFun 凭据，请重新登录。') from None
        if not isinstance(parsed, dict) or not parsed.get('acPasstoken') or not parsed.get('auth_key'):
            raise AcfunAccountError('ACFUN_KEY_UNAVAILABLE', '已保存的 AcFun 凭据不完整，请重新登录。')
        return {k: str(parsed[k]) for k in ('acPasstoken', 'auth_key', '_did', 'safety_id', 'gid') if parsed.get(k)}

    def _optional_cookies(self) -> dict[str, str] | None:
        try:
            with config_lock(self._lock):
                meta = self._read_meta()
                return self._read_cookies(meta)
        except AcfunAccountError:
            return None

    def _require_cookies(self) -> tuple[dict[str, str], dict]:
        with config_lock(self._lock):
            meta = self._read_meta()
            cookies = self._read_cookies(meta)
            return cookies, meta

    def _public_from(self, meta: dict) -> dict:
        ref = meta.get('credentialRef')
        logged_in = bool(ref and self._vault.has(ref) and meta.get('uid'))
        return {
            'loggedIn': logged_in,
            'uid': meta['uid'] if logged_in else None,
            'uname': meta['uname'] if logged_in else '',
            'level': int(meta.get('level', 0)) if logged_in else 0,
            'banana': int(meta.get('banana', 0)) if logged_in else 0,
            'bananaGold': int(meta.get('bananaGold', 0)) if logged_in else 0,
            'autoActions': {
                'autoBanana': bool(meta.get('autoBanana')),
                'bananaCount': max(1, min(5, int(meta.get('bananaCount', 1)))),
                'autoComment': bool(meta.get('autoComment')),
                'autoReply': bool(meta.get('autoReply')),
                'autoPost': bool(meta.get('autoPost')),
                'replyQuota': max(1, min(3, int(meta.get('replyQuota', 2)))),
                'minScore': max(1, min(5, int(meta.get('minScore', 4)))),
            },
        }

    def _fetch_personal_info(self, cookies: dict[str, str]) -> dict:
        res, _ = _http_json(_WWW_HOST, 'GET', '/rest/pc-direct/user/personalInfo', cookies=cookies)
        if res.get('result') != 0 or not isinstance(res.get('info'), dict):
            raise _map_acfun_error(res.get('result'), '核验登录态')
        info = res['info']
        uid = info.get('userId')
        if type(uid) is not int or uid <= 0:
            try:
                uid = int(cookies.get('auth_key', '0'))
            except ValueError:
                uid = 0
        if uid <= 0:
            raise AcfunAccountError('ACFUN_AUTH', 'AcFun 登录态无效，请重新扫码或更新 Cookie。')
        return {
            'uid': uid,
            'uname': _clean_text(info.get('userName'), 64) or f'ACER {uid}',
            'level': int(info['level']) if type(info.get('level')) is int else 0,
            'banana': int(info['banana']) if type(info.get('banana')) is int else 0,
            'bananaGold': int(info['bananaGold']) if type(info.get('bananaGold')) is int else 0,
        }

    def public(self, *, refresh: bool = False) -> dict:
        with config_lock(self._lock):
            meta = self._read_meta()
            if not refresh or not meta.get('credentialRef') or not self._vault.has(meta['credentialRef']):
                return self._public_from(meta)
            cookies = self._read_cookies(meta)
        info = self._fetch_personal_info(cookies)
        with config_lock(self._lock):
            meta = self._read_meta()
            meta.update(info)
            self._write_meta(meta)
            return self._public_from(meta)

    def auto_policy(self) -> dict:
        view = self.public(refresh=False)
        return {'loggedIn': view['loggedIn'], **view['autoActions']}

    def configure_auto(self, params: dict) -> dict:
        with config_lock(self._lock):
            meta = self._read_meta()
            for key in ('autoBanana', 'autoComment', 'autoReply', 'autoPost'):
                if key in params:
                    if type(params[key]) is not bool:
                        raise AcfunAccountError('INVALID_PARAMS', f'{key} 必须是布尔值。')
                    meta[key] = params[key]
            if 'bananaCount' in params:
                cnt = params['bananaCount']
                if type(cnt) is not int or not (1 <= cnt <= 5):
                    raise AcfunAccountError('INVALID_PARAMS', '单次投香蕉数量必须在 1 到 5 根之间。')
                meta['bananaCount'] = cnt
            if 'replyQuota' in params:
                q = params['replyQuota']
                if type(q) is not int or not (1 <= q <= 3):
                    raise AcfunAccountError('INVALID_PARAMS', '每轮最多回复条数必须在 1 到 3 之间。')
                meta['replyQuota'] = q
            if 'minScore' in params:
                s = params['minScore']
                if type(s) is not int or not (1 <= s <= 5):
                    raise AcfunAccountError('INVALID_PARAMS', '最低触发评分必须在 1 到 5 之间。')
                meta['minScore'] = s
            self._write_meta(meta)
            return self._public_from(meta)

    def _verify_and_store_cookies(self, cookies: dict[str, str]) -> dict:
        info = self._fetch_personal_info(cookies)
        cookies = dict(cookies)
        cookies.setdefault('auth_key', str(info['uid']))
        cookies.setdefault('_did', 'web_' + uuid4().hex[:16])
        cookies.setdefault('gid', 'DFP' + (uuid4().hex + uuid4().hex)[:61].upper())
        payload = json.dumps(cookies, ensure_ascii=False)
        with config_lock(self._lock):
            meta = self._read_meta()
            old_ref = meta.get('credentialRef')
            try:
                new_ref = self._vault.put(payload)
            except (SecretStoreError, OSError):
                raise AcfunAccountError('ACFUN_KEY_UNAVAILABLE', 'Windows 无法加密保存 AcFun 凭据。') from None
            meta['credentialRef'] = new_ref
            meta.update(info)
            try:
                self._write_meta(meta)
            except Exception:
                try:
                    self._vault.delete(new_ref)
                except Exception:
                    pass
                raise
            if old_ref and old_ref != new_ref:
                try:
                    self._vault.delete(old_ref)
                except (SecretStoreError, OSError):
                    pass
            return self._public_from(meta)

    def start_qr_login(self) -> dict:
        res, _ = _http_json(
            _SCAN_HOST,
            'GET',
            f'/rest/pc-direct/qr/start?type=WEB_LOGIN&_={int(time.time() * 1000)}',
            referer='https://www.acfun.cn/login/',
        )
        if res.get('result') != 0:
            raise _map_acfun_error(res.get('result'), '申请登录二维码')
        token = str(res.get('qrLoginToken') or '')
        sig = str(res.get('qrLoginSignature') or '')
        img_b64 = str(res.get('imageData') or '')
        if not _TOKEN_RE.fullmatch(token) or not _TOKEN_RE.fullmatch(sig) or not img_b64:
            raise AcfunAccountError('ACFUN_FORMAT', 'AcFun 返回的二维码数据不完整。')
        try:
            raw_img = base64.b64decode(img_b64, validate=True)
            mime = _detect_image_mime(raw_img)
        except Exception:
            mime = None
        if not mime:
            raise AcfunAccountError('ACFUN_FORMAT', 'AcFun 返回的二维码图像格式无效。')
        return {
            'qrLoginToken': token,
            'qrLoginSignature': sig,
            'qrImageDataUrl': f'data:{mime};base64,{img_b64}',
        }

    def poll_qr_login(self, token: str, signature: str, stage: str = 'scan') -> dict:
        if not isinstance(token, str) or not _TOKEN_RE.fullmatch(token):
            raise AcfunAccountError('INVALID_PARAMS', '二维码 token 无效，请刷新重试。')
        if not isinstance(signature, str) or not _TOKEN_RE.fullmatch(signature):
            raise AcfunAccountError('INVALID_PARAMS', '二维码签名无效，请刷新重试。')
        if stage not in ('scan', 'accept'):
            raise AcfunAccountError('INVALID_PARAMS', '未知扫码阶段。')
        endpoint = '/rest/pc-direct/qr/scanResult' if stage == 'scan' else '/rest/pc-direct/qr/acceptResult'
        query = urlencode({
            'qrLoginToken': token,
            'qrLoginSignature': signature,
            '_': int(time.time() * 1000),
        })
        try:
            # AcFun QR endpoints are long-polling; bound timeout to 5s so UI can poll cleanly without blocking worker.
            res, set_cookies = _http_json(
                _SCAN_HOST, 'GET', f'{endpoint}?{query}', referer='https://www.acfun.cn/login/', timeout=5.0
            )
        except AcfunAccountError as exc:
            if exc.code == 'ACFUN_TIMEOUT':
                return {
                    'status': 'waiting' if stage == 'scan' else 'scanned',
                    'stage': stage,
                    'qrLoginSignature': signature,
                    'message': '请使用手机 AcFun App 扫描二维码…' if stage == 'scan' else '已扫码，请在手机 AcFun 上点击确认登录…',
                }
            raise
        code = res.get('result')
        if code == 100400002:
            return {'status': 'expired', 'stage': stage, 'message': '二维码已过期，请点击刷新重新生成。'}
        if code == 100400004:
            return {'status': 'expired', 'stage': stage, 'message': '手机端已取消登录，请重新生成二维码。'}
        if code != 0:
            raise _map_acfun_error(code, '查询扫码状态')
        st = res.get('status')
        if stage == 'scan':
            if st == 'SCANNED' and isinstance(res.get('qrLoginSignature'), str) and res['qrLoginSignature']:
                return {
                    'status': 'scanned',
                    'stage': 'accept',
                    'qrLoginSignature': res['qrLoginSignature'],
                    'message': '已扫码，请在手机 AcFun 上点击确认登录…',
                }
            return {'status': 'waiting', 'stage': 'scan', 'qrLoginSignature': signature, 'message': '请使用手机 AcFun App 扫描二维码…'}
        if st == 'ACCEPTED':
            cookies = _extract_set_cookies(set_cookies)
            if not cookies.get('acPasstoken') or not cookies.get('auth_key'):
                raise AcfunAccountError('ACFUN_QR', '扫码已确认但未收到登录 Cookie，请重试或使用粘贴 Cookie 绑定。')
            account = self._verify_and_store_cookies(cookies)
            return {'status': 'confirmed', 'stage': 'done', 'message': f'已登录 AcFun 账号：{account["uname"]}（剩余 {account["banana"]} 根香蕉）。', 'account': account}
        return {'status': 'scanned', 'stage': 'accept', 'qrLoginSignature': signature, 'message': '等待手机端确认登录…'}

    def save_cookie(self, raw_cookie: str) -> dict:
        cookies = parse_acfun_cookie_header(raw_cookie)
        return self._verify_and_store_cookies(cookies)

    def logout(self) -> dict:
        with config_lock(self._lock):
            meta = self._read_meta()
            old_ref = meta.get('credentialRef')
            meta.update({
                'credentialRef': None, 'uid': None, 'uname': '', 'level': 0, 'banana': 0, 'bananaGold': 0,
                'autoBanana': False, 'autoComment': False, 'autoReply': False, 'autoPost': False,
            })
            self._write_meta(meta)
            if old_ref:
                try:
                    self._vault.delete(old_ref)
                except (SecretStoreError, OSError):
                    pass
            return self._public_from(meta)

    def discover_videos(self, *, limit: int = 15) -> list[dict]:
        cookies = self._optional_cookies()
        cap = max(5, min(int(limit), 20))
        res, _ = _http_json(
            _WWW_HOST,
            'GET',
            f'/rest/pc-direct/rank/channel?channelId=&subChannelId=&rankLimit={cap}&rankPeriod=DAY',
            cookies=cookies,
        )
        rows = res.get('rankList') if res.get('result') == 0 and isinstance(res.get('rankList'), list) else []
        items: list[dict] = []
        seen: set[int] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            cid = row.get('contentId')
            if type(cid) is not int or cid <= 0 or cid in seen:
                continue
            title = _clean_text(row.get('contentTitle'), 160)
            if not title:
                continue
            seen.add(cid)
            items.append({
                'platform': 'acfun',
                'contentType': 'video',
                'acId': cid,
                'ref': f'ac{cid}',
                'title': title,
                'author': _clean_text(row.get('userName'), 100) or 'AcFun UP 主',
                'description': _clean_text(row.get('contentDesc'), 1200),
                'durationText': format_duration_ms(row.get('durationMillis')),
                'views': row.get('viewCount', row.get('playCount')),
                'coverUrl': _extract_acfun_cover_url(row),
                'feedSource': 'AcFun 热门视频榜',
            })
            if len(items) >= cap:
                break
        return items

    def discover_articles(self, *, limit: int = 12) -> list[dict]:
        cookies = self._optional_cookies()
        cap = max(5, min(int(limit), 20))
        res, _ = _http_json(
            _WWW_HOST,
            'POST',
            '/rest/pc-direct/article/feed',
            cookies=cookies,
            form={'cursor': 'first_page', 'onlyOriginal': 'false', 'limit': cap, 'sortType': 'createTime', 'timeRange': 'all', 'realmIds': '5,22,3,4'},
            referer='https://www.acfun.cn/v/list63/index.htm',
        )
        rows = res.get('data') if res.get('result') == 0 and isinstance(res.get('data'), list) else []
        items: list[dict] = []
        seen: set[int] = set()
        for row in rows:
            if not isinstance(row, dict):
                continue
            aid = row.get('articleId')
            if type(aid) is not int or aid <= 0 or aid in seen:
                continue
            title = _clean_text(row.get('title'), 160)
            if not title:
                continue
            seen.add(aid)
            realm = _clean_text(row.get('realmName'), 32)
            items.append({
                'platform': 'acfun',
                'contentType': 'article',
                'acId': aid,
                'ref': f'ac{aid}',
                'title': title,
                'author': _clean_text(row.get('userName'), 100) or 'AcFun 专栏作者',
                'description': _clean_text(row.get('description'), 1200) or (f'分区：{realm}' if realm else ''),
                'durationText': realm or '文章区',
                'coverUrl': _extract_acfun_cover_url(row),
                'feedSource': 'AcFun 文章区',
            })
            if len(items) >= cap:
                break
        return items

    def throw_banana(self, ac_id: int, *, resource_type: int = 2, count: int = 1) -> dict:
        if type(ac_id) is not int or ac_id <= 0:
            raise AcfunAccountError('INVALID_TARGET', 'AcFun 稿件编号无效。')
        if resource_type not in (2, 3):
            raise AcfunAccountError('INVALID_PARAMS', '投香蕉目标类型无效。')
        qty = max(1, min(int(count), 5))
        cookies, _ = self._require_cookies()
        referer = f'https://www.acfun.cn/{"a" if resource_type == 3 else "v"}/ac{ac_id}'
        res, _ = _http_json(
            _WWW_HOST,
            'POST',
            '/rest/pc-direct/banana/throwBanana',
            cookies=cookies,
            form={'resourceId': ac_id, 'resourceType': resource_type, 'count': qty},
            referer=referer,
        )
        code = res.get('result')
        if code == 0:
            return {'thrown': True, 'count': qty, 'already': False}
        if code == 104002:
            return {'thrown': True, 'count': qty, 'already': True}
        raise _map_acfun_error(code, '送香蕉')

    def list_comments(self, ac_id: int, *, source_type: int = 3, limit: int = 8) -> dict:
        if type(ac_id) is not int or ac_id <= 0:
            raise AcfunAccountError('INVALID_TARGET', 'AcFun 稿件编号无效。')
        cookies = self._optional_cookies()
        cap = max(1, min(int(limit), 15))
        res, _ = _http_json(
            _WWW_HOST,
            'GET',
            f'/rest/pc-direct/comment/list?sourceId={ac_id}&sourceType={source_type}&page=1&pivotCommentId=0&supportZtEmot=true',
            cookies=cookies,
            referer=f'https://www.acfun.cn/v/ac{ac_id}',
        )
        if res.get('result') != 0:
            raise _map_acfun_error(res.get('result'), '读取评论区')
        seen: set[int] = set()
        items: list[dict] = []
        for source in (res.get('hotComments') or [], res.get('rootComments') or []):
            if not isinstance(source, list):
                continue
            for row in source:
                if not isinstance(row, dict) or type(row.get('commentId')) is not int:
                    continue
                cid = row['commentId']
                if cid in seen:
                    continue
                text = _clean_text(row.get('content'), 500)
                if not text:
                    continue
                seen.add(cid)
                items.append({
                    'commentId': cid,
                    'author': _clean_text(row.get('userName'), 64) or 'ACER',
                    'message': text,
                    'floor': int(row['floor']) if type(row.get('floor')) is int else 0,
                    'likes': int(row['likeCount']) if type(row.get('likeCount')) is int else 0,
                    'ctime': int(row['timestamp']) if type(row.get('timestamp')) is int else 0,
                })
                if len(items) >= cap:
                    break
            if len(items) >= cap:
                break
        return {'acId': ac_id, 'comments': items}

    def verify_comment(self, ac_id: int, comment_id: int | None, *, source_type: int = 3) -> dict:
        checked_at = int(time.time() * 1000)
        if type(comment_id) is not int or comment_id <= 0:
            return {'status': 'unknown', 'label': '缺少评论编号，无法核验', 'checkedAt': checked_at}
        try:
            anon_res, _ = _http_json(
                _WWW_HOST,
                'GET',
                f'/rest/pc-direct/comment/list?sourceId={ac_id}&sourceType={source_type}&page=1&pivotCommentId=0&supportZtEmot=true',
                cookies=None,
                referer=f'https://www.acfun.cn/v/ac{ac_id}',
            )
            if anon_res.get('result') == 0:
                roots = anon_res.get('rootComments') or []
                sub_map = anon_res.get('subCommentsMap') if isinstance(anon_res.get('subCommentsMap'), dict) else {}
                found_root = any(isinstance(r, dict) and r.get('commentId') == comment_id for r in roots)
                found_sub = any(
                    isinstance(bucket, dict)
                    and any(isinstance(s, dict) and s.get('commentId') == comment_id for s in (bucket.get('subComments') or []))
                    for bucket in sub_map.values()
                )
                if found_root or found_sub:
                    return {'status': 'public', 'label': '已核实公开可见', 'checkedAt': checked_at}
                return {'status': 'submitted', 'label': '已提交（AcFun 审核或翻页同步中）', 'checkedAt': checked_at}
        except AcfunAccountError:
            pass
        return {'status': 'unknown', 'label': '暂无法回查，请稍后复核', 'checkedAt': checked_at}

    def post_comment(
        self,
        ac_id: int,
        content: str,
        *,
        source_type: int = 3,
        reply_to_comment_id: int | None = None,
        incoming_text: str = '',
        verify: bool = True,
        verify_delay: float = 1.2,
    ) -> dict:
        if type(ac_id) is not int or ac_id <= 0:
            raise AcfunAccountError('INVALID_TARGET', 'AcFun 稿件编号无效。')
        clean_msg = _clean_text(content, 500)
        if not clean_msg:
            raise AcfunAccountError('INVALID_COMMENT', '评论或回复内容不能为空。')
        ok, reason = compliance.check_outgoing_text(clean_msg, incoming=incoming_text)
        if not ok:
            raise AcfunAccountError('ACFUN_COMPLIANCE', reason)
        if reply_to_comment_id is not None and (type(reply_to_comment_id) is not int or reply_to_comment_id <= 0):
            raise AcfunAccountError('INVALID_PARAMS', '回复目标评论编号无效。')
        cookies, _ = self._require_cookies()
        form = {
            'sourceId': ac_id,
            'sourceType': source_type,
            'content': clean_msg,
            'replyToCommentId': str(reply_to_comment_id) if reply_to_comment_id else '',
        }
        res, _ = _http_json(
            _WWW_HOST,
            'POST',
            '/rest/pc-direct/comment/add',
            cookies=cookies,
            form=form,
            referer=f'https://www.acfun.cn/v/ac{ac_id}',
        )
        if res.get('result') != 0:
            raise _map_acfun_error(res.get('result'), '回复评论' if reply_to_comment_id else '发表评论')
        cid = res.get('commentId') if type(res.get('commentId')) is int else None
        verification = None
        if verify:
            if verify_delay > 0:
                time.sleep(min(verify_delay, 2.0))
            verification = self.verify_comment(ac_id, cid, source_type=source_type)
        return {
            'acId': ac_id,
            'commentId': cid,
            'message': clean_msg,
            'isReply': bool(reply_to_comment_id),
            'verification': verification,
        }

    def _get_midground_access_token(self, cookies: dict[str, str]) -> str:
        res, _ = _http_json(
            _ID_HOST,
            'POST',
            '/rest/web/token/get',
            cookies=cookies,
            form={'sid': 'acfun.midground.api'},
            referer='https://www.acfun.cn/',
        )
        if res.get('result') != 0:
            raise _map_acfun_error(res.get('result'), '换取 AcFun 发帖令牌')
        at = res.get('acfun.midground.api.at')
        if not isinstance(at, str) or not at.strip():
            raise AcfunAccountError('ACFUN_TOKEN', 'AcFun 未返回发帖 access_token，请重新登录。')
        return at.strip()

    def publish_moment(self, content: str, *, visible_for_fans: bool = False) -> dict:
        """Publish a compliant AcFun moment post using web login -> midground access_token exchange."""
        clean_msg = _clean_text(content, 500)
        if not clean_msg:
            raise AcfunAccountError('INVALID_POST', '发帖内容不能为空。')
        ok, reason = compliance.check_outgoing_text(clean_msg)
        if not ok:
            raise AcfunAccountError('ACFUN_COMPLIANCE', reason)
        cookies, meta = self._require_cookies()
        at = self._get_midground_access_token(cookies)
        uid = str(cookies.get('auth_key') or meta.get('uid') or '')
        did = str(cookies.get('_did') or ('web_' + uuid4().hex[:16]))
        gid = str(cookies.get('gid') or ('DFP' + (uuid4().hex + uuid4().hex)[:61].upper()))
        query = urlencode({
            'market': _APP_DEVICE['market'],
            'app_version': _APP_DEVICE['app_version'],
            'product': _APP_DEVICE['product'],
            'sys_version': _APP_DEVICE['sys_version'],
            'egid': gid,
            'origin': _APP_DEVICE['origin'],
            'sys_name': _APP_DEVICE['sys_name'],
            'resolution': _APP_DEVICE['resolution'],
            'access_token': at,
        })
        params_json = json.dumps({
            'content': clean_msg,
            'imgs': [],
            'shareResourceType': 0,
            'visibleForFans': bool(visible_for_fans),
        }, ensure_ascii=False)
        headers = {
            'User-Agent': _APP_DEVICE['userAgent'],
            'token': _gen_app_token_header(),
            'random': str(uuid4()).upper(),
            'access_token': at,
            'uid': uid,
            'deviceType': _APP_DEVICE['deviceType'],
            'acPlatform': _APP_DEVICE['acPlatform'],
            'appVersion': _APP_DEVICE['appVersion'],
            'productId': _APP_DEVICE['productId'],
            'market': _APP_DEVICE['market'],
            'resolution': _APP_DEVICE['resolution'],
            'net': '--_5',
            'mod': _APP_DEVICE['mod'],
            'gid': gid,
            'udid': did,
            'isChildPattern': 'false',
        }
        res, _ = _http_json(
            _APP_HOST,
            'POST',
            f'/rest/app/moment/add?{query}',
            cookies=cookies,
            form={'params': params_json},
            referer='https://www.acfun.cn/',
            extra_headers=headers,
        )
        if res.get('result') != 0:
            raise _map_acfun_error(res.get('result'), '发布 AcFun 动态贴')
        moment_id = res.get('momentId') or (res.get('moment', {}).get('momentId') if isinstance(res.get('moment'), dict) else None)
        if type(moment_id) is str and moment_id.isdigit():
            moment_id = int(moment_id)
        if type(moment_id) is not int or moment_id <= 0:
            moment_id = None
        url = f'https://www.acfun.cn/moment/am{moment_id}' if moment_id else 'https://www.acfun.cn/'
        return {
            'momentId': moment_id,
            'content': clean_msg,
            'url': url,
        }

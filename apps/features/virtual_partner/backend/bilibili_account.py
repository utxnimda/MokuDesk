"""Authenticated Bilibili account binding (DPAPI) and explicit interaction actions."""
from __future__ import annotations

import base64
from http.cookies import SimpleCookie
import http.client
import ipaddress
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import socket
import ssl
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import webbrowser

from opendesk_worker.ai_http import _ResponseInput
from opendesk_worker.ai_storage import MISSING, config_lock, read_json, write_json
from opendesk_worker.secrets import SecretStoreError, WindowsSecretStore

from . import bilibili, compliance


_PASSPORT_HOST = 'passport.bilibili.com'
_API_HOST = 'api.bilibili.com'
_ALLOWED_HOSTS = frozenset({_PASSPORT_HOST, _API_HOST})
_QR_KEY_RE = re.compile(r'^[A-Za-z0-9_-]{16,128}$')
_CV_RE = re.compile(r'(?:cv)?(\d{1,12})', re.I)
_ARTICLE_URL_RE = re.compile(r'(?ai:https://www\.bilibili\.com)/read/cv(\d{1,12})/?(?:\?[^#]*)?(?:#.*)?')
_COOKIE_VAL_RE = re.compile(r'^[!-~]{1,4096}$')
_MAX_BYTES = 2 * 1024 * 1024
_MAX_COVER_BYTES = 180 * 1024
_COVER_HOST_SUFFIX = '.hdslb.com'
_CANONICAL_BILI_OPEN_RE = re.compile(r'^https://www\.bilibili\.com/(?:video/BV[1-9A-HJ-NP-Za-km-z]{10}/?|read/cv\d{1,12})$')
_TIMEOUT = 10
_DNS_SLOTS = threading.BoundedSemaphore(4)
_USER_AGENT = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36'

_DEFAULT_META = {
    'schemaVersion': 1,
    'credentialRef': None,
    'mid': None,
    'uname': '',
    'defaultFavId': None,
    'favFolderName': '',
    'favFolders': [],
    'autoLike': False,
    'autoFav': False,
    'autoComment': False,
    'autoReply': False,
    'autoInboxReply': False,
    'replyQuota': 2,
    'minScore': 4,
}


def format_duration(seconds: object) -> str:
    if type(seconds) is not int or seconds <= 0:
        return ''
    mins, secs = divmod(seconds, 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f'{hours}:{mins:02d}:{secs:02d}'
    return f'{mins:02d}:{secs:02d}'


def parse_article_id(value: object) -> int | None:
    if type(value) is int and 1 <= value <= 999_999_999_999:
        return value
    if not isinstance(value, str) or len(value) > 2048:
        return None
    text = value.strip()
    m_url = _ARTICLE_URL_RE.fullmatch(text)
    if m_url:
        return int(m_url.group(1))
    if re.fullmatch(r'(?i:cv)\d{1,12}', text):
        return int(text[2:])
    return None


class BilibiliAccountError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _remaining(deadline: float) -> float:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    return remaining


def _public_addresses(host: str, deadline: float):
    if host not in _ALLOWED_HOSTS:
        raise BilibiliAccountError('BILIBILI_HOST', '拒绝访问非 B 站官方域名。')
    if not _DNS_SLOTS.acquire(blocking=False):
        raise BilibiliAccountError('BILIBILI_DNS', 'B 站域名解析繁忙，请稍后重试。')
    result: Queue = Queue(maxsize=1)

    def resolve():
        try:
            result.put(socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP))
        except OSError as exc:
            result.put(exc)
        finally:
            _DNS_SLOTS.release()

    threading.Thread(target=resolve, name='bili-acct-dns', daemon=True).start()
    try:
        addresses = result.get(timeout=_remaining(deadline))
    except Empty:
        raise TimeoutError from None
    if isinstance(addresses, OSError):
        raise addresses
    if not addresses:
        raise OSError('DNS returned no addresses')
    for _, _, _, _, address in addresses:
        ip = ipaddress.ip_address(address[0])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise BilibiliAccountError('BILIBILI_ADDRESS', 'B 站域名解析到了非公网地址，本次操作已中止。')
    return addresses


def _connect(host: str, deadline: float):
    last_error: OSError | None = None
    for family, socktype, protocol, _, address in _public_addresses(host, deadline):
        with socket.socket(family, socktype, protocol) as raw:
            raw.settimeout(_remaining(deadline))
            try:
                raw.connect(address)
            except OSError as exc:
                last_error = exc
                continue
            raw.settimeout(_remaining(deadline))
            return ssl.create_default_context().wrap_socket(raw, server_hostname=host)
    raise last_error or OSError('Unable to connect')


def _read_json_response(response: http.client.HTTPResponse) -> tuple[dict, list[str]]:
    if response.status != 200:
        raise BilibiliAccountError('BILIBILI_HTTP', f'B 站返回 HTTP {response.status}，请稍后重试。')
    if (response.headers.get_content_type() != 'application/json'
            or response.getheader('Content-Encoding', 'identity').lower() != 'identity'):
        raise BilibiliAccountError('BILIBILI_FORMAT', 'B 站返回的数据格式异常，请稍后重试。')
    if response.length is not None and response.length > _MAX_BYTES:
        raise BilibiliAccountError('BILIBILI_LIMIT', 'B 站返回内容超过安全读取上限。')
    raw = response.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise BilibiliAccountError('BILIBILI_LIMIT', 'B 站返回内容超过安全读取上限。')
    if response.length not in (None, 0):
        raise BilibiliAccountError('BILIBILI_FORMAT', 'B 站返回的数据不完整，请稍后重试。')
    set_cookies = response.headers.get_all('Set-Cookie') or []
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except (ValueError, RecursionError):
        raise BilibiliAccountError('BILIBILI_FORMAT', '无法解析 B 站返回的 JSON 数据。') from None
    if not isinstance(parsed, dict) or type(parsed.get('code')) is not int:
        raise BilibiliAccountError('BILIBILI_FORMAT', 'B 站返回的数据缺少有效状态码。')
    return parsed, set_cookies


def _http_json(
    host: str,
    method: str,
    path: str,
    *,
    cookies: dict[str, str] | None = None,
    form: dict[str, object] | None = None,
    referer: str | None = None,
) -> tuple[dict, list[str]]:
    if host not in _ALLOWED_HOSTS:
        raise BilibiliAccountError('BILIBILI_HOST', '拒绝访问非 B 站官方域名。')
    deadline = time.monotonic() + _TIMEOUT
    headers = {
        'Accept': 'application/json',
        'Accept-Encoding': 'identity',
        'User-Agent': _USER_AGENT,
    }
    if referer:
        headers['Referer'] = referer
        headers['Origin'] = 'https://www.bilibili.com'
    if cookies:
        cookie_pairs = [f'{k}={v}' for k, v in cookies.items() if v]
        if cookie_pairs:
            headers['Cookie'] = '; '.join(cookie_pairs)
    body: bytes | None = None
    if form is not None:
        body = urlencode({k: str(v) for k, v in form.items()}).encode('utf-8')
        headers['Content-Type'] = 'application/x-www-form-urlencoded; charset=utf-8'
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
        raise BilibiliAccountError('BILIBILI_TIMEOUT', '请求 B 站超时，请检查网络后重试。') from None
    except (OSError, http.client.HTTPException):
        raise BilibiliAccountError('BILIBILI_NETWORK', '未能连接 B 站或响应中断，请检查网络后重试。') from None


def _map_bili_error(code: int, action: str) -> BilibiliAccountError:
    known = {
        -101: ('BILIBILI_AUTH', 'B 站登录状态已过期，请前往「设定与连接」重新扫码或更新 Cookie。'),
        -111: ('BILIBILI_CSRF', 'B 站安全校验（bili_jct）无效或已过期，请重新登录。'),
        -352: ('BILIBILI_RISK', '触发了 B 站风控校验，请稍后再试或在浏览器打开 B 站确认。'),
        -400: ('BILIBILI_BAD_REQUEST', f'B 站拒绝了本次{action}参数。'),
        -403: ('BILIBILI_FORBIDDEN', f'当前账号没有执行{action}的权限。'),
        -404: ('BILIBILI_NOT_FOUND', '找不到对应的 B 站视频或资源。'),
        10003: ('BILIBILI_NOT_FOUND', '找不到对应的 B 站视频。'),
        11007: ('BILIBILI_FAV_MISSING', '选中的 B 站收藏夹不存在，请刷新收藏夹列表。'),
        11201: ('BILIBILI_ALREADY', '该视频已经在这个收藏夹中。'),
        12002: ('BILIBILI_COMMENT_CLOSED', '该视频评论区已关闭，无法发表评论。'),
        12015: ('BILIBILI_CAPTCHA', 'B 站要求验证，请稍后再试或前往网页端操作。'),
        12016: ('BILIBILI_SENSITIVE', '评论内容包含 B 站限制词，请修改后再试。'),
        12022: ('BILIBILI_NOT_FOUND', '要回复的评论已被删除。'),
        12025: ('BILIBILI_COMMENT_LENGTH', '评论字数不符合 B 站要求，请调整后重试。'),
        12035: ('BILIBILI_BLOCKED', '无法在该视频下发表评论。'),
        65006: ('BILIBILI_ALREADY', '你已经赞过这条视频了。'),
    }
    err_code, msg = known.get(code, ('BILIBILI_REMOTE', f'B 站{action}失败（代码 {code}），请稍后重试。'))
    return BilibiliAccountError(err_code, msg)


def _extract_cookies_from_headers(set_cookies: list[str], redirect_url: str = '') -> dict[str, str]:
    found: dict[str, str] = {}
    for header in set_cookies:
        jar = SimpleCookie()
        try:
            jar.load(header)
        except Exception:
            continue
        for key in ('SESSDATA', 'bili_jct', 'DedeUserID'):
            if key in jar and jar[key].value:
                found[key] = jar[key].value
    if redirect_url:
        try:
            qs = parse_qs(urlsplit(redirect_url).query)
            for key in ('SESSDATA', 'bili_jct', 'DedeUserID'):
                if key not in found and qs.get(key) and qs[key][0]:
                    found[key] = qs[key][0]
        except ValueError:
            pass
    return found


def parse_cookie_header(raw: str) -> dict[str, str]:
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 16384 or any(c in raw for c in '\r\n'):
        raise BilibiliAccountError('INVALID_COOKIE', '请粘贴单行有效的 B 站浏览器 Cookie（需包含 SESSDATA 和 bili_jct）。')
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
        if name in ('SESSDATA', 'bili_jct', 'DedeUserID', 'buvid3', 'buvid4') and val:
            if not _COOKIE_VAL_RE.fullmatch(val):
                raise BilibiliAccountError('INVALID_COOKIE', f'Cookie 中的 {name} 包含非法字符，请重新复制。')
            found[name] = val
    if not found.get('SESSDATA') or not found.get('bili_jct'):
        raise BilibiliAccountError('INVALID_COOKIE', 'Cookie 中缺少必需的 SESSDATA 或 bili_jct 字段。')
    return found


def _detect_image_mime(raw: bytes) -> str | None:
    if len(raw) >= 12 and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        return 'image/webp'
    if raw.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if raw.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    return None


def fetch_cover_data_url(pic_url: object) -> str:
    """Safely download a small Bilibili cover thumbnail (.hdslb.com only) as a data: URL for CSP-safe inline display."""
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
        parsed = urlsplit(url)
    except ValueError:
        return ''
    host = (parsed.hostname or '').lower()
    if not host or not host.endswith(_COVER_HOST_SUFFIX) or parsed.username is not None:
        return ''
    path = parsed.path or '/'
    if '@' not in path and re.search(r'\.(?:jpg|jpeg|png|webp)$', path, re.I):
        path += '@480w_270h_1c.webp'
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
                    'Referer': 'https://www.bilibili.com/',
                    'Accept': 'image/webp,image/jpeg,image/png,*/*;q=0.5',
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


def open_canonical_bili_url(url: str) -> str:
    """Open a strictly validated canonical Bilibili video or article URL in the system default browser."""
    if not isinstance(url, str) or not _CANONICAL_BILI_OPEN_RE.fullmatch(url):
        raise BilibiliAccountError('INVALID_TARGET', '仅允许打开规范的 B 站视频或专栏链接。')
    try:
        if os.name == 'nt' and hasattr(os, 'startfile'):
            os.startfile(url)  # type: ignore[attr-defined]
        else:
            webbrowser.open(url, new=2)
    except OSError:
        raise BilibiliAccountError('OPEN_FAILED', '未能唤起系统浏览器，请复制链接手动打开。') from None
    return url


def _clean_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ''
    clean = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]', '', value).strip()
    return clean[:limit]


class BilibiliAccount:
    """Manages Bilibili login state (DPAPI secrets), folders, auto-action preferences, and remote actions."""

    def __init__(self, directory: Path, *, vault=None):
        self._root = Path(directory)
        self._file = self._root / 'bilibili-account.json'
        self._lock = self._root / 'bilibili-account.lock'
        self._vault = vault if vault is not None else WindowsSecretStore(
            self._root / 'credentials', 'opendesk.virtual-partner.bilibili'
        )
        self._buvid_lock = threading.Lock()
        self._buvid_cache: dict[str, str] | None = None

    def _fetch_buvid(self) -> dict[str, str]:
        """Fetch official browser fingerprint cookies (buvid3/buvid4) to reduce Bilibili anti-bot false positives."""
        with self._buvid_lock:
            if self._buvid_cache is not None:
                return dict(self._buvid_cache)
        result: dict[str, str] = {}
        try:
            res, _ = _http_json(_API_HOST, 'GET', '/x/frontend/finger/spi', referer='https://www.bilibili.com/')
            data = res.get('data') if res.get('code') == 0 and isinstance(res.get('data'), dict) else {}
            if isinstance(data.get('b_3'), str) and _COOKIE_VAL_RE.fullmatch(data['b_3']):
                result['buvid3'] = data['b_3']
            if isinstance(data.get('b_4'), str) and _COOKIE_VAL_RE.fullmatch(data['b_4']):
                result['buvid4'] = data['b_4']
        except BilibiliAccountError:
            pass
        with self._buvid_lock:
            if result:
                self._buvid_cache = dict(result)
            return dict(self._buvid_cache or {})

    def _with_buvid(self, cookies: dict[str, str] | None) -> dict[str, str] | None:
        base = dict(cookies or {})
        if not base.get('buvid3'):
            for k, v in self._fetch_buvid().items():
                base.setdefault(k, v)
        return base or None

    def _read_meta(self) -> dict:
        data = read_json(self._file, 64 * 1024)
        if data is MISSING:
            return dict(_DEFAULT_META)
        if not isinstance(data, dict) or data.get('schemaVersion') != 1:
            raise BilibiliAccountError('BILIBILI_CONFIG', 'bilibili-account.json 格式无效，原文件已保留。')
        merged = dict(_DEFAULT_META)
        merged.update({k: data[k] for k in _DEFAULT_META if k in data})
        if not isinstance(merged['favFolders'], list):
            merged['favFolders'] = []
        return merged

    def _write_meta(self, meta: dict) -> None:
        write_json(self._file, meta)

    def _read_cookies(self, meta: dict) -> dict[str, str]:
        ref = meta.get('credentialRef')
        if not ref or not self._vault.has(ref):
            raise BilibiliAccountError('BILIBILI_NOT_LOGGED_IN', '请先在「设定与连接 → B 站账号」扫码登录或绑定 Cookie。')
        try:
            raw = self._vault.get(ref)
            parsed = json.loads(raw)
        except (SecretStoreError, OSError, ValueError):
            raise BilibiliAccountError('BILIBILI_KEY_UNAVAILABLE', '无法解密已保存的 B 站凭据，请重新登录。') from None
        if not isinstance(parsed, dict) or not parsed.get('SESSDATA') or not parsed.get('bili_jct'):
            raise BilibiliAccountError('BILIBILI_KEY_UNAVAILABLE', '已保存的 B 站凭据不完整，请重新登录。')
        return {k: str(parsed[k]) for k in ('SESSDATA', 'bili_jct', 'DedeUserID', 'buvid3', 'buvid4') if parsed.get(k)}

    def _public_from(self, meta: dict) -> dict:
        ref = meta.get('credentialRef')
        logged_in = bool(ref and self._vault.has(ref) and meta.get('mid'))
        return {
            'loggedIn': logged_in,
            'mid': meta['mid'] if logged_in else None,
            'uname': meta['uname'] if logged_in else '',
            'defaultFavId': meta['defaultFavId'] if logged_in else None,
            'favFolderName': meta.get('favFolderName', '') if logged_in else '',
            'favFolders': list(meta['favFolders']) if logged_in else [],
            'autoActions': {
                'autoLike': bool(meta.get('autoLike')),
                'autoFav': bool(meta.get('autoFav')),
                'autoComment': bool(meta.get('autoComment')),
                'autoReply': bool(meta.get('autoReply')),
                'autoInboxReply': bool(meta.get('autoInboxReply')),
                'replyQuota': max(1, min(3, int(meta.get('replyQuota', 2)))),
                'minScore': int(meta.get('minScore', 4)),
            },
        }

    def public(self, *, refresh: bool = False) -> dict:
        with config_lock(self._lock):
            meta = self._read_meta()
            if not refresh or not meta.get('credentialRef') or not self._vault.has(meta['credentialRef']):
                return self._public_from(meta)
            cookies = self._read_cookies(meta)
        mid, uname = self._fetch_nav(cookies)
        folders = self._fetch_fav_folders(cookies, mid)
        with config_lock(self._lock):
            meta = self._read_meta()
            meta['mid'] = mid
            meta['uname'] = uname
            meta['favFolders'] = folders
            if folders and not any(f['id'] == meta.get('defaultFavId') for f in folders):
                meta['defaultFavId'] = folders[0]['id']
            self._write_meta(meta)
            return self._public_from(meta)

    def auto_policy(self) -> dict:
        view = self.public(refresh=False)
        return {
            'loggedIn': view['loggedIn'],
            'defaultFavId': view['defaultFavId'],
            'favFolderName': view['favFolderName'],
            **view['autoActions'],
        }

    def configure_auto(self, params: dict) -> dict:
        folder_name_to_ensure: str | None = None
        with config_lock(self._lock):
            meta = self._read_meta()
            for key in ('autoLike', 'autoFav', 'autoComment', 'autoReply', 'autoInboxReply'):
                if key in params:
                    if type(params[key]) is not bool:
                        raise BilibiliAccountError('INVALID_PARAMS', f'{key} 必须是布尔值。')
                    meta[key] = params[key]
            if 'replyQuota' in params:
                quota = params['replyQuota']
                if type(quota) is not int or not (1 <= quota <= 3):
                    raise BilibiliAccountError('INVALID_PARAMS', '每次最多回复条数必须在 1 到 3 之间。')
                meta['replyQuota'] = quota
            if 'minScore' in params:
                score = params['minScore']
                if type(score) is not int or not (1 <= score <= 5):
                    raise BilibiliAccountError('INVALID_PARAMS', '最低触发评分必须在 1 到 5 之间。')
                meta['minScore'] = score
            if 'defaultFavId' in params:
                fid = params['defaultFavId']
                if fid is not None and (type(fid) is not int or fid <= 0):
                    raise BilibiliAccountError('INVALID_PARAMS', '收藏夹 ID 无效。')
                meta['defaultFavId'] = fid
                matched = next((f['title'] for f in meta.get('favFolders', []) if f.get('id') == fid), '')
                if matched:
                    meta['favFolderName'] = matched
            if 'favFolderName' in params:
                raw_name = params['favFolderName']
                if not isinstance(raw_name, str) or len(raw_name) > 40:
                    raise BilibiliAccountError('INVALID_PARAMS', '收藏夹名字需为 40 字以内的文本。')
                clean_name = _clean_text(raw_name, 20)
                meta['favFolderName'] = clean_name
                if clean_name:
                    matched_folder = next((f for f in meta.get('favFolders', []) if f.get('title') == clean_name), None)
                    if matched_folder:
                        meta['defaultFavId'] = matched_folder['id']
                    elif meta.get('credentialRef') and self._vault.has(meta['credentialRef']):
                        folder_name_to_ensure = clean_name
            self._write_meta(meta)
            out = self._public_from(meta)
        if folder_name_to_ensure:
            return self.ensure_fav_folder(folder_name_to_ensure)
        return out

    def ensure_fav_folder(self, title: str) -> dict:
        """Find an existing Bilibili favorite folder by exact title or create it, then pin as default."""
        clean = _clean_text(title, 20)
        if not clean:
            raise BilibiliAccountError('INVALID_PARAMS', '请输入有效的收藏夹名称（最多 20 字）。')
        cookies, meta = self._require_cookies()
        mid = meta.get('mid')
        folders = self._fetch_fav_folders(cookies, mid) if isinstance(mid, int) else list(meta.get('favFolders') or [])
        existing = next((f for f in folders if f['title'] == clean), None)
        if existing is None:
            res, _ = _http_json(
                _API_HOST,
                'POST',
                '/x/v3/fav/folder/add',
                cookies=cookies,
                form={'title': clean, 'intro': 'MokuDesk 虚拟伙伴自动收藏夹', 'privacy': 0, 'csrf': cookies['bili_jct']},
                referer='https://www.bilibili.com/',
            )
            if res['code'] != 0:
                raise _map_bili_error(res['code'], '创建收藏夹')
            data = res.get('data') if isinstance(res.get('data'), dict) else {}
            new_id = data.get('id')
            if type(new_id) is not int or new_id <= 0:
                raise BilibiliAccountError('BILIBILI_FORMAT', '创建收藏夹后未返回有效编号。')
            existing = {'id': new_id, 'title': clean, 'mediaCount': 0}
            folders = [existing, *[f for f in folders if f['id'] != new_id]]
        with config_lock(self._lock):
            latest = self._read_meta()
            latest['favFolders'] = folders
            latest['defaultFavId'] = existing['id']
            latest['favFolderName'] = existing['title']
            self._write_meta(latest)
            return self._public_from(latest)

    def _fetch_nav(self, cookies: dict[str, str]) -> tuple[int, str]:
        res, _ = _http_json(_API_HOST, 'GET', '/x/web-interface/nav', cookies=cookies, referer='https://www.bilibili.com/')
        if res['code'] != 0:
            raise _map_bili_error(res['code'], '核验登录态')
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        if not data.get('isLogin') or type(data.get('mid')) is not int:
            raise BilibiliAccountError('BILIBILI_AUTH', 'Cookie 无效或未登录，请重新扫码或检查 SESSDATA。')
        return data['mid'], _clean_text(data.get('uname'), 64) or f'UID {data["mid"]}'

    def _fetch_fav_folders(self, cookies: dict[str, str], mid: int) -> list[dict]:
        try:
            res, _ = _http_json(
                _API_HOST,
                'GET',
                f'/x/v3/fav/folder/created/list-all?up_mid={mid}',
                cookies=cookies,
                referer='https://www.bilibili.com/',
            )
        except BilibiliAccountError:
            return []
        if res.get('code') != 0 or not isinstance(res.get('data'), dict):
            return []
        rows = res['data'].get('list')
        if not isinstance(rows, list):
            return []
        folders = []
        for row in rows[:50]:
            if not isinstance(row, dict) or type(row.get('id')) is not int:
                continue
            folders.append({
                'id': row['id'],
                'title': _clean_text(row.get('title'), 80) or '默认收藏夹',
                'mediaCount': int(row['media_count']) if type(row.get('media_count')) is int else 0,
            })
        return folders

    def _verify_and_store_cookies(self, cookies: dict[str, str]) -> dict:
        mid, uname = self._fetch_nav(cookies)
        cookies = dict(cookies)
        cookies.setdefault('DedeUserID', str(mid))
        folders = self._fetch_fav_folders(cookies, mid)
        payload = json.dumps(cookies, ensure_ascii=False)
        with config_lock(self._lock):
            meta = self._read_meta()
            old_ref = meta.get('credentialRef')
            try:
                new_ref = self._vault.put(payload)
            except (SecretStoreError, OSError):
                raise BilibiliAccountError('BILIBILI_KEY_UNAVAILABLE', 'Windows 无法加密保存 B 站凭据，请检查凭据环境。') from None
            meta['credentialRef'] = new_ref
            meta['mid'] = mid
            meta['uname'] = uname
            meta['favFolders'] = folders
            if folders and not any(f['id'] == meta.get('defaultFavId') for f in folders):
                meta['defaultFavId'] = folders[0]['id']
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
            _PASSPORT_HOST, 'GET', '/x/passport-login/web/qrcode/generate',
            referer='https://www.bilibili.com/',
        )
        if res['code'] != 0:
            raise _map_bili_error(res['code'], '申请登录二维码')
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        url = _clean_text(data.get('url'), 1024)
        key = _clean_text(data.get('qrcode_key'), 128)
        if not url.startswith('https://') or not _QR_KEY_RE.fullmatch(key):
            raise BilibiliAccountError('BILIBILI_FORMAT', 'B 站返回的登录二维码数据无效。')
        return {'qrcodeKey': key, 'url': url}

    def poll_qr_login(self, qrcode_key: str) -> dict:
        if not isinstance(qrcode_key, str) or not _QR_KEY_RE.fullmatch(qrcode_key):
            raise BilibiliAccountError('INVALID_PARAMS', '二维码标识无效，请重新生成二维码。')
        res, set_cookies = _http_json(
            _PASSPORT_HOST,
            'GET',
            '/x/passport-login/web/qrcode/poll?' + urlencode({'qrcode_key': qrcode_key}),
            referer='https://www.bilibili.com/',
        )
        if res['code'] != 0:
            raise _map_bili_error(res['code'], '查询扫码状态')
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        status_code = data.get('code')
        if status_code == 86101:
            return {'status': 'waiting', 'message': '请使用手机 B 站 App 扫描二维码。'}
        if status_code == 86090:
            return {'status': 'scanned', 'message': '已扫码，请在手机 B 站上确认登录。'}
        if status_code == 86038:
            return {'status': 'expired', 'message': '二维码已过期，请点击刷新重新生成。'}
        if status_code != 0:
            raise BilibiliAccountError('BILIBILI_QR', f'扫码状态异常（代码 {status_code}），请重新生成二维码。')
        cookies = _extract_cookies_from_headers(set_cookies, str(data.get('url') or ''))
        if not cookies.get('SESSDATA') or not cookies.get('bili_jct'):
            raise BilibiliAccountError('BILIBILI_QR', '扫码已确认但未收到有效登录凭据，请重试或使用 Cookie 方式绑定。')
        account = self._verify_and_store_cookies(cookies)
        return {'status': 'confirmed', 'message': f'已登录 B 站账号：{account["uname"]}。', 'account': account}

    def save_cookie(self, raw_cookie: str) -> dict:
        cookies = parse_cookie_header(raw_cookie)
        return self._verify_and_store_cookies(cookies)

    def logout(self) -> dict:
        with config_lock(self._lock):
            meta = self._read_meta()
            old_ref = meta.get('credentialRef')
            meta['credentialRef'] = None
            meta['mid'] = None
            meta['uname'] = ''
            meta['defaultFavId'] = None
            meta['favFolderName'] = ''
            meta['favFolders'] = []
            meta['autoLike'] = False
            meta['autoFav'] = False
            meta['autoComment'] = False
            meta['autoReply'] = False
            meta['autoInboxReply'] = False
            self._write_meta(meta)
            if old_ref:
                try:
                    self._vault.delete(old_ref)
                except (SecretStoreError, OSError):
                    pass
            return self._public_from(meta)

    def _require_cookies(self) -> tuple[dict[str, str], dict]:
        with config_lock(self._lock):
            meta = self._read_meta()
            cookies = self._read_cookies(meta)
        enriched = self._with_buvid(cookies) or cookies
        return enriched, meta

    def resolve_video_playurl(self, bvid: str) -> dict:
        """Resolve a direct H5 MP4 stream URL for inline playback inside the partner chat."""
        clean_bv = bilibili.target_bvid(bvid)
        cookies = self._with_buvid(self._optional_cookies())
        referer = f'https://www.bilibili.com/video/{clean_bv}/'
        view_res, _ = _http_json(_API_HOST, 'GET', '/x/web-interface/view?bvid=' + clean_bv, cookies=cookies, referer=referer)
        if view_res['code'] != 0:
            raise _map_bili_error(view_res['code'], '查询视频播放信息')
        vdata = view_res.get('data') if isinstance(view_res.get('data'), dict) else {}
        cid = vdata.get('cid')
        if type(cid) is not int or cid <= 0:
            pages = vdata.get('pages') if isinstance(vdata.get('pages'), list) else []
            cid = pages[0].get('cid') if pages and isinstance(pages[0], dict) else None
        if type(cid) is not int or cid <= 0:
            raise BilibiliAccountError('BILIBILI_STREAM', '未能获取该视频的分 P 编号（cid）。')
        play_res, _ = _http_json(
            _API_HOST,
            'GET',
            f'/x/player/playurl?bvid={clean_bv}&cid={cid}&qn=64&fnval=1&platform=html5&high_quality=1',
            cookies=cookies,
            referer=referer,
        )
        if play_res['code'] != 0:
            raise _map_bili_error(play_res['code'], '获取视频播放流')
        pdata = play_res.get('data') if isinstance(play_res.get('data'), dict) else {}
        durl = pdata.get('durl') if isinstance(pdata.get('durl'), list) else []
        stream_url = durl[0].get('url') if durl and isinstance(durl[0], dict) and isinstance(durl[0].get('url'), str) else ''
        if not stream_url:
            raise BilibiliAccountError('BILIBILI_STREAM', '该视频为版权或特殊格式限制内容，暂不支持内嵌播放，请复制链接在浏览器观看。')
        quality_num = pdata.get('quality')
        quality_map = {16: '360P 流畅', 32: '480P 清晰', 64: '720P 高清', 80: '1080P 高清'}
        quality_label = quality_map.get(quality_num, f'{quality_num}P' if type(quality_num) is int else '标准画质')
        duration = int(vdata['duration']) if type(vdata.get('duration')) is int and vdata['duration'] > 0 else 0
        return {
            'bvid': clean_bv,
            'aid': vdata.get('aid') if type(vdata.get('aid')) is int else None,
            'cid': cid,
            'title': _clean_text(vdata.get('title'), 160),
            'durationText': format_duration(duration),
            'quality': quality_label,
            'views': vdata['stat'].get('view') if isinstance(vdata.get('stat'), dict) else None,
            'upstreamUrl': stream_url,
            'referer': referer,
        }

    def read_video_info(self, bvid: str) -> dict:
        """Read full video metadata including aid and duration (seconds)."""
        clean_bv = bilibili.target_bvid(bvid)
        cookies = self._optional_cookies()
        res, _ = _http_json(
            _API_HOST,
            'GET',
            '/x/web-interface/view?bvid=' + clean_bv,
            cookies=cookies,
            referer=f'https://www.bilibili.com/video/{clean_bv}/',
        )
        if res['code'] != 0:
            raise _map_bili_error(res['code'], '查询视频详情')
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        owner = data.get('owner') if isinstance(data.get('owner'), dict) else {}
        duration = int(data['duration']) if type(data.get('duration')) is int and data['duration'] > 0 else 0
        aid = data.get('aid') if (type(data.get('aid')) is int and data['aid'] > 0) else None
        cover_data_url = fetch_cover_data_url(data.get('pic'))
        return {
            'contentType': 'video',
            'views': data['stat'].get('view') if isinstance(data.get('stat'), dict) else None,
            'bvid': clean_bv,
            'aid': aid,
            'title': _clean_text(data.get('title'), 160),
            'author': _clean_text(owner.get('name'), 100) or 'B 站 UP 主',
            'description': _clean_text(data.get('desc'), 1200),
            'duration': duration,
            'durationText': format_duration(duration),
            'coverDataUrl': cover_data_url,
        }

    def discover_articles(self, *, ps: int = 12) -> list[dict]:
        """Discover public Bilibili column articles (cv IDs)."""
        cookies = self._optional_cookies()
        limit = max(4, min(int(ps), 20))
        items: list[dict] = []
        seen: set[int] = set()
        try:
            res, _ = _http_json(
                _API_HOST,
                'GET',
                f'/x/article/recommends?cid=0&pn=1&ps={limit}&sort=0',
                cookies=cookies,
                referer='https://www.bilibili.com/read/home',
            )
        except BilibiliAccountError:
            return []
        rows = res.get('data') if res.get('code') == 0 and isinstance(res.get('data'), list) else []
        for row in rows:
            if not isinstance(row, dict) or type(row.get('id')) is not int or row['id'] <= 0:
                continue
            cvid = row['id']
            if cvid in seen:
                continue
            title = _clean_text(row.get('title'), 160)
            if not title:
                continue
            author_obj = row.get('author') if isinstance(row.get('author'), dict) else {}
            author = _clean_text(author_obj.get('name'), 100) or 'B 站专栏作者'
            summary = _clean_text(row.get('summary'), 1200)
            words = int(row['words']) if type(row.get('words')) is int and row['words'] > 0 else 0
            seen.add(cvid)
            items.append({
                'contentType': 'article',
                'cvid': cvid,
                'ref': f'cv{cvid}',
                'title': title,
                'author': author,
                'description': summary,
                'words': words,
                'feedSource': 'article_recommend',
            })
            if len(items) >= limit:
                break
        return items

    def read_article(self, cvid: int, *, fallback: dict | None = None) -> dict:
        if type(cvid) is not int or cvid <= 0:
            raise BilibiliAccountError('INVALID_TARGET', '专栏编号无效。')
        cookies = self._optional_cookies()
        try:
            res, _ = _http_json(
                _API_HOST,
                'GET',
                f'/x/article/viewinfo?id={cvid}',
                cookies=cookies,
                referer=f'https://www.bilibili.com/read/cv{cvid}',
            )
            data = res.get('data') if res.get('code') == 0 and isinstance(res.get('data'), dict) else {}
        except BilibiliAccountError:
            if not fallback:
                raise
            data = {}
        fb = fallback or {}
        title = _clean_text(data.get('title'), 160) or _clean_text(fb.get('title'), 160) or f'专栏 cv{cvid}'
        author = _clean_text(data.get('author_name'), 100) or _clean_text(fb.get('author'), 100) or 'B 站专栏作者'
        summary = _clean_text(data.get('summary'), 1200) or _clean_text(fb.get('description'), 1200)
        words = int(fb.get('words') or 0)
        raw_cover = data.get('banner_url') or (data.get('image_urls')[0] if isinstance(data.get('image_urls'), list) and data.get('image_urls') else '')
        cover_data_url = fetch_cover_data_url(raw_cover)
        return {
            'contentType': 'article',
            'cvid': cvid,
            'ref': f'cv{cvid}',
            'title': title,
            'author': author,
            'description': summary,
            'words': words,
            'durationText': f'{words} 字' if words else '专栏文章',
            'coverDataUrl': cover_data_url,
        }

    def like_article(self, cvid: int, *, liked: bool = True) -> dict:
        if type(cvid) is not int or cvid <= 0:
            raise BilibiliAccountError('INVALID_TARGET', '专栏编号无效。')
        cookies, _ = self._require_cookies()
        res, _ = _http_json(
            _API_HOST,
            'POST',
            '/x/article/like',
            cookies=cookies,
            form={'id': cvid, 'type': 1 if liked else 2, 'csrf': cookies['bili_jct']},
            referer=f'https://www.bilibili.com/read/cv{cvid}',
        )
        if res['code'] == 0:
            return {'liked': liked, 'already': False, 'verified': True}
        if liked and res['code'] == 65006:
            return {'liked': True, 'already': True, 'verified': True}
        raise _map_bili_error(res['code'], '专栏点赞' if liked else '取消专栏点赞')

    def favorite_article(self, cvid: int, *, favorited: bool = True) -> dict:
        if type(cvid) is not int or cvid <= 0:
            raise BilibiliAccountError('INVALID_TARGET', '专栏编号无效。')
        cookies, _ = self._require_cookies()
        endpoint = '/x/article/favorites/add' if favorited else '/x/article/favorites/del'
        res, _ = _http_json(
            _API_HOST,
            'POST',
            endpoint,
            cookies=cookies,
            form={'id': cvid, 'csrf': cookies['bili_jct']},
            referer=f'https://www.bilibili.com/read/cv{cvid}',
        )
        if res['code'] == 0:
            return {'favorited': favorited, 'folderTitle': '专栏收藏', 'already': False, 'verified': True}
        raise _map_bili_error(res['code'], '专栏收藏' if favorited else '取消专栏收藏')

    def fetch_inbox(self, *, limit: int = 10) -> list[dict]:
        """Fetch recent Bilibili 'reply me' and '@ me' inbox items for safe reply consideration."""
        cookies, meta = self._require_cookies()
        own_mid = meta.get('mid')
        cap = max(2, min(int(limit), 20))
        collected: list[dict] = []
        seen_ids: set[str] = set()

        for kind, path in (
            ('reply', '/x/msgfeed/reply?platform=web&build=0&mobi_app=web'),
            ('at', '/x/msgfeed/at?platform=web&build=0&mobi_app=web'),
        ):
            try:
                res, _ = _http_json(_API_HOST, 'GET', path, cookies=cookies, referer='https://message.bilibili.com/')
            except BilibiliAccountError:
                continue
            if res.get('code') != 0 or not isinstance(res.get('data'), dict):
                continue
            rows = res['data'].get('items')
            if not isinstance(rows, list):
                continue
            for row in rows[:cap]:
                if not isinstance(row, dict):
                    continue
                msg_id = row.get('id')
                if type(msg_id) is not int or msg_id <= 0:
                    continue
                key = f'{kind}:{msg_id}'
                if key in seen_ids:
                    continue
                user = row.get('user') if isinstance(row.get('user'), dict) else {}
                if own_mid and user.get('mid') == own_mid:
                    continue
                item = row.get('item') if isinstance(row.get('item'), dict) else {}
                biz_id = item.get('business_id')
                subject_id = item.get('subject_id')
                source_id = item.get('source_id')
                if type(biz_id) is not int or biz_id not in (1, 11, 12, 17):
                    continue
                if type(subject_id) is not int or subject_id <= 0 or type(source_id) is not int or source_id <= 0:
                    continue
                root_id = item.get('root_id') if (type(item.get('root_id')) is int and item['root_id'] > 0) else source_id
                content = _clean_text(item.get('source_content'), 500)
                if not content:
                    continue
                seen_ids.add(key)
                collected.append({
                    'inboxId': key,
                    'kind': kind,
                    'businessId': biz_id,
                    'oid': subject_id,
                    'root': root_id,
                    'rpid': source_id,
                    'author': _clean_text(user.get('nickname'), 64) or 'B 站用户',
                    'title': _clean_text(item.get('title'), 160) or 'B 站互动',
                    'message': content,
                    'context': _clean_text(item.get('target_reply_content'), 300),
                    'uri': _clean_text(item.get('uri'), 300),
                    'atTime': int(row.get('reply_time') or row.get('at_time') or 0),
                })
        collected.sort(key=lambda x: x['atTime'], reverse=True)
        return collected[:cap]

    def resolve_aid(self, bvid: str, *, cookies: dict[str, str] | None = None) -> int:
        clean_bv = bilibili.target_bvid(bvid)
        res, _ = _http_json(
            _API_HOST,
            'GET',
            '/x/web-interface/view?bvid=' + clean_bv,
            cookies=cookies,
            referer=f'https://www.bilibili.com/video/{clean_bv}/',
        )
        if res['code'] != 0:
            raise _map_bili_error(res['code'], '查询视频编号')
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        aid = data.get('aid')
        if type(aid) is not int or aid <= 0:
            raise BilibiliAccountError('BILIBILI_FORMAT', '未能获取该视频的 AV 号（aid）。')
        return aid

    def _optional_cookies(self) -> dict[str, str] | None:
        try:
            cookies, _ = self._require_cookies()
            return cookies
        except BilibiliAccountError:
            return None

    def discover_recommended_videos(self, *, ps: int = 15) -> list[dict[str, str]]:
        """Discover unwatched videos from Bilibili homepage recommendations (falling back to popular page 2)."""
        cookies = self._optional_cookies()
        limit = max(5, min(int(ps), 20))
        items: list[dict[str, str]] = []
        seen: set[str] = set()

        def collect(rows, source_tag: str) -> None:
            if not isinstance(rows, list):
                return
            for row in rows:
                if not isinstance(row, dict):
                    continue
                raw_bv = row.get('bvid')
                if not isinstance(raw_bv, str):
                    continue
                try:
                    bvid = bilibili.target_bvid(raw_bv)
                except bilibili.BilibiliError:
                    continue
                if bvid in seen:
                    continue
                title = _clean_text(row.get('title'), 160)
                if not title:
                    continue
                owner = row.get('owner') if isinstance(row.get('owner'), dict) else {}
                author = _clean_text(owner.get('name'), 100) or 'B 站 UP 主'
                desc = _clean_text(row.get('desc') or row.get('rcmd_reason', {}).get('content') if isinstance(row.get('rcmd_reason'), dict) else row.get('desc'), 1200)
                seen.add(bvid)
                items.append({
                    'bvid': bvid,
                    'title': title,
                    'author': author,
                    'description': desc,
                    'feedSource': source_tag,
                })
                if len(items) >= limit:
                    break

        try:
            res, _ = _http_json(
                _API_HOST,
                'GET',
                f'/x/web-interface/index/top/rcmd?fresh_type=3&version=1&ps={limit}',
                cookies=cookies,
                referer='https://www.bilibili.com/',
            )
            if res.get('code') == 0 and isinstance(res.get('data'), dict):
                collect(res['data'].get('item'), 'recommended')
        except BilibiliAccountError:
            pass

        if not items:
            try:
                res2, _ = _http_json(
                    _API_HOST,
                    'GET',
                    f'/x/web-interface/popular?ps={limit}&pn=2',
                    cookies=cookies,
                    referer='https://www.bilibili.com/',
                )
                if res2.get('code') == 0 and isinstance(res2.get('data'), dict):
                    collect(res2['data'].get('list'), 'popular_more')
            except BilibiliAccountError:
                pass
        return items

    def verify_like(self, bvid: str, *, cookies: dict[str, str] | None = None) -> bool | None:
        clean_bv = bilibili.target_bvid(bvid)
        auth = cookies or self._optional_cookies()
        if not auth:
            return None
        try:
            res, _ = _http_json(
                _API_HOST,
                'GET',
                '/x/web-interface/archive/has/like?bvid=' + clean_bv,
                cookies=auth,
                referer=f'https://www.bilibili.com/video/{clean_bv}/',
            )
            if res.get('code') == 0 and type(res.get('data')) is int:
                return res['data'] == 1
        except BilibiliAccountError:
            return None
        return None

    def verify_favorite(self, bvid: str, aid: int, *, cookies: dict[str, str] | None = None) -> bool | None:
        clean_bv = bilibili.target_bvid(bvid)
        auth = cookies or self._optional_cookies()
        if not auth or type(aid) is not int or aid <= 0:
            return None
        try:
            res, _ = _http_json(
                _API_HOST,
                'GET',
                f'/x/v2/fav/video/favoured?aid={aid}',
                cookies=auth,
                referer=f'https://www.bilibili.com/video/{clean_bv}/',
            )
            data = res.get('data') if isinstance(res.get('data'), dict) else {}
            if res.get('code') == 0 and type(data.get('favoured')) is bool:
                return data['favoured']
        except BilibiliAccountError:
            return None
        return None

    def _find_rpid_in_feed(
        self,
        referer: str,
        oid: int,
        rpid: int,
        *,
        reply_type: int = 1,
        root: int | None,
        cookies: dict[str, str] | None,
    ) -> bool | None:
        def has_rpid_in_tree(rows) -> bool:
            if not isinstance(rows, list):
                return False
            for r in rows:
                if not isinstance(r, dict):
                    continue
                if r.get('rpid') == rpid:
                    return True
                sub = r.get('replies')
                if isinstance(sub, list) and any(isinstance(s, dict) and s.get('rpid') == rpid for s in sub):
                    return True
            return False

        try:
            # 1) Primary: Bilibili's exact anchor-jump endpoint locates any specific rpid (top-level or sub-reply)
            # accurately even on busy hot videos where anonymous /main only returns 3 recent items.
            jump_res, _ = _http_json(
                _API_HOST,
                'GET',
                f'/x/v2/reply/jump?type={reply_type}&oid={oid}&rpid={rpid}',
                cookies=cookies,
                referer=referer,
            )
            if jump_res.get('code') == 0 and isinstance(jump_res.get('data'), dict):
                jdata = jump_res['data']
                if has_rpid_in_tree(jdata.get('replies')) or has_rpid_in_tree(jdata.get('top_replies')):
                    return True
                if root is None:
                    return False

            if root is not None and root > 0:
                res, _ = _http_json(
                    _API_HOST,
                    'GET',
                    f'/x/v2/reply/reply?type={reply_type}&oid={oid}&root={root}&ps=20&pn=1',
                    cookies=cookies,
                    referer=referer,
                )
                if res.get('code') != 0 or not isinstance(res.get('data'), dict):
                    return None
                data = res['data']
                if has_rpid_in_tree(data.get('replies')):
                    return True
                page = data.get('page') if isinstance(data.get('page'), dict) else {}
                count = page.get('count') if type(page.get('count')) is int else 0
                if count > 20:
                    last_pn = (count + 19) // 20
                    res_last, _ = _http_json(
                        _API_HOST,
                        'GET',
                        f'/x/v2/reply/reply?type={reply_type}&oid={oid}&root={root}&ps=20&pn={last_pn}',
                        cookies=cookies,
                        referer=referer,
                    )
                    if res_last.get('code') == 0 and isinstance(res_last.get('data'), dict):
                        return has_rpid_in_tree(res_last['data'].get('replies'))
                return False

            # Fallback for non-jumpable endpoints
            for path in (
                f'/x/v2/reply/main?type={reply_type}&oid={oid}&mode=2&ps=20',
                f'/x/v2/reply?type={reply_type}&oid={oid}&sort=0&ps=20&pn=1',
            ):
                res, _ = _http_json(_API_HOST, 'GET', path, cookies=cookies, referer=referer)
                if res.get('code') != 0 or not isinstance(res.get('data'), dict):
                    continue
                data = res['data']
                if has_rpid_in_tree(data.get('replies')) or has_rpid_in_tree(data.get('top_replies')):
                    return True
                return False
            return None
        except BilibiliAccountError:
            return None

    def verify_comment(
        self,
        bvid: str | None,
        aid: int,
        rpid: int | None,
        *,
        reply_type: int = 1,
        root: int | None = None,
        cookies: dict[str, str] | None = None,
    ) -> dict:
        checked_at = int(time.time() * 1000)
        if type(rpid) is not int or rpid <= 0 or type(aid) is not int or aid <= 0:
            return {'status': 'unknown', 'label': '缺少评论编号，无法核验', 'checkedAt': checked_at}
        referer = f'https://www.bilibili.com/video/{bilibili.target_bvid(bvid)}/' if bvid else (
            f'https://www.bilibili.com/read/cv{aid}' if reply_type == 12 else 'https://www.bilibili.com/'
        )
        # Anonymous check sends only non-auth buvid3 fingerprint (no SESSDATA) so Bilibili doesn't reject with -352.
        anon_cookies = self._with_buvid(None)
        public_seen = self._find_rpid_in_feed(referer, aid, rpid, reply_type=reply_type, root=root, cookies=anon_cookies)
        if public_seen is True:
            return {'status': 'public', 'label': '已核实公开可见', 'checkedAt': checked_at}
        auth = self._with_buvid(cookies or self._optional_cookies())
        self_seen = self._find_rpid_in_feed(referer, aid, rpid, reply_type=reply_type, root=root, cookies=auth) if auth and auth.get('SESSDATA') else None
        if self_seen is True:
            if public_seen is None:
                return {'status': 'submitted', 'label': '已发出（登录态已核实，站方限制匿名复查）', 'checkedAt': checked_at}
            return {'status': 'self_only', 'label': '仅自己可见（审核中或疑似限流）', 'checkedAt': checked_at}
        if public_seen is False or self_seen is False:
            return {'status': 'not_found', 'label': '未在最新评论中查到（可能审核中或被折叠）', 'checkedAt': checked_at}
        return {'status': 'unknown', 'label': '站方暂时无法回查，请稍后复核', 'checkedAt': checked_at}

    def like_video(self, bvid: str, *, liked: bool = True) -> dict:
        clean_bv = bilibili.target_bvid(bvid)
        cookies, _ = self._require_cookies()
        res, _ = _http_json(
            _API_HOST,
            'POST',
            '/x/web-interface/archive/like',
            cookies=cookies,
            form={'bvid': clean_bv, 'like': 1 if liked else 2, 'csrf': cookies['bili_jct']},
            referer=f'https://www.bilibili.com/video/{clean_bv}/',
        )
        code = res['code']
        if code == 0:
            actual = self.verify_like(clean_bv, cookies=cookies)
            return {'liked': liked, 'already': False, 'verified': actual == liked if actual is not None else None, 'actualLiked': actual}
        if liked and code == 65006:
            actual = self.verify_like(clean_bv, cookies=cookies)
            return {'liked': True, 'already': True, 'verified': actual is True if actual is not None else None, 'actualLiked': actual}
        if not liked and code == 65004:
            actual = self.verify_like(clean_bv, cookies=cookies)
            return {'liked': False, 'already': True, 'verified': actual is False if actual is not None else None, 'actualLiked': actual}
        raise _map_bili_error(code, '点赞' if liked else '取消点赞')

    def favorite_video(self, bvid: str, *, aid: int | None = None, media_id: int | None = None, favorited: bool = True) -> dict:
        clean_bv = bilibili.target_bvid(bvid)
        cookies, meta = self._require_cookies()
        video_aid = aid if (type(aid) is int and aid > 0) else self.resolve_aid(clean_bv, cookies=cookies)
        target_fid = media_id if (type(media_id) is int and media_id > 0) else meta.get('defaultFavId')
        folders = list(meta.get('favFolders') or [])
        if not target_fid:
            mid = meta.get('mid')
            if isinstance(mid, int):
                folders = self._fetch_fav_folders(cookies, mid)
                if folders:
                    target_fid = folders[0]['id']
                    with config_lock(self._lock):
                        latest = self._read_meta()
                        latest['favFolders'] = folders
                        latest['defaultFavId'] = target_fid
                        self._write_meta(latest)
        if not target_fid:
            raise BilibiliAccountError('BILIBILI_FAV_MISSING', '未找到可用的 B 站收藏夹，请先在设定页刷新收藏夹。')
        form: dict[str, object] = {
            'rid': video_aid,
            'type': 2,
            'csrf': cookies['bili_jct'],
        }
        if favorited:
            form['add_media_ids'] = target_fid
        else:
            form['del_media_ids'] = target_fid
        res, _ = _http_json(
            _API_HOST,
            'POST',
            '/x/v3/fav/resource/deal',
            cookies=cookies,
            form=form,
            referer=f'https://www.bilibili.com/video/{clean_bv}/',
        )
        code = res['code']
        folder_title = next((f['title'] for f in folders if f['id'] == target_fid), '默认收藏夹')
        if code == 0:
            actual = self.verify_favorite(clean_bv, video_aid, cookies=cookies)
            return {
                'favorited': favorited, 'aid': video_aid, 'mediaId': target_fid, 'folderTitle': folder_title,
                'already': False, 'verified': actual == favorited if actual is not None else None, 'actualFavorited': actual,
            }
        if favorited and code == 11201:
            actual = self.verify_favorite(clean_bv, video_aid, cookies=cookies)
            return {
                'favorited': True, 'aid': video_aid, 'mediaId': target_fid, 'folderTitle': folder_title,
                'already': True, 'verified': actual is True if actual is not None else None, 'actualFavorited': actual,
            }
        raise _map_bili_error(code, '收藏' if favorited else '取消收藏')

    def list_comments(self, bvid: str | None = None, *, aid: int | None = None, reply_type: int = 1, limit: int = 8) -> dict:
        clean_bv = bilibili.target_bvid(bvid) if bvid else None
        cookies = None
        try:
            cookies, _ = self._require_cookies()
        except BilibiliAccountError:
            cookies = None
        if type(aid) is int and aid > 0:
            target_oid = aid
        elif clean_bv:
            target_oid = self.resolve_aid(clean_bv, cookies=cookies)
        else:
            raise BilibiliAccountError('INVALID_TARGET', '缺少评论区目标编号。')
        size = max(1, min(int(limit), 15))
        referer = f'https://www.bilibili.com/video/{clean_bv}/' if clean_bv else (
            f'https://www.bilibili.com/read/cv{target_oid}' if reply_type == 12 else 'https://www.bilibili.com/'
        )
        res, _ = _http_json(
            _API_HOST,
            'GET',
            f'/x/v2/reply?type={reply_type}&oid={target_oid}&sort=2&ps={size}&pn=1',
            cookies=cookies,
            referer=referer,
        )
        if res['code'] != 0:
            raise _map_bili_error(res['code'], '读取评论区')
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        seen: set[int] = set()
        items: list[dict] = []
        for source in (data.get('hots') or [], data.get('replies') or []):
            if not isinstance(source, list):
                continue
            for row in source:
                if not isinstance(row, dict) or type(row.get('rpid')) is not int:
                    continue
                rpid = row['rpid']
                if rpid in seen:
                    continue
                seen.add(rpid)
                member = row.get('member') if isinstance(row.get('member'), dict) else {}
                content = row.get('content') if isinstance(row.get('content'), dict) else {}
                text = _clean_text(content.get('message'), 500)
                if not text:
                    continue
                root_id = row.get('root') if (type(row.get('root')) is int and row['root'] > 0) else rpid
                items.append({
                    'rpid': rpid,
                    'root': root_id,
                    'author': _clean_text(member.get('uname'), 64) or 'B 站用户',
                    'message': text,
                    'likes': int(row['like']) if type(row.get('like')) is int else 0,
                    'ctime': int(row['ctime']) if type(row.get('ctime')) is int else 0,
                })
                if len(items) >= size:
                    break
            if len(items) >= size:
                break
        return {'aid': target_oid, 'comments': items}

    def post_comment(
        self,
        bvid: str | None,
        message: str,
        *,
        aid: int | None = None,
        reply_type: int = 1,
        root: int | None = None,
        parent: int | None = None,
        incoming_text: str = '',
        enforce_compliance: bool = True,
        verify: bool = True,
        verify_delay: float = 1.6,
    ) -> dict:
        clean_bv = bilibili.target_bvid(bvid) if bvid else None
        if not isinstance(message, str):
            raise BilibiliAccountError('INVALID_COMMENT', '请输入有效的评论或回复内容。')
        clean_msg = _clean_text(message, 500)
        if not clean_msg:
            raise BilibiliAccountError('INVALID_COMMENT', '评论或回复内容不能为空。')
        if enforce_compliance:
            ok, reason = compliance.check_outgoing_text(clean_msg, incoming=incoming_text)
            if not ok:
                raise BilibiliAccountError('BILIBILI_COMPLIANCE', reason)
        if root is not None and (type(root) is not int or root <= 0):
            raise BilibiliAccountError('INVALID_PARAMS', '回复目标楼层编号无效。')
        if parent is not None and (type(parent) is not int or parent <= 0):
            raise BilibiliAccountError('INVALID_PARAMS', '回复目标评论编号无效。')
        cookies, _ = self._require_cookies()
        if type(aid) is int and aid > 0:
            target_oid = aid
        elif clean_bv:
            target_oid = self.resolve_aid(clean_bv, cookies=cookies)
        else:
            raise BilibiliAccountError('INVALID_TARGET', '缺少评论目标编号。')
        effective_root = root if root is not None else (parent if parent is not None else None)
        referer = f'https://www.bilibili.com/video/{clean_bv}/' if clean_bv else (
            f'https://www.bilibili.com/read/cv{target_oid}' if reply_type == 12 else 'https://www.bilibili.com/'
        )
        form: dict[str, object] = {
            'type': reply_type,
            'oid': target_oid,
            'message': clean_msg,
            'plat': 1,
            'csrf': cookies['bili_jct'],
        }
        if effective_root is not None:
            form['root'] = effective_root
            form['parent'] = parent if parent is not None else effective_root
        res, _ = _http_json(
            _API_HOST,
            'POST',
            '/x/v2/reply/add',
            cookies=cookies,
            form=form,
            referer=referer,
        )
        if res['code'] != 0:
            raise _map_bili_error(res['code'], '回复评论' if effective_root else '发表评论')
        data = res.get('data') if isinstance(res.get('data'), dict) else {}
        rpid = data.get('rpid') if type(data.get('rpid')) is int else None
        verification = None
        if verify:
            if verify_delay > 0:
                time.sleep(min(verify_delay, 2.0))
            verification = self.verify_comment(clean_bv, target_oid, rpid, reply_type=reply_type, root=effective_root, cookies=cookies)
        return {
            'aid': target_oid,
            'rpid': rpid,
            'root': effective_root,
            'replyType': reply_type,
            'message': clean_msg,
            'isReply': bool(effective_root),
            'verification': verification,
        }

    def verify_video_actions(
        self,
        bvid: str | None,
        *,
        aid: int | None = None,
        reply_type: int = 1,
        comments: list[dict] | None = None,
    ) -> dict:
        clean_bv = bilibili.target_bvid(bvid) if bvid else None
        cookies, _ = self._require_cookies()
        if type(aid) is int and aid > 0:
            target_oid = aid
        elif clean_bv:
            target_oid = self.resolve_aid(clean_bv, cookies=cookies)
        else:
            raise BilibiliAccountError('INVALID_TARGET', '缺少目标编号。')
        actual_liked = self.verify_like(clean_bv, cookies=cookies) if clean_bv else None
        actual_fav = self.verify_favorite(clean_bv, target_oid, cookies=cookies) if clean_bv else None
        checked_at = int(time.time() * 1000)
        checked_comments = []
        for entry in (comments or [])[:15]:
            if not isinstance(entry, dict):
                continue
            item = dict(entry)
            item['verification'] = self.verify_comment(
                clean_bv,
                target_oid,
                item.get('rpid'),
                reply_type=int(item.get('replyType') or reply_type),
                root=item.get('root'),
                cookies=cookies,
            )
            checked_comments.append(item)
        return {
            'aid': target_oid,
            'liked': actual_liked,
            'favorited': actual_fav,
            'checkedAt': checked_at,
            'comments': checked_comments,
        }

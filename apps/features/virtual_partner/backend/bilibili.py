"""Anonymous, read-only Bilibili video metadata for a partner outing."""
from __future__ import annotations

import http.client
import json
import re
import time

from . import transport


_HOST = 'api.bilibili.com'
_BV = re.compile(r'BV[1-9A-HJ-NP-Za-km-z]{10}')
_VIDEO_URL = re.compile(r'(?ai:https://www\.bilibili\.com)/video/(' + _BV.pattern + r')/?(?:\?[^#]*)?(?:#.*)?')
_COUNT = 5
_MAX_BYTES = 2 * 1024 * 1024
_TIMEOUT = 5


class BilibiliError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _invalid_metadata():
    return BilibiliError('BILIBILI_FORMAT', 'B 站返回的视频资料格式异常，请稍后重试。')


def target_bvid(value):
    """Extract an ID. The original URL is never stored or requested."""
    if isinstance(value, str) and len(value) <= 2048:
        text = value.strip(' ')
        if _BV.fullmatch(text):
            return text
        if text.isprintable() and '\\' not in text and not any(c.isspace() for c in text):
            match = _VIDEO_URL.fullmatch(text)
            if match:
                return match[1]
    raise BilibiliError('INVALID_TARGET', '请填写有效的 BV 号，或 https://www.bilibili.com/video/ 开头的视频链接。')


def _connect(deadline: float):
    host = _HOST
    try:
        return transport.connect(host, deadline)
    except transport.DNSBusy:
        raise BilibiliError('BILIBILI_DNS', 'B 站域名解析繁忙，请稍后重试。') from None
    except transport.NonPublicAddress:
        raise BilibiliError('BILIBILI_ADDRESS', 'B 站域名解析到了非公网地址，本次操作已中止。') from None


def _read_body(response):
    if response.status != 200:
        raise BilibiliError('BILIBILI_HTTP', f'B 站返回 HTTP {response.status}，暂时无法匿名读取。')
    if (response.headers.get_content_type() != 'application/json'
            or response.getheader('Content-Encoding', 'identity').lower() != 'identity'):
        raise _invalid_metadata()
    try:
        raw = transport.read_bounded(response, _MAX_BYTES)
    except transport.ResponseLimit:
        raise BilibiliError('BILIBILI_LIMIT', 'B 站返回内容超过安全读取上限。') from None
    except transport.IncompleteBody:
        raise BilibiliError('BILIBILI_FORMAT', 'B 站返回的数据不完整，请稍后重试。') from None
    return raw
    return raw


def _request(path):
    deadline = time.monotonic() + _TIMEOUT
    try:
        with _connect(deadline) as sock:
            headers = {
                'Accept': 'application/json', 'User-Agent': 'MokuDesk-VirtualPartner',
                'Accept-Encoding': 'identity',
            }
            with transport.request(sock, _HOST, deadline, 'GET', path, headers) as response:
                raw = _read_body(response)
    except TimeoutError:
        raise BilibiliError('BILIBILI_TIMEOUT', '读取 B 站资料超时，请稍后重试。') from None
    except (OSError, http.client.HTTPException):
        raise BilibiliError('BILIBILI_NETWORK', '未收到 B 站的完整响应，请检查网络后重试。') from None
    def unique_fields(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    try:
        result = json.loads(raw.decode('utf-8'), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise _invalid_metadata() from None
    if not isinstance(result, dict) or type(result.get('code')) is not int:
        raise _invalid_metadata()
    if result['code'] != 0:
        raise BilibiliError('BILIBILI_UNAVAILABLE', f'B 站暂不提供这份公开资料（代码 {result["code"]}）。')
    if not isinstance(result.get('data'), dict):
        raise _invalid_metadata()
    return result['data']


def _text(value, limit, *, required=True):
    if not isinstance(value, str) or re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]', value):
        raise _invalid_metadata()
    value = value.strip()
    if required and not value:
        raise _invalid_metadata()
    return value[:limit]


def _video(row):
    if not isinstance(row, dict) or not isinstance(row.get('owner'), dict):
        raise _invalid_metadata()
    bvid = row.get('bvid')
    if not isinstance(bvid, str) or not _BV.fullmatch(bvid):
        raise _invalid_metadata()
    return {'bvid': bvid, 'title': _text(row.get('title'), 160),
            'author': _text(row['owner'].get('name'), 100),
            'description': _text(row.get('desc'), 1200, required=False)}


def discover_videos() -> list[dict[str, str]]:
    rows = _request(f'/x/web-interface/popular?ps={_COUNT}&pn=1').get('list')
    if not isinstance(rows, list) or len(rows) > _COUNT:
        raise _invalid_metadata()
    videos = [_video(row) for row in rows]
    if len({video['bvid'] for video in videos}) != len(videos):
        raise _invalid_metadata()
    return videos


def read_video(bvid: str) -> dict[str, str]:
    if not isinstance(bvid, str) or not _BV.fullmatch(bvid):
        raise BilibiliError('BILIBILI_ID', '需要有效的 B 站视频 BV 号。')
    video = _video(_request('/x/web-interface/view?bvid=' + bvid))
    if video['bvid'] != bvid:
        raise _invalid_metadata()
    return video

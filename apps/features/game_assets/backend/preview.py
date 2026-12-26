"""Read-only, bounded previews for ordinary files inside a validated resource root."""
from __future__ import annotations

import base64
import codecs
import io
import os
import re
import struct
from pathlib import Path
from typing import BinaryIO

from PIL import Image, ImageOps

from opendesk_worker.protocol import ProtocolError


IMAGE_FORMATS = {
    '.png': 'PNG', '.jpg': 'JPEG', '.jpeg': 'JPEG', '.bmp': 'BMP', '.tga': 'TGA',
    '.dds': 'DDS', '.psd': 'PSD', '.gif': 'GIF', '.webp': 'WEBP', '.tif': 'TIFF', '.tiff': 'TIFF',
}
MEDIA_TYPES = {
    '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.oga': 'audio/ogg', '.mp3': 'audio/mpeg',
    '.flac': 'audio/flac', '.m4a': 'audio/mp4', '.aac': 'audio/aac', '.opus': 'audio/ogg',
    '.mp4': 'video/mp4', '.m4v': 'video/mp4', '.webm': 'video/webm', '.ogv': 'video/ogg',
    '.mov': 'video/quicktime',
}
UNITY_TEXT = {
    '.anim', '.prefab', '.mat', '.unity', '.asset', '.controller', '.overridecontroller',
    '.playable', '.mask', '.physicmaterial', '.physicsmaterial2d', '.rendertexture', '.meta',
    '.guiskin', '.mixer', '.spriteatlas', '.cubemap', '.terrainlayer', '.shadervariants',
}
PLAIN_TEXT = {
    '.txt', '.csv', '.tsv', '.json', '.xml', '.shader', '.cginc', '.hlsl', '.glsl', '.compute',
    '.shadergraph', '.atlas', '.fnt', '.srt', '.vtt', '.uss', '.uxml',
}

MAX_IMAGE_BYTES = 128 * 1024**2
MAX_PIXELS = 32 * 1024**2
MAX_TEXT_BYTES = 96 * 1024
MAX_MEDIA_BYTES = 64 * 1024**2
CHUNK_BYTES = 768 * 1024


def _none(message: str) -> dict:
    return {'kind': 'none', 'facts': {}, 'message': message}


def _base64(data: bytes) -> str:
    return base64.b64encode(data).decode('ascii')


def _image(stream: BinaryIO, fmt: str, small: bool) -> dict:
    if os.fstat(stream.fileno()).st_size > MAX_IMAGE_BYTES:
        raise ProtocolError('IMAGE_LIMIT', '图片超过 128 MiB，请在原制作工具中查看。')
    try:
        # Limit the decoder itself. In particular, never try EPS or other external renderers.
        with Image.open(stream, formats=(fmt,)) as source:
            width, height = source.size
            if max(width, height) > 16384 or width * height > MAX_PIXELS:
                raise ProtocolError('IMAGE_LIMIT', '图片超过 3,355 万像素或边长超过 16,384，已跳过预览。')
            facts = {'格式': fmt, '原始尺寸': f'{width} × {height}', '颜色模式': source.mode}
            edge = 160 if small else 1280
            source.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            image = ImageOps.exif_transpose(source).convert('RGBA')
            image.info.clear()
            # Preserve transparency without forwarding any embedded source metadata.
            limit = 32 * 1024 if small else 1536 * 1024
            while True:
                buffer = io.BytesIO()
                image.save(buffer, 'WEBP', quality=85, method=2)
                url = 'data:image/webp;base64,' + _base64(buffer.getvalue())
                if len(url) <= limit:
                    break
                edge //= 2
                image.thumbnail((edge, edge), Image.Resampling.LANCZOS)
            facts['预览尺寸'] = f'{image.width} × {image.height}'
            message = '仅显示 PSD 合成图。' if fmt == 'PSD' else ''
            if fmt in ('GIF', 'WEBP', 'PNG') and getattr(source, 'is_animated', False):
                message = '动图仅显示首帧。'
            return {'kind': 'image', 'facts': facts, 'message': message, 'dataUrl': url}
    except (Image.DecompressionBombError, OSError, ValueError, EOFError, IndexError,
            SyntaxError, KeyError, OverflowError, NotImplementedError, struct.error) as exc:
        raise ProtocolError('IMAGE_DECODE', '无法解码此图片，请检查文件完整性及图片编码。') from exc


def thumbnail(path: Path) -> str:
    fmt = IMAGE_FORMATS.get(path.suffix.lower())
    if not fmt:
        raise ProtocolError('INVALID_PARAMS', '该资源不支持图片缩略图。')
    try:
        with path.open('rb') as stream:
            return _image(stream, fmt, True)['dataUrl']
    except OSError as exc:
        raise ProtocolError('PREVIEW_READ', '无法读取图片，请检查权限并刷新目录。') from exc


_SENSITIVE_NAME = re.compile(
    r'password|passwd|secret|credential|token|private[_.-]?key|keystore|auth[_.-]|'
    r'^auth$|^\.env|^appsettings|^google-services|^local\.settings|^user(settings|prefs)|密码|密钥', re.I,
)
_SENSITIVE_CONTENT = re.compile(
    r'passw(?:or)?d|secret|(?:api|private|access|signing)[ _-]?key|'
    r'(?:access|refresh|auth|id|session)[ _-]?token|\btoken\b|authorization\b|bearer\s+|'
    r'://[^/\s:@]+:[^/\s@]+@|密码|口令|密钥|令牌', re.I,
)


def _unity_summary(text: str, truncated: bool) -> dict[str, str]:
    facts = {}
    labels = {
        'm_Name': '名称', 'm_SampleRate': '采样率', 'm_StartTime': '起点（秒）',
        'm_StopTime': '终点（秒）', 'm_LoopTime': '循环', 'guid': 'GUID',
    }
    objects = 0
    for line in text.splitlines():
        if line.startswith('--- !u!'):
            objects += 1
        if objects and line[:1].isalpha() and line.endswith(':'):
            facts.setdefault('首个对象', line[:100].rstrip(':'))
        key, _, value = line.strip().partition(':')
        if key in labels and value.strip():
            facts.setdefault(labels[key], value.strip()[:120])
    if objects:
        facts['片段对象数' if truncated else '对象数'] = str(objects)
    return facts


def _text(stream: BinaryIO, ext: str) -> dict:
    raw = stream.read(MAX_TEXT_BYTES + 1)
    truncated = len(raw) > MAX_TEXT_BYTES
    raw = raw[:MAX_TEXT_BYTES]
    encodings = ('utf-16',) if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)) else ('utf-8-sig', 'gb18030')
    for encoding in encodings:
        try:
            text = codecs.getincrementaldecoder(encoding)().decode(raw, final=not truncated)
            break
        except UnicodeDecodeError:
            continue
    else:
        return _none('无法识别文本编码，请在原工具中查看。')
    if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', text):
        return _none('二进制内容不支持文本预览。')
    if _SENSITIVE_CONTENT.search(text):
        return _none('可能包含敏感字段，已隐藏文本内容。')
    facts = {'编码': 'UTF-8' if encoding == 'utf-8-sig' else encoding.upper()}
    if ext in UNITY_TEXT:
        facts.update(_unity_summary(text, truncated))
    message = '仅显示前 96 KiB，摘要也只覆盖此片段。' if truncated else ''
    return {'kind': 'text', 'facts': facts, 'message': message, 'text': text}


def _media_info(stream: BinaryIO, ext: str) -> dict:
    stat = os.fstat(stream.fileno())
    if not 0 < stat.st_size <= MAX_MEDIA_BYTES:
        raise ProtocolError('MEDIA_LIMIT', '仅支持非空且不超过 64 MiB 的媒体文件。')
    head = stream.read(12)
    mime = MEDIA_TYPES[ext]
    if ext == '.wav':
        valid = head.startswith((b'RIFF', b'RF64')) and head[8:] == b'WAVE'
    elif ext in ('.mp3', '.aac'):
        valid = head.startswith(b'ID3') or (len(head) >= 2 and head[0] == 255 and head[1] & 0xe0 == 0xe0)
    elif ext == '.flac':
        valid = head.startswith((b'fLaC', b'ID3'))
    elif ext == '.webm':
        valid = head.startswith(b'\x1aE\xdf\xa3')
    elif mime.endswith('/ogg'):
        valid = head.startswith(b'OggS')
    else:
        valid = head[4:8] in (b'ftyp', b'moov', b'mdat', b'wide')
    if not valid:
        raise ProtocolError('MEDIA_FORMAT', '文件头不符合媒体格式，请检查扩展名或文件完整性。')
    stamp = f'{stat.st_dev:x}-{stat.st_ino:x}-{stat.st_size:x}-{stat.st_mtime_ns:x}'
    return {'kind': mime.split('/')[0], 'facts': {'媒体格式': mime}, 'message': '',
            'mime': mime, 'size': stat.st_size, 'stamp': stamp}


def media_chunk(path: Path, stamp: str, offset: int) -> dict:
    ext = path.suffix.lower()
    if ext not in MEDIA_TYPES or type(offset) is not int or offset < 0 or not isinstance(stamp, str):
        raise ProtocolError('INVALID_PARAMS', '媒体类型、版本或起始位置不正确。')
    try:
        with path.open('rb') as stream:
            info = _media_info(stream, ext)
            if info['stamp'] != stamp:
                raise ProtocolError('MEDIA_CHANGED', '媒体文件发生变化，请重新选择。')
            if offset >= info['size']:
                raise ProtocolError('INVALID_PARAMS', '起始位置超出文件范围。')
            stream.seek(offset)
            length = min(CHUNK_BYTES, info['size'] - offset)
            chunk = stream.read(length)
            stream.seek(0)
            if len(chunk) != length or _media_info(stream, ext)['stamp'] != stamp:
                raise ProtocolError('MEDIA_CHANGED', '媒体文件发生变化，请重新选择。')
            return {'data': _base64(chunk), 'next': offset + length}
    except OSError as exc:
        raise ProtocolError('PREVIEW_READ', '无法读取媒体，请检查权限并刷新目录。') from exc


def preview(path: Path) -> dict:
    ext = path.suffix.lower()
    if ext in UNITY_TEXT or ext in PLAIN_TEXT:
        if _SENSITIVE_NAME.search(path.stem):
            return _none('可能是敏感配置，已隐藏文本内容。')
    elif ext not in IMAGE_FORMATS and ext not in MEDIA_TYPES:
        return _none('尚不支持此格式的内嵌预览，请使用原制作工具查看。')
    try:
        with path.open('rb') as stream:
            if ext in IMAGE_FORMATS:
                return _image(stream, IMAGE_FORMATS[ext], False)
            if ext in MEDIA_TYPES:
                return _media_info(stream, ext)
            return _text(stream, ext)
    except ProtocolError as exc:
        return _none(exc.message)
    except OSError as exc:
        raise ProtocolError('PREVIEW_READ', '无法读取资源，请检查权限并刷新目录。') from exc

"""Extract real Windows desktop/shell icons as bounded RGBA PNG data URLs."""
from __future__ import annotations

import base64
import ctypes
import ntpath
import os
import re
import struct
import uuid
import zlib
from pathlib import Path

from . import discovery

ICON_SIZE = 48
MAX_BITMAP_SIDE = 512
MAX_OUTPUT_SIDE = 64
MAX_PNG_BYTES = 32 * 1024
_APPS_FOLDER_PREFIX = "shell:AppsFolder\\"
_APP_ID_RE = re.compile(r"^[^\x00-\x1f\\/:*?\"<>|]{1,260}$")


def _clean_app_id(raw: str) -> str | None:
    value = raw.strip()
    if value.casefold().startswith(_APPS_FOLDER_PREFIX.casefold()):
        value = value[len(_APPS_FOLDER_PREFIX):]
    if not value or value in (".", "..") or ".." in value or not _APP_ID_RE.fullmatch(value):
        return None
    return value


def _candidate_for(raw: str, drives: set[str]) -> tuple[str, str, str] | None:
    """Return (kind, value, cache_key) for one safe local file or AppsFolder ID."""
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return None
    value = raw.strip()
    if value.casefold().startswith(_APPS_FOLDER_PREFIX.casefold()):
        app_id = _clean_app_id(value)
        if app_id is None:
            return None
        return ("app", _APPS_FOLDER_PREFIX + app_id, "app:" + app_id.casefold())
    if ntpath.isabs(value):
        resolved = discovery.resolve_local_file(value, drives)
        if resolved is None:
            return None
        path, info = resolved
        key = f"file:{ntpath.normcase(str(path))}|{info.st_mtime_ns}|{info.st_size}"
        return ("file", str(path), key)
    app_id = _clean_app_id(value)
    if app_id is None:
        return None
    return ("app", _APPS_FOLDER_PREFIX + app_id, "app:" + app_id.casefold())


def resolve_candidates(
    icon_source: str,
    target: str,
    drives: set[str] | None = None,
) -> tuple[str | None, list[tuple[str, str]]]:
    """Resolve ordered, validated icon extraction candidates and the primary cache key."""
    if os.name != "nt":
        return None, []
    allowed_drives = drives if drives is not None else discovery.local_drives()
    candidates: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    primary_key: str | None = None
    for raw in (icon_source, target):
        entry = _candidate_for(raw, allowed_drives)
        if entry is None:
            continue
        kind, value, key = entry
        if key in seen_keys:
            continue
        seen_keys.add(key)
        if primary_key is None:
            primary_key = key
        candidates.append((kind, value))
    return primary_key, candidates


def _encode_png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    stride = width * 4
    raw = bytearray((stride + 1) * height)
    dst = 0
    for y in range(height):
        raw[dst] = 0
        dst += 1
        src = y * stride
        raw[dst : dst + stride] = rgba[src : src + stride]
        dst += stride
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + chunk(b"IEND", b"")
    )


def _downscale_rgba(width: int, height: int, rgba: bytes, max_side: int) -> tuple[int, int, bytes]:
    if width <= max_side and height <= max_side:
        return width, height, rgba
    scale = max(width, height) / max_side
    out_w = max(1, round(width / scale))
    out_h = max(1, round(height / scale))
    out = bytearray(out_w * out_h * 4)
    for oy in range(out_h):
        y0 = int(oy * height / out_h)
        y1 = max(y0 + 1, int((oy + 1) * height / out_h))
        for ox in range(out_w):
            x0 = int(ox * width / out_w)
            x1 = max(x0 + 1, int((ox + 1) * width / out_w))
            rs = gs = bs = a_s = count = 0
            for sy in range(y0, y1):
                row_off = sy * width * 4
                for sx in range(x0, x1):
                    idx = row_off + sx * 4
                    a = rgba[idx + 3]
                    rs += rgba[idx] * a
                    gs += rgba[idx + 1] * a
                    bs += rgba[idx + 2] * a
                    a_s += a
                    count += 1
            di = (oy * out_w + ox) * 4
            if a_s > 0:
                out[di] = min(255, rs // a_s)
                out[di + 1] = min(255, gs // a_s)
                out[di + 2] = min(255, bs // a_s)
                out[di + 3] = min(255, a_s // count)
    return out_w, out_h, bytes(out)


def _bgra_to_png_data_url(width: int, height: int, bgra: bytes) -> str | None:
    if not (1 <= width <= MAX_BITMAP_SIDE and 1 <= height <= MAX_BITMAP_SIDE):
        return None
    if len(bgra) != width * height * 4:
        return None
    has_alpha = any(bgra[i] != 0 for i in range(3, len(bgra), 4))
    rgba = bytearray(len(bgra))
    rgba[0::4] = bgra[2::4]
    rgba[1::4] = bgra[1::4]
    rgba[2::4] = bgra[0::4]
    if has_alpha:
        rgba[3::4] = bgra[3::4]
    else:
        rgba[3::4] = b"\xff" * (width * height)
    out_w, out_h, final_rgba = _downscale_rgba(width, height, bytes(rgba), MAX_OUTPUT_SIDE)
    png = _encode_png_rgba(out_w, out_h, final_rgba)
    if len(png) > MAX_PNG_BYTES:
        out_w, out_h, final_rgba = _downscale_rgba(out_w, out_h, final_rgba, 32)
        png = _encode_png_rgba(out_w, out_h, final_rgba)
    if len(png) > MAX_PNG_BYTES:
        return None
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


if os.name == "nt":
    import ctypes.wintypes as _wt

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_ulong),
            ("Data2", ctypes.c_ushort),
            ("Data3", ctypes.c_ushort),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def _guid(text: str) -> _GUID:
        value = _GUID()
        ctypes.memmove(ctypes.byref(value), uuid.UUID(text).bytes_le, 16)
        return value

    class _SIZE(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    class _BITMAP(ctypes.Structure):
        _fields_ = [
            ("bmType", ctypes.c_long),
            ("bmWidth", ctypes.c_long),
            ("bmHeight", ctypes.c_long),
            ("bmWidthBytes", ctypes.c_long),
            ("bmPlanes", ctypes.c_ushort),
            ("bmBitsPixel", ctypes.c_ushort),
            ("bmBits", ctypes.c_void_p),
        ]

    class _BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", _wt.DWORD),
            ("biWidth", _wt.LONG),
            ("biHeight", _wt.LONG),
            ("biPlanes", _wt.WORD),
            ("biBitCount", _wt.WORD),
            ("biCompression", _wt.DWORD),
            ("biSizeImage", _wt.DWORD),
            ("biXPelsPerMeter", _wt.LONG),
            ("biYPelsPerMeter", _wt.LONG),
            ("biClrUsed", _wt.DWORD),
            ("biClrImportant", _wt.DWORD),
        ]

    _IID_SHELL_ITEM_IMAGE_FACTORY = _guid("bcc18b79-ba16-442f-80c4-8a59c30c463b")
    _SIIGBF_RESIZETOFIT = 0x00
    _SIIGBF_ICONONLY = 0x04
    _COINIT_APARTMENTTHREADED = 0x02

    _ole32 = ctypes.windll.ole32
    _shell32 = ctypes.windll.shell32
    _gdi32 = ctypes.windll.gdi32
    _user32 = ctypes.windll.user32

    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, _wt.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.c_long
    _ole32.CoUninitialize.argtypes = []
    _ole32.CoUninitialize.restype = None

    _shell32.SHCreateItemFromParsingName.argtypes = [
        _wt.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(_GUID),
        ctypes.POINTER(ctypes.c_void_p),
    ]
    _shell32.SHCreateItemFromParsingName.restype = ctypes.c_long

    _gdi32.GetObjectW.argtypes = [_wt.HGDIOBJ, ctypes.c_int, ctypes.c_void_p]
    _gdi32.GetObjectW.restype = ctypes.c_int
    _gdi32.GetDIBits.argtypes = [
        _wt.HDC, _wt.HBITMAP, _wt.UINT, _wt.UINT, ctypes.c_void_p, ctypes.c_void_p, _wt.UINT,
    ]
    _gdi32.GetDIBits.restype = ctypes.c_int
    _gdi32.DeleteObject.argtypes = [_wt.HGDIOBJ]
    _gdi32.DeleteObject.restype = _wt.BOOL

    _user32.GetDC.argtypes = [_wt.HWND]
    _user32.GetDC.restype = _wt.HDC
    _user32.ReleaseDC.argtypes = [_wt.HWND, _wt.HDC]
    _user32.ReleaseDC.restype = ctypes.c_int

    _GetImageProto = ctypes.WINFUNCTYPE(
        ctypes.c_long, ctypes.c_void_p, _SIZE, ctypes.c_int, ctypes.POINTER(_wt.HBITMAP),
    )
    _ReleaseProto = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)


def _extract_shell_icon(parsing_name: str, size: int = ICON_SIZE) -> str | None:
    if os.name != "nt":
        return None
    factory = ctypes.c_void_p()
    hr = _shell32.SHCreateItemFromParsingName(
        parsing_name, None, ctypes.byref(_IID_SHELL_ITEM_IMAGE_FACTORY), ctypes.byref(factory),
    )
    if hr < 0 or not factory.value:
        return None
    vtable = ctypes.cast(
        ctypes.cast(factory, ctypes.POINTER(ctypes.c_void_p))[0],
        ctypes.POINTER(ctypes.c_void_p),
    )
    get_image = _GetImageProto(vtable[3])
    release = _ReleaseProto(vtable[2])
    hbmp = _wt.HBITMAP()
    try:
        hr = get_image(factory, _SIZE(size, size), _SIIGBF_ICONONLY, ctypes.byref(hbmp))
        if hr < 0 or not hbmp.value:
            hr = get_image(factory, _SIZE(size, size), _SIIGBF_RESIZETOFIT, ctypes.byref(hbmp))
        if hr < 0 or not hbmp.value:
            return None
    finally:
        release(factory)
    try:
        bitmap = _BITMAP()
        if not _gdi32.GetObjectW(hbmp, ctypes.sizeof(bitmap), ctypes.byref(bitmap)):
            return None
        width, height = int(bitmap.bmWidth), abs(int(bitmap.bmHeight))
        if not (1 <= width <= MAX_BITMAP_SIDE and 1 <= height <= MAX_BITMAP_SIDE):
            return None
        header = _BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(header)
        header.biWidth = width
        header.biHeight = -height  # top-down DIB
        header.biPlanes = 1
        header.biBitCount = 32
        buffer = (ctypes.c_ubyte * (width * height * 4))()
        hdc = _user32.GetDC(None)
        if not hdc:
            return None
        try:
            rows = _gdi32.GetDIBits(hdc, hbmp, 0, height, buffer, ctypes.byref(header), 0)
        finally:
            _user32.ReleaseDC(None, hdc)
        if not rows:
            return None
        return _bgra_to_png_data_url(width, height, bytes(buffer))
    finally:
        _gdi32.DeleteObject(hbmp)


class IconSession:
    """Thread-local COM STA scope for extracting a small batch of shell icons."""

    def __init__(self) -> None:
        self._uninitialize = False

    def __enter__(self) -> IconSession:
        if os.name == "nt":
            hr = _ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
            # S_OK (0) and S_FALSE (1) require a matching CoUninitialize call;
            # RPC_E_CHANGED_MODE means this thread already has COM initialized.
            self._uninitialize = hr in (0, 1)
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        if self._uninitialize:
            _ole32.CoUninitialize()
            self._uninitialize = False

    def extract(self, candidates: list[tuple[str, str]], size: int = ICON_SIZE) -> str | None:
        for _kind, parsing_name in candidates:
            try:
                data_url = _extract_shell_icon(parsing_name, size=size)
            except OSError:
                data_url = None
            if data_url:
                return data_url
        return None

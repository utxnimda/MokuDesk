"""Validate a local cover and stage it with the album in the shared file transaction."""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import struct
import warnings

from catalog_library import assets
from work_catalog_yaml.persistence import FileWrite

from .model import COVER_PREFIX


_MAX_BYTES = 1024**2
_PREFIXES = {"data:image/jpeg;base64": "image/jpeg", "data:image/png;base64": "image/png"}


def _decode(value):
    if not isinstance(value, str):
        raise ValueError("图集封面必须是本地 JPEG 或 PNG 图片")
    prefix, _, payload = value.partition(",")
    if prefix not in _PREFIXES or not payload:
        raise ValueError("图集封面只接受本地 JPEG 或 PNG 图片数据")
    if len(payload) > 4 * ((_MAX_BYTES + 2) // 3):
        raise ValueError("图集封面需在 1 MiB 以内")
    try:
        data = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise ValueError("图集封面编码无效") from exc
    if not 0 < len(data) <= _MAX_BYTES:
        raise ValueError("图集封面需在 1 MiB 以内")
    return data, _PREFIXES[prefix]


def _inspect(data, mime):
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError("图集封面校验需要 Pillow，请安装工程声明的依赖") from exc

    # Enforce the smaller album limits before the shared full image decode.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=["JPEG", "PNG"]) as picture:
                if max(picture.size) > 1600 or picture.width * picture.height > 2_000_000:
                    raise ValueError("图集封面长边不能超过 1600 像素，总像素不能超过 200 万")
                if getattr(picture, "n_frames", 1) != 1:
                    raise ValueError("图集封面只支持静态图片")
    except (OSError, SyntaxError, EOFError, IndexError, struct.error, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValueError("图集封面无效、损坏或尺寸过大") from exc
    return assets.inspect_image(data, mime, label="图集封面")


def prepare(value):
    if value == "":
        # A content-addressed file can also be referenced by other works.
        return "", None
    data, mime = _decode(value)
    info = _inspect(data, mime)
    filename = hashlib.sha256(data).hexdigest() + "." + info["extension"]
    path = assets.asset_root(label="图集封面") / filename
    if path.exists() or path.is_symlink():
        assets.read_asset(filename, label="图集封面")
        return COVER_PREFIX + filename, None
    return COVER_PREFIX + filename, FileWrite(path, data, None)

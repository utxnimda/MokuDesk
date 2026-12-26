"""Pick a local page deterministically, then reuse the manual cover transaction."""
from __future__ import annotations

import base64
from io import BytesIO
from pathlib import Path
import re

from PIL import Image

from . import reader, service


_FRONT = re.compile(r"(?<![a-z])(?:front(?:[ _-]?cover)?|cover|folder|hyoushi)(?![a-z])|封面|表紙", re.I)
_BACK = re.compile(r"(?<![a-z])(?:back(?:[ _-]?cover)?|credits?|blank|colophon|sample|thumb)(?![a-z])|封底|裏表紙|奥付|缩略图", re.I)


def _priority(path: Path, index: int):
    name = path.stem
    if _BACK.search(name):
        return -80
    if _FRONT.search(name):
        return 100
    return max(0, 22 - index * 3)


def _rank(paths):
    # Keep headers and decodes bounded even for a very large unsorted folder.
    priority = sorted(enumerate(paths), key=lambda pair: -_priority(pair[1], pair[0]))
    for start in range(0, min(len(priority), 64), 16):
        ranked = []
        for index, path in priority[start:start + 16]:
            try:
                w, h = reader.dimensions(path)
            except (ValueError, OSError):
                continue
            score = _priority(path, index)
            # Prefer a portrait page over a double spread, icon, or thin strip.
            score += max(-24, 24 - abs(w / h - .72) * 54)
            if min(w, h) < 240:
                score -= 25
            ranked.append((score, index, path))
        yield from sorted(ranked, key=lambda row: (-row[0], row[1]))


def _informative(thumb):
    with Image.open(BytesIO(thumb), formats=["JPEG"]) as preview:
        # Discard blank inserts and tiny copyright marks on otherwise empty pages.
        gray = preview.convert("L")
        return gray.entropy() > 1.4 and max(gray.histogram()) < .94 * gray.width * gray.height


def select_page(record):
    """Try the primary version first. A readable flat page is still a last resort."""
    fallback = None
    last_error = None
    for version, variant in enumerate(record["variants"]):
        try:
            paths = reader.list_files(variant)
        except (ValueError, OSError) as exc:
            last_error = exc
            continue
        for _, index, path in _rank(paths):
            try:
                thumb = reader.thumbnail(path)
                if _informative(thumb):
                    return reader.render_cover(path), version, index
                if fallback is None:
                    fallback = (path, version, index)
            except (ValueError, OSError) as exc:
                last_error = exc
    if fallback:
        path, version, index = fallback
        return reader.render_cover(path), version, index
    raise ValueError("没有可用的封面页，请检查本地版本或在阅读器中指定一页") from last_error


def apply_cover(body):
    expected = {"albumId", "revision"}
    if (not isinstance(body, dict) or type(body.get("replace", False)) is not bool
            or set(body) - {"replace"} not in (expected, expected | {"pageKey", "variantIndex"})
            or not isinstance(body["revision"], str) or not isinstance(body["albumId"], str)):
        raise ValueError("请指定图集和当前列表修订号，指定页时须同时选择版本")
    current = service.list_albums({})
    if current["revision"] != body["revision"]:
        raise ValueError("图集列表已变更，请刷新后再试")
    index = next((i for i, row in enumerate(current["albums"]) if row["id"] == body["albumId"]), None)
    if index is None:
        raise ValueError("未找到图集，请刷新后再试")
    row = current["albums"][index]
    previous = row["coverUrl"]
    if previous and not body.get("replace"):
        return dict(albumId=row["id"], revision=current["revision"], coverUrl=previous, changed=False)
    if "pageKey" in body:
        version = body["variantIndex"]
        path = reader.page_path(body["pageKey"], row["id"], version, current["revision"])
        image, page = reader.render_cover(path), None
    else:
        image, version, page = select_page(row)
    saved = service.save({
        "album": row, "revision": current["revision"],
        "coverDataUrl": "data:image/jpeg;base64," + base64.b64encode(image).decode("ascii"),
    })
    url = saved["albums"][index]["coverUrl"]
    return dict(albumId=row["id"], revision=saved["revision"], coverUrl=url, changed=url != previous,
                variantIndex=version, pageIndex=page)

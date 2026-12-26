"""Image album records. Parsing and saving metadata never opens media paths or links."""
from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath
import re
from urllib.parse import urlsplit


COVER_PREFIX = "/api/catalog-library/assets/"
_FIELDS = {
    "id": "记录 ID", "title": "图集名", "originalTitle": "原名", "code": "图集番号",
    "artist": "作者", "publisher": "发行方", "releaseDate": "发行日期", "coverUrl": "图集封面",
}
_VARIANT = {"label": "版本名", "format": "格式", "resolution": "分辨率"}
_YANDE = {"yande.re", "www.yande.re"}
_YANDE_PATH = re.compile(r"/(pool|post)/show/([0-9]+)(?:/.*)?")


def _text(value, label, limit=512, *, multiline=False):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError(f"{label}须为不超过 {limit} 字的文本")
    if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]", value) or (
        not multiline and re.search(r"[\r\n\t]", value)
    ):
        raise ValueError(f"{label}含有无效字符")
    return value.strip()


def _fields(row, names, label, *, stored):
    if not isinstance(row, dict) or row.keys() - names or (stored and row.keys() != names):
        raise ValueError(f"{label}字段不正确")


def _rows(value, label):
    if not isinstance(value, list) or len(value) > 256:
        raise ValueError(f"{label}须为最多 256 项的列表")
    return value


def _url(value):
    url = _text(value, "链接", 4096)
    if not url:
        return ""
    try:
        parts = urlsplit(url)
        if (parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None
                or parts.port == 0 or re.search(r"[\s\\]", url)):
            raise ValueError()
    except ValueError as exc:
        raise ValueError("请填写有效的 HTTP 或 HTTPS 链接，不能包含账号和密码") from exc
    return url


def _yande_id(value):
    if not re.fullmatch(r"[0-9]+", value) or not value.strip("0"):
        raise ValueError("yande.re 编号须为正整数")
    return value.lstrip("0")


def _source(row, *, stored):
    _fields(row, {"platform", "kind", "externalId", "url"}, "来源", stored=stored)
    url = _url(row.get("url", ""))
    parts = urlsplit(url)
    platform = _text(row.get("platform", ""), "来源平台") or _text(parts.hostname or "", "来源平台")
    kind = _text(row.get("kind", ""), "来源类型").lower() or "other"
    identity = _text(row.get("externalId", ""), "来源编号")
    if platform.casefold() in _YANDE or parts.hostname in _YANDE:
        platform = "yande.re"
        if url:
            match = _YANDE_PATH.fullmatch(parts.path) if parts.hostname in _YANDE else None
            if not match:
                raise ValueError("请填写 yande.re 的 /pool/show/编号 或 /post/show/编号 链接")
            if kind not in {"other", match[1]} or (identity and _yande_id(identity) != _yande_id(match[2])):
                raise ValueError("yande.re 链接与来源类型或编号不一致")
            kind, identity = match[1], _text(match[2], "来源编号")
        if kind not in {"pool", "post"}:
            raise ValueError("请指定 yande.re 来源类型为 pool 或 post")
        identity = _yande_id(identity)
        url = f"https://yande.re/{kind}/show/{identity}"
    elif not platform or not (url or identity):
        raise ValueError("来源须填写链接，或同时填写平台和来源编号")
    elif kind != "other":
        raise ValueError("通用来源类型须为 other")
    return {"platform": platform, "kind": kind, "externalId": identity, "url": url}


def _path_key(value):
    # Pure paths avoid stat/resolve, including for offline drives and UNC shares.
    if value.startswith("/") and not value.startswith("//"):
        path = PurePosixPath(value)
        if ".." not in path.parts:
            return path
    else:
        path = PureWindowsPath(value)
        if (path.is_absolute() and not path.drive.startswith(("\\\\?\\", "\\\\.\\"))
                and all(not re.search(r'[<>:"|?*]|[. ]$', part) for part in path.parts[1:])):
            return path
    raise ValueError("请填写图集版本的绝对文件或目录路径，不含上级目录或设备路径")


def _variant(row, *, stored):
    if isinstance(row, dict):
        row = {"yandePostIds": [], **row}
    _fields(row, set(_VARIANT) | {"path", "imageCount", "sizeBytes", "sourceUrl", "notes", "yandePostIds"},
            "版本", stored=stored)
    item = {key: _text(row.get(key, ""), label) for key, label in _VARIANT.items()}
    item["path"] = _text(row.get("path", ""), "版本路径", 4096)
    item["sourceUrl"] = _url(row.get("sourceUrl", ""))
    item["notes"] = _text(row.get("notes", ""), "版本备注", 16384, multiline=True)
    if not isinstance(row["yandePostIds"], list):
        raise ValueError("版本的 yande.re 单图编号须为列表")
    item["yandePostIds"] = list(dict.fromkeys(
        _yande_id(_text(value, "单图编号")) for value in row["yandePostIds"]
    ))
    for key, label in (("imageCount", "图片数"), ("sizeBytes", "文件大小")):
        number = row.get(key)
        if number is not None and (type(number) is not int or not 0 <= number < 2**53):
            raise ValueError(f"{label}须为非负安全整数或留空")
        item[key] = number
    return item


def album(row, *, stored=False):
    # A version 1 album written before local covers has no reference.
    if isinstance(row, dict):
        row = {"coverUrl": "", **row}
    _fields(row, set(_FIELDS) | {"tags", "notes", "sources", "variants"}, "图集", stored=stored)
    record = {key: _text(row.get(key, ""), label) for key, label in _FIELDS.items()}
    if not record["title"]:
        raise ValueError("请填写图集名")
    if (stored or record["id"]) and not re.fullmatch(r"[0-9a-f]{32}", record["id"]):
        raise ValueError("图集记录 ID 无效")
    if record["coverUrl"] and not re.fullmatch(re.escape(COVER_PREFIX) + r"[0-9a-f]{64}\.(?:jpg|png)", record["coverUrl"]):
        raise ValueError("图集封面只允许本地作品库的受控资源")
    record["notes"] = _text(row.get("notes", ""), "备注", 16384, multiline=True)
    tags = (_text(tag, "标签") for tag in _rows(row.get("tags", []), "标签"))
    record["tags"] = list(dict.fromkeys(tag for tag in tags if tag))
    record["sources"] = [_source(source, stored=stored) for source in _rows(row.get("sources", []), "来源")]
    record["variants"] = [_variant(item, stored=stored) for item in _rows(row.get("variants", []), "版本")]
    return record


def validate_unique(albums):
    seen = {}

    def check(key, label):
        if key in seen:
            raise ValueError(f"{label}已登记在图集《{seen[key]}》中，请检查是否重复")
        seen[key] = record["title"]

    for record in albums:
        check(("id", record["id"]), "记录 ID")
        for source in record["sources"]:
            if source["externalId"]:
                check(("source", source["platform"].casefold(), source["kind"], source["externalId"]), "来源编号")
            if source["url"]:
                check(("url", source["url"]), "来源链接")
        for variant in record["variants"]:
            check(_path_key(variant["path"]), "版本路径")

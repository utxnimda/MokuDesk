"""Image album records. Parsing and saving metadata never opens media paths or links."""
from __future__ import annotations

from pathlib import PurePosixPath, PureWindowsPath
import re
from urllib.parse import urlsplit
from uuid import uuid4


COVER_PREFIX = "/api/catalog-library/assets/"
_FIELDS = {
    "id": "记录 ID", "title": "图集名", "originalTitle": "原名", "code": "图集番号",
    "artist": "作者", "publisher": "发行方", "releaseDate": "发行日期", "coverUrl": "图集封面",
}
_VARIANT = {"label": "版本名", "format": "格式", "resolution": "分辨率"}
_PUBLICATION = {
    "circle": "社团", "event": "展会", "series": "系列", "issue": "期号", "isbn": "ISBN",
    "jan": "JAN", "credit": "署名", "legacyCode": "历史编号", "archiveState": "整理状态",
}
_STATES = {"", "Archived", "Loose", "Unidentified", "Incomplete", "Conflict", "External"}
_EXTRA = set(_PUBLICATION) | {"directory", "yearLink", "openQuestion", "evidence"}
_COLLECTION = {"variantId", "sources", "contentId", "fileCount", "replicas", "fileNames"}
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


def _rows(value, label, limit=256):
    if not isinstance(value, list) or len(value) > limit:
        raise ValueError(f"{label}须为最多 {limit} 项的列表")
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
    elif kind not in {"other", "album", "gallery", "book", "post", "pool"}:
        raise ValueError("不支持的图集来源类型")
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


def _replica(row):
    _fields(row, {"label", "path", "notes"}, "副本", stored=False)
    return {"path": _text(row.get("path", ""), "副本路径", 4096),
            "label": _text(row.get("label", ""), "副本名称"),
            "notes": _text(row.get("notes", ""), "副本备注", 16384, multiline=True)}


def shared_file_names(values):
    """Only plain local image names may identify members of a shared folder."""
    from .scan import _IMAGE_TYPES

    names = _rows(values, "散图文件清单", 10_000)
    if not names:
        raise ValueError("散图文件清单不能为空")
    seen = set()
    for name in names:
        if (_text(name, "散图文件名", 255) != name or not name
                or re.search(r'[<>:"/\\|?*]|[. ]$', name)
                or re.match(r"^(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[0-9¹²³]|LPT[0-9¹²³]) *(?:\.|$)", name, re.I)
                or PureWindowsPath(name).suffix[1:].lower() not in _IMAGE_TYPES
                or len(name.encode("utf-16-le")) > 510):
            raise ValueError("散图文件名必须是有效的单层图片文件名")
        if name.casefold() in seen:
            raise ValueError("散图文件清单不能重复登记同名图片")
        seen.add(name.casefold())
    return names.copy()


def _variant(row, *, stored):
    if isinstance(row, dict):
        row = {"yandePostIds": [], **row}
    _fields(row, set(_VARIANT) | {"path", "imageCount", "sizeBytes", "sourceUrl", "notes", "yandePostIds"}
            | (_COLLECTION.intersection(row) if isinstance(row, dict) else set()),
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
    if "fileNames" in row:
        item["fileNames"] = shared_file_names(row["fileNames"])
        if item["imageCount"] != len(item["fileNames"]):
            raise ValueError("散图文件清单与图片数不一致")
    if "sources" in row:
        item["sources"] = [_source(s, stored=stored) for s in _rows(row["sources"], "版本来源", 2048)]
    if "replicas" in row:
        item["replicas"] = [_replica(r) for r in _rows(row["replicas"], "本地副本")]
    for key, length in (("variantId", 32), ("contentId", 64)):
        value = _text(row.get(key, ""), "版本标识", length)
        if value:
            if not re.fullmatch("[0-9a-f]{%d}" % length, value):
                raise ValueError("图集版本标识无效")
            item[key] = value
    count = row.get("fileCount")
    if "contentId" in item:
        if type(count) is not int or not 1 <= count <= 10_000:
            raise ValueError("指纹清单图片数无效")
        if count == item["imageCount"]:
            item["fileCount"] = count
        else:
            item.pop("contentId")
    elif count is not None:
        raise ValueError("指纹清单缺少内容标识")
    return item


def album(row, *, stored=False):
    # A version 1 album written before local covers has no reference.
    if isinstance(row, dict):
        row = {"coverUrl": "", **row}
    _fields(row, set(_FIELDS) | {"tags", "notes", "sources", "variants"}
            | (_EXTRA.intersection(row) if isinstance(row, dict) else set()), "图集", stored=stored)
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
    record["sources"] = [_source(source, stored=stored) for source in _rows(row.get("sources", []), "来源", 2048)]
    record["variants"] = [_variant(item, stored=stored) for item in _rows(row.get("variants", []), "版本")]
    for key, label in _PUBLICATION.items():
        if key in row:
            record[key] = _text(row[key], label)
    if record.get("archiveState", "") not in _STATES:
        raise ValueError("未知的图集整理状态")
    for key in ("directory", "yearLink"):
        if key in row:
            record[key] = _text(row[key], "归档目录或年份索引", 4096)
            if record[key]:
                _path_key(record[key])
    if record.get("yearLink") and not record["yearLink"].lower().endswith(".lnk"):
        raise ValueError("年份索引应为 .lnk 快捷方式")
    if any("fileNames" in v for v in record["variants"]):
        if (record.get("archiveState") != "Loose" or len(record["variants"]) != 1
                or not record.get("directory")
                or _path_key(record["directory"]) != _path_key(record["variants"][0]["path"])):
            raise ValueError("仅限单版本散图按文件清单共享目录，图集目录须与版本路径一致")
    if "openQuestion" in row:
        record["openQuestion"] = _text(row["openQuestion"], "待核实事项", 16384, multiline=True)
    if "evidence" in row:
        record["evidence"] = list(dict.fromkeys(_url(url) for url in _rows(row["evidence"], "书目依据")))
    # Every version may point to any subset of this album's sources. Maintain
    # the union for older catalog and site readers, with no cross-album aliases.
    known = {tuple(s.items()) for s in record["sources"]}
    for version in record["variants"]:
        for source in version.get("sources", []):
            if tuple(source.items()) not in known:
                known.add(tuple(source.items()))
                record["sources"].append(source.copy())
    _rows(record["sources"], "图集和版本来源合计", 2048)
    return record


def ensure_ids(record):
    """Assign durable identities only at the YAML write boundary."""
    for version in record["variants"]:
        version.setdefault("variantId", uuid4().hex)
        version.setdefault("sources", [])
        if version["sourceUrl"] and any(s["url"] == version["sourceUrl"] for s in version["sources"]):
            version["sourceUrl"] = ""


def reconcile_versions(existing, record, *, collecting=False):
    """A metadata edit cannot assert a new verified disk fingerprint."""
    prior = {v.get("variantId"): v for v in (existing or {}).get("variants", []) if v.get("variantId")}
    for before in prior.values():
        if "fileNames" not in before:
            continue
        if (len(record["variants"]) != 1 or record.get("archiveState") != "Loose"
                or record.get("directory") != existing.get("directory")):
            raise ValueError("不能通过资料编辑更改共享散图的目录或版本")
        version = record["variants"][0]
        if version.get("variantId") != before["variantId"] or version["path"] != before["path"]:
            raise ValueError("共享散图版本已变更，请刷新后重试")
        # Metadata-only clients that omit membership must not turn a shard
        # into a whole-directory reader. Only a collection can append files.
        names = version.setdefault("fileNames", before["fileNames"].copy())
        if (len(names) != version["imageCount"]
                or names != before["fileNames"] and (not collecting or not set(before["fileNames"]) <= set(names))):
            raise ValueError("请通过收集流程增补共享散图文件清单")
    for version in record["variants"]:
        before = prior.get(version.get("variantId"), {})
        if version.get("contentId") and version["contentId"] != before.get("contentId"):
            raise ValueError("请通过本地文件核验生成版本指纹")
        if any(before.get(key) != version.get(key) for key in ("path", "imageCount", "sizeBytes", "fileNames")):
            version.pop("contentId", None)
            version.pop("fileCount", None)
        elif before.get("contentId"):
            version.update(contentId=before["contentId"], fileCount=before["fileCount"])


def validate_unique(albums):
    seen = {}
    shared = set()
    exclusive = set()

    def check(key, label):
        if key in seen:
            raise ValueError(f"{label}已登记在图集《{seen[key]}》中，请检查是否重复")
        seen[key] = record["title"]

    for record in albums:
        check(("id", record["id"]), "记录 ID")
        members = record["variants"][0].get("fileNames") if record["variants"] else None
        if record.get("directory"):
            home = _path_key(record["directory"])
            if members:
                shared.add(home)
                for name in members:
                    check(("member", home, name.casefold()), "散图文件")
            else:
                exclusive.add(home)
                check(("directory", home), "图集根目录")
        if record.get("yearLink"):
            check(("yearLink", _path_key(record["yearLink"])), "年份入口")
        for source in record["sources"]:
            if source["externalId"]:
                check(("source", source["platform"].casefold(), source["kind"], source["externalId"]), "来源编号")
            if source["url"]:
                check(("url", source["url"]), "来源链接")
        for variant in record["variants"]:
            if not members:
                path = _path_key(variant["path"])
                exclusive.add(path)
                check(path, "版本路径")
            if variant.get("variantId"):
                check(("version", variant["variantId"]), "收集版本 ID")
            sources = variant.get("sources", [])
            if len({tuple(s.items()) for s in sources}) != len(sources):
                raise ValueError("同一收集版本重复登记了相同来源")
            for replica in variant.get("replicas", []):
                path = _path_key(replica["path"])
                exclusive.add(path)
                check(path, "副本路径")
    if shared and any(p in shared or p.parent in shared for p in exclusive):
        raise ValueError("散图共享目录及其图片不能再登记为其他图集、版本或副本")

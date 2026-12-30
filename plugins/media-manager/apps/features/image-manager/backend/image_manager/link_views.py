"""Project saved metadata onto named views. Never infer credits from directory names."""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re

from . import fingerprints, reader, scan, service, year_index


DEFAULT_KINDS = ("Date", "Artist", "Gallery", "Event", "Magazine", "Shop", "Category", "Site", "Custom")
_TAGS = {"作者": "Artist", "画师": "Artist", "社团": "Gallery", "系列": "Gallery",
         "展会": "Event", "刊物": "Magazine", "商店": "Shop", "分类": "Category", "自定义": "Custom"}
_TYPES = {"图集", "画集", "同人画集", "同人志", "壁纸", "杂志", "期刊", "设定集", "插画集", "散图", "原画集", "海报"}


def _labels(album):
    labels = defaultdict(list)
    # A historical tag can be a translation or an earlier transcription of
    # the same credit. Use it only when there is no dedicated field.
    credits = {"作者": "artist", "画师": "artist", "社团": "circle", "展会": "event", "系列": "series"}
    for tag in album["tags"]:
        if tag in _TYPES:
            labels["Category"].append(tag)
        elif (match := re.fullmatch(r"([^:：·]+?)\s*[:：·]\s*(.+)", tag)) and match[1] in _TAGS:
            if not album.get(credits.get(match[1], "")):
                labels[_TAGS[match[1]]].append(match[2])
    if album.get("archiveState") == "Loose":
        labels["Category"].append("散图")
    for kind, value in (("Artist", album.get("artist") or album.get("credit")),
                        ("Gallery", album.get("circle")), ("Event", album.get("event"))):
        if value:
            labels[kind].extend(re.split(r"\s*[、;；]\s*|\s+×\s+", value))
    series = album.get("series")
    if set(labels["Category"]) & {"杂志", "期刊"} or labels.get("Magazine"):
        if not labels.get("Magazine"):
            labels["Magazine"].append(series or album["title"])
    elif series:
        labels["Gallery"].append(series)
    return labels


def _event(name):
    if match := re.fullmatch(r"(?:C|Comic Market|Comiket|コミックマーケット)\s*0*([1-9]\d{0,3})", name, re.I):
        return "Comic Market", "C" + match[1]
    if match := re.fullmatch(r"(COMITIA|COMIC1)[\s☆★-]*(\d+)", name, re.I):
        return match[1].upper(), match[1].upper() + " " + match[2]
    return (name,)


def _id_parts(identity):
    if re.fullmatch(r"[0-9]{1,10}", identity):
        start = int(identity) // 1000 * 1000
        return (f"[{start:06d}-{start + 999:06d}]",), f"[{int(identity):06d}] "
    return (), (f"[{identity}] " if identity else "")


def _sites(album):
    for source in album["sources"]:
        if source["platform"] == "yande.re" and source["kind"] == "post":
            continue  # A yande.re Post indexes a single registered file, never an album.
        group, prefix = _id_parts(source["externalId"])
        yield (source["platform"], source["kind"].title(), *group), prefix


def album_views(album, kinds):
    stamp = year_index._stamp(album["releaseDate"])
    title = album["title"]
    issue = album.get("issue", "")
    if issue and not title.endswith(issue):
        title += " " + ("#" if issue.isdecimal() else "") + issue
    dated = (f"[{stamp}] " if stamp else "") + title
    labels = _labels(album)
    for kind in kinds:
        if kind == "Date":
            yield kind, (kind, stamp[:4] or "年份未知"), dated
        elif kind == "Site":
            for group, prefix in _sites(album):
                yield kind, (kind, *group), prefix + title
        else:
            for name in labels.get(kind, []):
                if name.strip():
                    group = _event(name) if kind == "Event" else (name,)
                    yield kind, (kind, *group), dated


def _registered_files(album, version, ids):
    pages = fingerprints.read(service._path(), album["id"], version)
    matches = defaultdict(list)
    for path in reader.list_files(version):
        entry = pages.get(path.name, {})
        named = scan._POST.search(path.name)
        identity = str(entry.get("yandePostId") or (named[1] if named else ""))
        if identity not in ids or (named and named[1] != identity):
            continue
        if entry and reader._signature(path)[2:4] != (entry["bytes"], entry["mtimeNs"]):
            continue
        matches[identity].append(path)
    return matches


def post_views(album, post_range):
    """Only enumerate versions intersecting the requested range. A YAML name
    can identify a page, but paths always come from the reader's live listing.
    """
    for version in album["variants"]:
        ids = {key for key in version["yandePostIds"] if int(key) in post_range}
        if not ids:
            continue
        error = "没有找到编号对应的受支持图片，请检查版本文件和指纹清单"
        try:
            matches = _registered_files(album, version, ids)
        except (ValueError, OSError) as exc:
            matches, error = {}, str(exc)
        for key in sorted(ids, key=int):
            group, prefix = _id_parts(key)
            folders = ("Site", "yande.re", "Post", *group)
            title = prefix + album["title"]
            if not matches.get(key):
                yield folders, title, "", int(key), error
            for path in matches.get(key, []):
                yield folders, title, str(path), int(key), ""


def component(text, units=52):
    """One safe Windows path component, measured in UTF-16 code units."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", text).strip(" .")
    text = text.encode("utf-16-le")[:2 * units].decode("utf-16-le", "ignore").rstrip(" .")
    if not text or re.match(r"^(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]) *(?:\.|$)", text, re.I):
        text = "_" + text
    return text


def destination(root: Path, folders, title, taken):
    parent = root.joinpath(*(component(name) for name in folders))
    room = min(155, 235 - len(str(parent).encode("utf-16-le")) // 2)
    if room < 8:
        raise ValueError("图集索引目录路径过长，请缩短站点或分类名")
    name = component(title, room)
    result = parent / (name + ".lnk")
    n = 1
    while result in taken:
        n += 1
        result = parent / f"{name} ({n}).lnk"
    taken.add(result)
    return result

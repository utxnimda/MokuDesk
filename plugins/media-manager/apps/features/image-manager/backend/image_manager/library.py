"""Read-only album projections for the work library and collection sheet."""
from __future__ import annotations

import re
from pathlib import PureWindowsPath

from . import service


def display_name(row):
    """Use the registered leaf for generated loose titles, never alter the sync identity."""
    title = row["title"]
    if row.get("archiveState") == "Loose" and re.fullmatch(
            r"散图\s*(?:[0-9]{7,10}[-–][0-9]{7,10}|·\s*(?:小图|常规尺寸|大图|GIF 动图))", title):
        home = row.get("directory") or next((v["path"] for v in row["variants"]), "")
        leaf = PureWindowsPath(home).name
        if leaf and leaf != "..":
            return leaf
    return title


def _post_range(row):
    if row.get("archiveState") != "Loose":
        return ""
    groups = {int(n) // 1000 for v in row["variants"] for n in v["yandePostIds"]}
    if len(groups) != 1:
        return ""
    start = groups.pop() * 1000
    return f"{start:07}-{start+999:07}"


def _collection_summary(variants):
    """Counts refer to images in each edition. Copies and source links are not extra pages."""
    if not variants:
        return "Missing", "待收集"
    formats = dict.fromkeys(fmt.strip() for v in variants for fmt in v["format"].split("+") if fmt.strip())
    en, zh = [], []
    if len(variants) > 1:
        en.append(f"{len(variants)} versions")
        zh.append(f"{len(variants)} 版")
    counts = [v.get("imageCount") for v in variants]
    if None not in counts:
        low, high = min(counts), max(counts)
        number = str(low) if low == high else f"{low}–{high}"
        en.append(number + (" image" if number == "1" else " images") + (" each" if len(variants) > 1 else ""))
        zh.append(("每版 " if len(variants) > 1 else "") + number + " 张")
    if formats:
        en.append(" + ".join(formats))
        zh.append(en[-1])
    return " · ".join(en) or "Collected", " · ".join(zh) or "已收集"


def _card_version(variants):
    """Prefer a complete edition, never mix one edition's size with another's format."""
    version = next((v for v in variants if v["resolution"] and v["format"]), None)
    if not version:
        version = next((v for v in variants if v["resolution"] or v["format"]), {})
    size = re.sub(r"^(?:最大\s*)?([0-9]+)\s*[xX×]\s*([0-9]+)$", r"\1×\2", version.get("resolution", ""))
    return size, version.get("format", "")


def _summary(row):
    variants = row["variants"]
    resolution, image_format = _card_version(variants)
    summary, summary_zh = _collection_summary(variants)
    platforms = dict.fromkeys(s["platform"] for s in row["sources"] if s["platform"])
    if not platforms and any(v["yandePostIds"] for v in variants):
        platforms["yande.re"] = None
    return {
        "album_id": row["id"], "name": display_name(row), "album_code": row["code"],
        "album_source_label": " / ".join(platforms), "album_post_range": _post_range(row),
        "album_collection_summary": summary, "album_collection_summary_zh": summary_zh,
        "artist": row["artist"], "publisher": row["publisher"], "issue": row.get("issue", ""),
        "circle": row.get("circle", ""), "credit": row.get("credit", ""),
        "archive_state": row.get("archiveState", ""), "source_count": len(row["sources"]),
        "variant_count": len(variants), "album_resolution": resolution, "album_format": image_format,
        "album_formats": list(dict.fromkeys(v["format"] for v in variants if v["format"])),
    }


def collection_rows(albums=None):
    """One row per album. Keep sheet edits and paths confined to their respective stores."""
    if albums is None:
        albums = service.list_albums({})["albums"]
    return [
        {**_summary(row), "domain": "image", "date": {"start": row["releaseDate"]},
         "original_title": row["originalTitle"],
         **({"catalog_title": row["title"]} if display_name(row) != row["title"] else {})}
        for row in albums
    ]


def cards():
    result = []
    for row in service.list_albums({})["albums"]:
        variants = row["variants"]
        date = re.fullmatch(r"([0-9]{4})(?:[-./]?([0-9]{2})(?:[-./]?([0-9]{2}))?)?", row["releaseDate"])
        search = [row["code"], row["originalTitle"], row["artist"], row["publisher"], row["releaseDate"], *row["tags"]]
        search.extend(row.get(key, "") for key in (
            "circle", "credit", "event", "series", "issue", "isbn", "jan", "legacyCode",
        ))
        if row.get("issue", "").isdecimal():
            search.append("#" + row["issue"])
        search.append(" ".join(filter(None, [row["title"], row["releaseDate"]])))
        for source in row["sources"]:
            search.extend([source["platform"], source["externalId"]])
        for version in variants:
            search.extend([version["label"], version["format"], version["resolution"], *version["yandePostIds"]])
        summary = _summary(row)
        search.extend([summary["album_post_range"], summary["album_source_label"],
                       "Singles 散图" if row.get("archiveState") == "Loose" else "Album 图集"])
        result.append({
            **summary, "id": "album:" + row["id"], "stable_id": True,
            "domain": "image-album", "domain_label": "Albums", "event": row.get("event", ""),
            "year": date[1] if date else "", "begin_date": "".join(date.groups("00")) if date else "",
            "cover_url": row["coverUrl"], "summary": row["notes"][:600],
            "tags": row["tags"], "classifications": [], "_search": " ".join(search),
        })
    return result

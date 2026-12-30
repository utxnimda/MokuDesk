"""Build image collection drafts from folders, indexes and an optional yande.re ledger."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
import re
import unicodedata

from . import album_layout
from .legacy import read_ledger
from .scan import Folder, scan


def _key(title):
    plain = re.sub(r"^(?:\s*\[[^\]]+\])+\s*\|?\s*", "", title)
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", plain).casefold())


def _number(value):
    return value.lstrip("0") or "0"


def _date(value):
    try:
        year, month, day = int(value[:4]), int(value[4:6]), int(value[6:])
        if not day:
            return date(year, month or 1, 1).isoformat()[:7 if month else 4]
        return date(year, month, day).isoformat()
    except ValueError:
        return ""


def _folder_info(folder, root):
    parts = folder.path.relative_to(root).parts
    home = album_layout.album_home(folder.path)
    name = (home or folder.path).name
    tags, codes = [], {}
    release = ""
    if parts[:2] == ("Packages", "!") and (m := re.match(r"^\[([0-9]{1,7})\]\s*(.+)$", name)):
        codes[_number(m[1])] = m[1]
        name = m[2]
    if parts[:2] == ("Packages", "Date") and (m := re.match(r"^\[([0-9]{8})\]((?:\[[^\]]+\])*)\s*(.+)$", name)):
        release = _date(m[1])
        if release:
            name = m[3]
            tags.extend(re.findall(r"\[([^\]]+)\]", m[2]))
    for link in sorted(folder.links):
        group = link.relative_to(root).parts
        if group[:2] == ("Packages", "PoolID"):
            if m := re.match(r"^\[([0-9]+)\]", link.stem):
                codes[_number(m[1])] = m[1]
        elif group[:1] == ("Packages",) and len(group) >= 4 and group[1] in {
            "Magazine", "Shop", "Artist", "Gallery", "Other"
        }:
            tags.append(group[2])
    return name.strip(), release, list(dict.fromkeys(tags)), codes, home


def _draft(title, code, *, original="", tags=(), release="", variants=()):
    sources = []
    if code:
        pool = _number(code)
        sources.append({"platform": "yande.re", "kind": "pool", "externalId": pool,
                        "url": f"https://yande.re/pool/show/{pool}"})
    return {"id": "", "title": title, "originalTitle": original if original != title else "",
            "code": code, "artist": "", "publisher": "", "tags": list(tags), "releaseDate": release,
            "notes": "", "sources": sources, "variants": list(variants)}


def _variant(folder: Folder):
    sizes = folder.dimensions
    resolution = ""
    if sizes:
        width, height = max(sizes, key=lambda value: value[0] * value[1])
        resolution = f"{width}×{height}"
        if len(sizes) > 1 or folder.failed:
            resolution = f"最大 {resolution}"
    return {
        "label": "本地文件", "path": str(folder.path), "format": " + ".join(sorted(folder.formats)),
        "resolution": resolution, "sizeBytes": folder.size, "imageCount": sum(folder.formats.values()),
        "sourceUrl": "", "notes": "", "yandePostIds": list(dict.fromkeys(folder.posts)),
    }


def _album_draft(draft, home, directory):
    """Recognize only the disambiguators used in Albums, retaining the source name."""
    if home is None:
        return
    if home != directory:
        draft["variants"][0]["label"] = directory.relative_to(home).as_posix()
    label = home.name
    if home.parent.name == album_layout.INCOMING and re.fullmatch(r"Pool [0-9]{6,}", label):
        draft["title"] = f"待核实 · {label}"
        draft["tags"].append("资料待核实")
        return
    suffix = re.fullmatch(r"(.+) \[(?:(\d{4}-\d{2})|#([A-Za-z]*\d+))\]", label)
    if not suffix:
        return
    if suffix[2]:
        stamp = _date(suffix[2].replace("-", "") + "00")
        if not stamp or stamp != suffix[2]:
            return
        draft["releaseDate"] = stamp
    else:
        draft["issue"] = suffix[3]
    draft["title"] = suffix[1]
    draft["originalTitle"] = draft["originalTitle"] or label


def inventory(root: Path, ledger: Path | None = None, *, dimensions=True):
    rows = read_ledger(ledger) if ledger else []
    records = {_number(r["code"]): r for r in rows}
    titles = defaultdict(list)
    for key, row in records.items():
        if title := _key(row["title"]):
            titles[title].append(key)

    folders, summary, issues = scan(root, dimensions=dimensions)
    positions = defaultdict(set)
    for folder in folders:
        for post in folder.posts:
            positions[post].add(folder.path)
    info = [_folder_info(f, root) for f in folders]
    explicit = Counter(k for _, _, _, codes, _ in info for k in codes)
    by_name = Counter(_key(name) for name, *_ in info)
    claimed, candidates = set(), []
    for folder, (name, release, tags, codes, home) in zip(folders, info):
        warnings = []
        key = ""
        match = "unmatched"
        if len(codes) > 1 or "0" in codes:
            warnings.append("目录与索引的编号冲突或无效，请核对")
        elif codes:
            key = next(iter(codes))
            match = "id"
            if explicit[key] > 1:
                warnings.append("多个目录指向同一 Pool，请核对是否为不同版本")
            if key in records and records[key]["title"] and _key(name) != _key(records[key]["title"]):
                warnings.append("相同编号的台账标题与目录名有差异")
        elif folder.posts and (choices := titles.get(_key(name))):
            if len(choices) == 1 and choices[0] not in explicit:
                key = choices[0]
                match = "title"
                warnings.append("仅按标题推测 Pool，请核实来源编号")
                if by_name[_key(name)] > 1:
                    warnings.append("多个目录同名，请核对是否为同一图集的不同版本")
            else:
                numbers = "、".join(records[k]["code"] for k in choices)
                warnings.append(f"同名台账存在歧义或已有对应目录，请核对 {numbers}")
        if not key:
            warnings.append("未确定图集来源或编号")
        if folder.partial:
            warnings.append("存在下载临时文件，请核实是否收齐")
        if folder.failed:
            warnings.append(f"{folder.failed} 份文件无法读取尺寸")
        if len(folder.posts) != len(set(folder.posts)):
            warnings.append("目录内有重复的 Post 编号")
        shared = sum(len(positions[k]) > 1 for k in set(folder.posts))
        if shared:
            warnings.append(f"与其他目录重合 {shared} 个 Post，请比对版本")
        row = records.get(key, {})
        if row:
            claimed.add(key)
        code = row.get("code") or codes.get(key, "")
        draft = _draft(name, code, original=row.get("title", ""), tags=tags, release=release,
                       variants=[_variant(folder)])
        _album_draft(draft, home, folder.path)
        if home and home.parent.name != album_layout.INCOMING and not draft["title"].startswith("散图 "):
            album_layout.format_record(draft)
        candidates.append({"origin": "folder", "match": match, "warnings": warnings, "album": draft,
                           "ledgerLine": row.get("line"), "formats": dict(folder.formats),
                           "dimensions": {f"{w}×{h}": n for (w, h), n in folder.dimensions.items()},
                           "indexes": [str(p.relative_to(root)) for p in folder.links]})

    for key, row in records.items():
        if key not in claimed and row["title"]:
            candidates.append({"origin": "ledger", "match": "ledger", "ledgerLine": row["line"],
                               "warnings": ["仅有旧台账，未匹配本地目录"],
                               "album": _draft(row["title"], row["code"])})
    matches = Counter(c["match"] for c in candidates)
    summary.update(ledgerRows=len(rows), ledgerMatched=len(claimed),
                   ledgerPlaceholders=sum(not row["title"] for row in rows), matches=dict(matches),
                   postFiles=sum(len(f.posts) for f in folders), postIds=len(positions),
                   sharedPostIds=sum(len(paths) > 1 for paths in positions.values()))
    return {"kind": "image-inventory", "schemaVersion": 1, "root": str(root), "summary": summary,
            "candidates": candidates, "ledger": rows, "issues": issues}

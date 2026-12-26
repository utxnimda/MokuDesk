"""Read-only cards for the common work library. Never create video resource records."""
from __future__ import annotations

import re

from . import service


def cards():
    result = []
    for row in service.list_albums({})["albums"]:
        variants = row["variants"]
        formats = list(dict.fromkeys(v["format"] for v in variants if v["format"]))
        date = re.fullmatch(r"([0-9]{4})(?:[-./]?([0-9]{2})(?:[-./]?([0-9]{2}))?)?", row["releaseDate"])
        search = [row["code"], row["originalTitle"], row["artist"], row["publisher"], *row["tags"]]
        for source in row["sources"]:
            search.extend([source["platform"], source["externalId"]])
        for version in variants:
            search.extend([version["label"], version["format"], version["resolution"], *version["yandePostIds"]])
        result.append({
            "id": "album:" + row["id"], "album_id": row["id"], "stable_id": True,
            "name": row["title"], "domain": "image-album", "domain_label": "图集",
            "year": date[1] if date else "", "begin_date": "".join(date.groups("00")) if date else "",
            "album_code": row["code"], "artist": row["artist"], "publisher": row["publisher"],
            "album_formats": formats, "variant_count": len(variants),
            "cover_url": row["coverUrl"], "summary": row["notes"][:600],
            "tags": row["tags"], "classifications": [], "_search": " ".join(search),
        })
    return result

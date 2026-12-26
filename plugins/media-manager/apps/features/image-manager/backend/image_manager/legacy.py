"""Read the original yande.re ledger without changing its contents."""

from __future__ import annotations

import codecs
import re
from pathlib import Path


_ENTRY = re.compile(
    r"\[(?P<code>[0-9]+)\]\s*"
    r"(?:\[(?P<date>[0-9]{8})\]\s*)?"
    # The old ledger contains both "Mon DD YYYY" and "Mon DD,YYYY".
    r"(?:\[(?P<time>[a-zA-Z]{3}\s+[0-9]{1,2}(?:,\s*|\s+)[0-9]{4},\s*[0-9]{1,2}:[0-9]{2})\]\s*)?"
    r"(?P<title>.*)"
)
_LINK = re.compile(r"\[https?://[^\]]+\]|https?://[^\s\]]+", re.IGNORECASE)
_SEPARATOR = re.compile(r"\[-{3,}\]|-{3,}")


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        if data.startswith(codecs.BOM_UTF8):
            line = data.count(b"\n", 0, exc.start + len(codecs.BOM_UTF8)) + 1
            raise ValueError(f"图集旧台账第 {line} 行不是有效的 UTF-8") from exc
    try:
        return data.decode("gb18030")
    except UnicodeDecodeError as exc:
        line = data.count(b"\n", 0, exc.start) + 1
        raise ValueError(f"图集旧台账第 {line} 行无法按 UTF-8 或 GB18030 解码") from exc


def read_ledger(path: Path) -> list[dict]:
    """Preserve code-only placeholders, original date strings and physical line numbers."""
    rows: list[dict] = []
    seen: dict[str, int] = {}
    for line, raw in enumerate(_decode(path.read_bytes()).splitlines(), start=1):
        text = raw.strip()
        if not text or _SEPARATOR.fullmatch(text):
            continue
        entry = _ENTRY.fullmatch(text)
        if not entry:
            raise ValueError(f"图集旧台账第 {line} 行无法识别，请检查开头的 [编号]")
        row = entry.groupdict(default="")
        # Different zero padding still refers to the same source ID.
        key = row["code"].lstrip("0") or "0"
        if key in seen:
            raise ValueError(f"图集旧台账第 {line} 行编号与第 {seen[key]} 行重复")
        seen[key] = line
        # Preserve stray control bytes in raw, never put them in editable fields.
        title = re.sub(r"[\x00-\x1f\x7f]", " ", _LINK.sub(" ", row["title"]))
        if row["date"]:
            # Some rows separate a column of [tags] from the title with a pipe.
            title = re.sub(r"^((?:\[[^\]]+\]\s*)*)\|", r"\1 ", title)
        rows.append({**row, "title": " ".join(title.split()), "raw": raw, "line": line})
    return rows

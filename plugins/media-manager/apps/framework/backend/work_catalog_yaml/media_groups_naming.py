"""Pure naming rules for release directories, shared by page and agent drafts."""
from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
import re
import unicodedata

from .media_groups import normalize_press_group


WINDOWS_RESERVED = re.compile(r"(?i)^(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:[.]|$)")
_SAFE_NAME_TRANSLATION = str.maketrans({'/': '／', '\\': '＼', ':': '：', '*': '＊', '?': '？', '"': '＂', '<': '＜', '>': '＞', '|': '｜'})


def safe_directory_name(value: str) -> str:
    name = value.translate(_SAFE_NAME_TRANSLATION)
    name = re.sub(r"[\x00-\x1f]", "", name).strip().rstrip(". ")
    return "_" + name if WINDOWS_RESERVED.match(name) else name


def release_format_key(press_format: str) -> str:
    """Compare formats case-insensitively without changing the DB spelling."""
    return unicodedata.normalize("NFKC", press_format or "").strip().casefold()


def is_music_format(value: str) -> bool:
    return release_format_key(value) in {"ost", "soundtrack", "cd", "music", "原声", "原聲", "音乐", "音樂"}


def release_directory_name(title: str, press_format: str, press_group: str = "", *, format_count: int = 1) -> str:
    """Only simultaneous editions of one format need a distinguishing group."""
    group = normalize_press_group(press_group)
    suffix = f"({group})" if format_count > 1 and group and group.casefold() != "jsum" else ""
    return safe_directory_name(title + ("_" + press_format if press_format else "") + suffix)


def is_standard_release_name(name: str, title: str, press_format: str, press_group: str = "") -> bool:
    """Accept the plain and legacy group-suffixed forms, never a custom path."""
    if not title or not press_format or not name:
        return False
    plain = release_directory_name(title, press_format)
    group = normalize_press_group(press_group)
    return name.casefold() in {plain.casefold(), (plain + f"({group})").casefold(),
                               (plain + "(---)").casefold(), (plain + "(----)").casefold()}


class ExistingReleaseNameConflict(ValueError):
    """A standard name already in the library needs a separate rename."""


def release_directory_names(title: str, editions: Sequence[Mapping], *, existing: Sequence[Mapping] = ()) -> list[str]:
    """Suggest names for new editions; never move or rewrite a saved sibling."""
    counts = Counter(release_format_key(row.get("press_format")) for row in editions)
    affected = set(counts)
    counts.update(release_format_key(row.get("press_format")) for row in existing)

    def suggested(row):
        fmt = row.get("press_format") or ""
        return release_directory_name(title, fmt, row.get("press_group"), format_count=counts[release_format_key(fmt)])

    changes = []
    for row in existing:
        fmt = row.get("press_format") or ""
        old = row.get("press_path") or ""
        if release_format_key(fmt) not in affected or not is_standard_release_name(old, title, fmt, row.get("press_group")):
            continue
        expected = suggested(row)
        if old.casefold() != expected.casefold():
            changes.append(f"{old} → {expected}")
    if changes:
        raise ExistingReleaseNameConflict(
            "已有同格式版本需先核对改名：" + "；".join(changes)
            + "。请先同步旧目录和收集路径，再重新预览。不会自动改名或覆盖。")
    return [suggested(row) for row in editions]

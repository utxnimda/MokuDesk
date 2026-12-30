"""Pure path rules shared by the album catalog, inventory and local collection tools."""
from __future__ import annotations

from pathlib import Path, PurePath
import re
import string
import unicodedata


INCOMING = "!"
BUCKETS = frozenset((*string.ascii_uppercase, "0-9", "Han", "Kana", "Other"))
_GROUPS = {s.casefold() for s in (*BUCKETS, "[汉字]", "[假名]", "[其他]", INCOMING)}
_COMPOUNDS = {"opendesc": "OpenDesc", "opendesk": "OpenDesk", "mokudesk": "MokuDesk",
              "lovelive": "LoveLive", "fanbox": "FanBox", "trashbox": "TrashBox",
              "pazudoramix": "PazudoraMix"}


def display_title(title: str) -> str:
    """Capitalize English words while preserving punctuation, existing word breaks and volume numbers."""
    def word(match):
        part = match[0]
        if match.start() and title[match.start()-1].isdigit() and part.lower() in ("st", "nd", "rd", "th"):
            return part
        if (match.start() > 1 and title[match.start()-1] in "'’"
                and title[match.start()-2].isalpha() and part.lower() in ("s", "t", "re", "ve", "ll", "d", "m")):
            return part.lower()
        if re.fullmatch(r"(?:II|III|IV|VI{0,3}|IX|XI{0,3}|XIV|XV)", part):
            return part
        if part.casefold() in _COMPOUNDS:
            return _COMPOUNDS[part.casefold()]
        if part.isupper():
            return part.capitalize()
        return part[0].upper() + part[1:]

    return re.sub(r"[A-Za-z]+", word, title)


def format_record(record: dict) -> None:
    """Keep any publisher or site title and retain the previous spelling for search."""
    previous = record["title"]
    title = display_title(previous)
    if title == previous:
        return
    if not record.get("originalTitle"):
        record["originalTitle"] = previous
    elif record["originalTitle"] != previous:
        tag = "曾用名 · " + previous
        if tag not in record["tags"]:
            record["tags"].append(tag)
    record["title"] = title


def singles_root(root: PurePath) -> PurePath:
    """Derive Singles only from the registered Albums root."""
    if not root.is_absolute() or ".." in root.parts or root.name.casefold() != "albums":
        raise ValueError("散图目录需要对应已登记的 Albums 图库根目录")
    return root.parent / "Singles"


def yande_root(root: PurePath) -> PurePath:
    return singles_root(root) / "Yande"


YANDE_GROUP_SIZE = 10_000


def _post_number(number: int | str) -> int:
    if (type(number) not in (int, str) or not re.fullmatch(r"[0-9]{1,10}", str(number))
            or not 1 <= int(number) <= 2_147_483_647):
        raise ValueError("请输入有效的 yande.re Post 编号")
    return int(number)


def yande_group(number: int | str) -> str:
    """Ten logical thousand-Post records can share one physical folder."""
    start = _post_number(number) // YANDE_GROUP_SIZE * YANDE_GROUP_SIZE
    return f"{start:07}-{start + YANDE_GROUP_SIZE - 1:07}"


def yande_folder(root: PurePath, number: int | str) -> PurePath:
    return yande_root(root) / yande_group(number)


def yande_base(path: PurePath) -> PurePath | None:
    """Recognize the original flat folder and exactly one canonical numeric layer."""
    if not path.is_absolute() or ".." in path.parts:
        return None
    if path.name.casefold() != "yande":
        match = re.fullmatch(r"([0-9]{7,10})-[0-9]{7,10}", path.name)
        if not match:
            return None
        first = int(match[1])
        if first > 2_147_483_647 or path.name != yande_group(max(1, first)):
            return None
        path = path.parent
    if path.name.casefold() == "yande" and path.parent.name.casefold() == "singles":
        return path
    return None


def is_yande_dir(path: PurePath) -> bool:
    return yande_base(path) is not None


def yande_filename(number: int | str, extension: str) -> str:
    """Format a single Post name without changing its image format."""
    if not re.fullmatch(r"\.?(?:jpg|jpeg|jfif|png|webp|gif|avif|bmp|tiff?)", extension, re.I):
        raise ValueError("散图扩展名不受支持")
    return f"yande.re {_post_number(number)}.{extension.lstrip('.')}"


def single_folder(root: PurePath, *, site: str = "", post_id: int | str | None = None, image_format: str = "",
                  width: int = 0, height: int = 0) -> PurePath:
    """Known source takes priority. For unsourced files use pixel area, never compressed bytes."""
    if site.strip():
        if site.strip().casefold() not in {"yande", "yande.re", "www.yande.re"}:
            raise ValueError("请确认散图来源对应的目录")
        return yande_folder(root, post_id) if post_id is not None else yande_root(root)
    if image_format.casefold().lstrip(".") == "gif":
        return singles_root(root) / "Gif"
    if any(type(n) is not int or n <= 0 for n in (width, height)):
        raise ValueError("请提供有效的散图宽度和高度")
    pixels = width * height
    return singles_root(root) / ("Small" if pixels < 1_000_000 else "Medium" if pixels <= 2048 * 1536 else "Large")


def bucket(title: str) -> str:
    """Use the first meaningful character, leaving the catalog title untouched."""
    for initial in unicodedata.normalize("NFKC", title):
        if not initial.isalnum():
            continue
        if initial.isdigit():
            return "0-9"
        if initial in string.ascii_letters:
            return initial.upper()
        name = unicodedata.name(initial, "")
        if name.startswith(("CJK UNIFIED IDEOGRAPH", "CJK COMPATIBILITY IDEOGRAPH")) or initial == "〇":
            return "Han"
        if name.startswith(("HIRAGANA", "KATAKANA")):
            return "Kana"
        break
    return "Other"


def validate_leaf(title: str, folder_name: str) -> None:
    if (not title.strip() or not folder_name.strip() or re.search(r'[<>:"/\\|?*\x00-\x1f]|[. ]$', folder_name)
            or re.match(r"^(?:CON|PRN|AUX|NUL|COM[0-9¹²³]|LPT[0-9¹²³]) *(?:\.|$)", folder_name, re.I)):
        raise ValueError("请填写图集标题和有效的单层图集目录名")


def archive_path(root: PurePath, title: str, folder_name: str) -> PurePath:
    """Plan a single album path. The caller supplies the reviewed, disambiguated leaf."""
    if not root.is_absolute() or ".." in root.parts or root.name.casefold() != "albums":
        raise ValueError("请选择绝对路径的 Albums 图库根目录")
    validate_leaf(title, folder_name)
    return root / bucket(title) / folder_name


def _group(name: str) -> bool:
    return name.casefold() in _GROUPS


def library_root(home: PurePath) -> PurePath | None:
    """Recover Albums only from an exact, registered book directory."""
    if not home.is_absolute() or ".." in home.parts:
        return None
    if home.parent.name.casefold() == "albums":
        return home.parent
    if _group(home.parent.name) and home.parent.parent.name.casefold() == "albums":
        return home.parent.parent
    return None


def uses_groups(root: Path, records: list[dict]) -> bool:
    """Require a registered book and version, not merely a folder named 'A'."""
    for row in records:
        home = Path(row.get("directory") or ".")
        if (home.parent != root and library_root(home) == root
                and any(Path(v["path"]).is_relative_to(home) for v in row["variants"])):
            return True
    return False


def album_home(directory: PurePath, title: str = "") -> PurePath | None:
    """Find the album containing a version directory, including deeply nested versions."""
    if not directory.is_absolute() or ".." in directory.parts:
        return None
    for root in reversed(directory.parents):
        if root.name.casefold() != "albums":
            continue
        first, *rest = directory.relative_to(root).parts
        if not rest or not _group(first):
            return root / first
        # An old single-letter book may have subfolders like Albums/A/PNG.
        # Its grouped counterpart has a repeated letter (Albums/A/A/PNG).
        if title.casefold() == first.casefold() and rest[0].casefold().split(" [")[0] != first.casefold():
            return root / first
        return root / first / rest[0]
    return None

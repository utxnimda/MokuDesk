"""Read Windows version resources and associate installations with the same executable role."""
from __future__ import annotations

import ctypes
from functools import lru_cache
import hashlib
import ntpath
import os
from pathlib import PureWindowsPath
import re
import unicodedata

from .discovery import resolve_local_file


_VERSION_FIELDS = ("CompanyName", "ProductName", "OriginalFilename", "InternalName", "ProductVersion", "FileVersion")
_VERSION = r"(?P<number>[0-9]{1,9}(?:\.[0-9]{1,9}){0,5})(?:[-. ]?(?P<stage>alpha|beta|preview|rc|dev)[. -]?(?P<revision>[0-9]{0,6}))?"
_LABEL = re.compile(r"^v?\s*" + _VERSION + r"(?=$|[\s+(])", re.I)
_VERSION_PART = re.compile(r"^(?:(?P<title>.+?)[\s_-]+)?(?P<prefix>v?)" + _VERSION + r"$", re.I)
_STAGES = {"dev": 0, "alpha": 1, "beta": 2, "preview": 3, "rc": 4, "": 5}
_GENERIC_DIRS = set("apps applications tools soft software portable portableapps downloads programs versions releases bin x64 x86 win64".split()) | {
    "program files", "program files (x86)", "工具", "软件", "下载",
}
_EMBEDDED_DIRS = set("plugins plug-ins extensions addons add-ons redist runtime runtimes _internal thirdparty third-party resources prebuilt toolchains libexec".split())
_GENERIC_ROLE = re.compile(r"(?:^|[-_. ])(?:setup|install(?:er)?|uninst(?:all(?:er)?)?|unins\d*|"
                           r"update(?:r)?|helper|launcher|worker|agent|service|crashpad(?:_handler)?)(?:$|[-_. \d])", re.I)
_PLACEHOLDER = {"", "n/a", "none", "unknown", "companyname", "company name", "productname",
                "product name", "todo", "todo: <company name>", "todo: <product name>"}
_SHARED_TOOLS = {
    "python": ("python",), "pythonw": ("python",), "node": ("node", "nodejs"), "java": ("java", "jdk", "jre"),
    "javaw": ("java", "jdk", "jre"), "git": ("git", "gitforwindows"), "7za": ("7zip",), "7z": ("7zip",),
    "7zz": ("7zip",), "dotnet": ("dotnet",), "ffmpeg": ("ffmpeg",), "ffprobe": ("ffmpeg",), "electron": ("electron",),
}


@lru_cache(maxsize=1)
def _version_api():
    # Load Microsoft's resource reader from System32. The indexed executable is never loaded as code.
    api = ctypes.WinDLL("version.dll", winmode=0x00000800)
    uint = ctypes.c_uint32
    ptr = ctypes.c_void_p
    api.GetFileVersionInfoSizeW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(uint)]
    api.GetFileVersionInfoSizeW.restype = uint
    api.GetFileVersionInfoW.argtypes = [ctypes.c_wchar_p, uint, uint, ptr]
    api.GetFileVersionInfoW.restype = ctypes.c_int
    api.VerQueryValueW.argtypes = [ptr, ctypes.c_wchar_p, ctypes.POINTER(ptr), ctypes.POINTER(uint)]
    api.VerQueryValueW.restype = ctypes.c_int
    return api


def _version_resource(path: str) -> dict[str, str]:
    if os.name != "nt":
        return {}
    resolved = resolve_local_file(path)
    if not resolved:
        return {}
    api = _version_api()
    filename = str(resolved[0])
    handle = ctypes.c_uint32()
    size = api.GetFileVersionInfoSizeW(filename, ctypes.byref(handle))
    if not 0 < size <= 4 * 1024 * 1024:
        return {}
    buffer = ctypes.create_string_buffer(size)
    if not api.GetFileVersionInfoW(filename, 0, size, buffer):
        return {}

    def query(key: str, width: int = 1) -> tuple[int, int]:
        ref, length = ctypes.c_void_p(), ctypes.c_uint32()
        if api.VerQueryValueW(buffer, key, ctypes.byref(ref), ctypes.byref(length)) and ref.value:
            offset = ref.value - ctypes.addressof(buffer)
            if 0 <= offset < size and length.value * width <= size - offset:
                return ref.value, length.value
        return 0, 0

    result = {}
    ref, length = query("\\")
    if length >= 52:
        fixed = (ctypes.c_uint32 * 13).from_address(ref)
        if fixed[0] == 0xFEEF04BD:
            for name, ms, ls in (("FixedProduct", fixed[4], fixed[5]), ("FixedFile", fixed[2], fixed[3])):
                if ms or ls:
                    result[name] = f"{ms >> 16}.{ms & 65535}.{ls >> 16}.{ls & 65535}"
    ref, length = query(r"\VarFileInfo\Translation")
    translations = []
    for offset in range(0, min(length // 4, 32) * 4, 4):
        lang, page = (ctypes.c_uint16 * 2).from_address(ref + offset)
        translations.append(f"{lang:04x}{page:04x}")
    # Pick a consistent language across releases; older binaries sometimes omit Translation.
    for translation in dict.fromkeys(sorted(translations, key=lambda item: (not item.startswith("0409"), item))
                                     + ["040904b0", "040904e4", "000004b0"]):
        for field in _VERSION_FIELDS:
            if field in result:
                continue
            ref, length = query(f"\\StringFileInfo\\{translation}\\{field}", 2)
            if length:
                value = ctypes.wstring_at(ref, min(length, 192)).partition("\0")[0]
                value = " ".join(value.split())
                if value and all(character.isprintable() for character in value):
                    result[field] = value
        if all(field in result for field in _VERSION_FIELDS):
            break
    return result


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _compact(text: str) -> str:
    return re.sub(r"[\W_]", "", _normalize(text))


def _family_key(*fields: str) -> str:
    return hashlib.sha256("\0".join(_normalize(x) for x in fields).encode("utf-8")).hexdigest()


def _version(value: str) -> tuple[str, str]:
    match = _LABEL.match(re.sub(r",\s*(?=\d)", ".", value.strip()))
    if not match:
        return "", ""
    parts = [int(n) for n in match["number"].split(".")]
    if not any(parts):
        return "", ""
    stage = (match["stage"] or "").lower()
    label = match["number"] + (f"-{stage}{match['revision']}" if stage else "")
    key = "".join(f"{n:09d}" for n in parts + [0] * (6 - len(parts)))
    return label, f"{key}{_STAGES[stage]}{int(match['revision'] or 0):06d}"


def _path_version(path: PureWindowsPath) -> tuple[str, str, str]:
    # Only replace one explicit version component. Keep the drive, product directory and
    # remaining relative path, so the same helper under different applications stays separate.
    parts = list(path.parts)
    for index in range(len(parts) - 1, 0, -1):
        is_file = index == len(parts) - 1
        component = path.stem if is_file else parts[index]
        match = _VERSION_PART.fullmatch(component)
        if not match:
            continue
        title = match["title"] or ""
        major_only = "." not in match["number"]
        if major_only and not match["prefix"] and not re.fullmatch(r"(?:19|20)\d{2}", match["number"]):
            continue
        if not title:
            parent = parts[index - 1].casefold()
            if is_file or index <= 1 or parent in _GENERIC_DIRS or parent == path.anchor.casefold():
                continue
        parts[index] = (title + " " if title else "") + "{version}" + (path.suffix if is_file else "")
        raw = match["number"] + ("-" + match["stage"] + match["revision"] if match["stage"] else "")
        return str(PureWindowsPath(*parts)), raw, title if is_file else path.stem
    return "", "", path.stem


def _stem(value: str) -> str:
    name = ntpath.basename(value)
    if name.casefold().endswith(".mui"):
        name = name[:-4]
    stem, extension = ntpath.splitext(name)
    return stem if extension.casefold() in {".exe", ".com"} else name


def _unversioned_title(name: str, *known_versions: str) -> str:
    match = _VERSION_PART.fullmatch(name)
    if match and match["title"] and any(label == match["number"] or label.startswith(match["number"] + ".")
                                        for label in known_versions):
        return match["title"]
    return name


def _embedded_tool(path: PureWindowsPath, role: str) -> bool:
    directories = [p.casefold() for p in path.parts[:-1]]
    if any(p in _EMBEDDED_DIRS for p in directories):
        return True
    owners = _SHARED_TOOLS.get(role)
    if not owners:
        return False
    # E.g. Python311 installed under LocalAppData/Programs is a Python installation.
    # Another product's bundled Python311, git.exe or 7za.exe is local to that product.
    for index, part in enumerate(directories):
        if index != 1 and (index == 0 or directories[index - 1] not in _GENERIC_DIRS):
            continue
        if any(re.fullmatch(owner + r"(?:\d[\da-z]*)?", _compact(part)) for owner in owners):
            return False
    return True


def _identity(program: dict, path: PureWindowsPath, info: dict) -> dict[str, str]:
    template, path_version, path_stem = _path_version(path)
    role = _normalize(path_stem)
    embedded = _embedded_tool(path, role)
    helper = bool(_GENERIC_ROLE.search(role) or re.search(r"(?:helper|worker|updater|agent|launcher)$", role))
    generic = helper or role in {"app", "main", "run", "client", "server"}
    # A directory naming the host application's release doesn't establish its helper's version.
    path_label = path_version if ((not embedded and not helper) or path_stem != path.stem) else ""
    label, sort = "", ""
    for candidate in (info.get("ProductVersion"), info.get("FixedProduct"), info.get("FileVersion"),
                      info.get("FixedFile"), path_label):
        if candidate:
            label, sort = _version(candidate)
            if label:
                break
    publisher = info.get("CompanyName", "")
    product = _unversioned_title(info.get("ProductName", ""), label, path_version)
    original = _unversioned_title(_stem(info.get("OriginalFilename", "")), label, path_version)
    internal = _unversioned_title(_stem(info.get("InternalName", "")), label, path_version)
    # Installer engines, embedded runtimes and helpers are often copied verbatim into
    # unrelated apps, reusing every version-resource field. Scope those to their installation.
    has_identity = (_normalize(publisher) not in _PLACEHOLDER and _normalize(product) not in _PLACEHOLDER
                    and any(_normalize(value) not in _PLACEHOLDER for value in (original, internal)))
    family = program["id"]
    name = program["name"]
    if label and has_identity and not embedded and not generic:
        family = _family_key("pe-product", publisher, product, original, internal, role)
        # Suite metadata can name Word and Excel alike. Use the executable role for such tools.
        if _compact(role) and _compact(product).endswith(_compact(role)):
            name = product
        else:
            name = f"{product} · {role}"
    elif label and template:
        # Metadata disagreements must still separate two similarly placed applications.
        family = _family_key("versioned-path", template, publisher, product, original, internal)
        name = path_stem if path_stem != path.stem else role
    return {"familyKey": family, "familyName": name, "versionLabel": label, "versionSort": sort}


def describe_installation(program: dict) -> dict[str, str]:
    """Describe this installation without changing its path, program ID or launch entries."""
    path = PureWindowsPath(program["target"])
    if not re.fullmatch(r"[a-z]:", path.drive, re.I) or not path.is_absolute() or path.suffix.lower() not in {".exe", ".com"}:
        return {"familyKey": program["id"], "familyName": program["name"], "versionLabel": "", "versionSort": ""}
    return _identity(program, path, _version_resource(str(path)))

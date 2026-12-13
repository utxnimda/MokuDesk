"""Shared media release/translation group registry.

The historic collection catalog stores a single ``press_group`` code.  That
code can name a release group, a translation group, or an abbreviation for a
combination of up to four groups.  This module keeps that compatible storage
shape while exposing the normalized relationships to every feature.
"""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from work_catalog_yaml.layout import feature_data_root, workspace_root
from work_catalog_yaml.persistence import FileWrite, commit_file_writes, directory_write_transaction, history_snapshot_name
from work_catalog_yaml.yaml_io import dump_yaml_string, load_yaml, load_yaml_string


_NOTE_RELATIVE_PATH = Path("data/source/Animation/Note.h")
_REGISTRY_RELATIVE_PATH = Path("db/groups.yaml")
_CODE_RE = re.compile(r"^[A-Z0-9]{1,16}$")
_SECTIONS = {"release": "release_groups", "translation": "translation_groups",
             "combination": "combinations", "catalog-only": "catalog_only_groups"}
_JOINT = re.compile(r"\s*[+&×]\s*")
_DEFINITION_RE = re.compile(r"^([A-Z0-9]+)(?:\s*-\s*(.*))?$")
_COMBINATION_RE = re.compile(r"^([A-Z0-9]+)\s*=\s*(.+)$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T")
_PLACEHOLDER_CODES = {"", "----"}
_MEMBER_CORRECTIONS = {
    "TGTDS": "TGTD",  # Note.h defines TGTD, but FLTG historically says TGTDS.
    "VCP": "VCB",  # Note.h defines VCB, but VCBE historically says VCP.
}
_CATALOG_RELEASE_GROUPS = {
    "JSUM": {
        "names": ["Jsum"],
        "aliases": ["JSUM"],
        "source": "collection-detail catalog",
    }
}


def default_media_group_note_path() -> Path:
    return (workspace_root() / _NOTE_RELATIVE_PATH).resolve()


def default_media_group_registry_path() -> Path:
    return feature_data_root("media-group-registry") / _REGISTRY_RELATIVE_PATH


def default_collection_catalog_root() -> Path:
    return (feature_data_root("collection-detail") / "db").resolve()


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def normalize_press_group(value: str | None) -> str:
    """Keep a real group code, treating legacy dash placeholders as no group."""

    group = unicodedata.normalize("NFKC", value or "").strip()
    return "" if group and set(group) == {"-"} else group


def normalized_press_group(value: str | None) -> str:
    """Comparison key for an exact group, including the legitimate empty group."""

    return normalize_press_group(value).casefold()


def _append_unique(values: list[str], value: Any) -> None:
    text = _clean_text(value)
    if text and text not in values:
        values.append(text)


def _definition_row(code: str, kind: str) -> dict[str, Any]:
    return {
        "code": code,
        "kind": kind,
        "names": [],
        "aliases": [],
        "sources": [],
    }


def _parse_note(note_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    text = note_path.read_text(encoding="utf-8")
    definitions: dict[str, dict[str, Any]] = {}
    combinations: list[dict[str, Any]] = []
    in_definitions = False
    in_combinations = False
    release_section = False

    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped == "//BD组代号":
            in_definitions = True
            continue
        if stripped.startswith("//顺序为"):
            in_definitions = False
            continue
        if stripped.startswith("//--观望"):
            in_combinations = False
            continue
        if not stripped.startswith("//"):
            continue
        content = stripped[2:].strip()
        combo_match = _COMBINATION_RE.fullmatch(content)
        if combo_match:
            in_combinations = True
            code = combo_match.group(1).strip().upper()
            raw_members = [part.strip().upper() for part in combo_match.group(2).split("+")]
            members = [_MEMBER_CORRECTIONS.get(member, member) for member in raw_members if member]
            corrections = [
                {"from": before, "to": after}
                for before, after in zip(raw_members, members)
                if before != after
            ]
            combinations.append(
                {
                    "code": code,
                    "kind": "combination",
                    "members": members,
                    "raw_members": raw_members,
                    "corrections": corrections,
                    "sources": [
                        {
                            "file": _NOTE_RELATIVE_PATH.as_posix(),
                            "line": line_number,
                            "raw": raw_line.strip(),
                        }
                    ],
                }
            )
            continue
        if in_combinations or not in_definitions or not content:
            continue

        main, _separator, alias = content.partition("//")
        definition_match = _DEFINITION_RE.fullmatch(main.strip())
        # HSUB is the one historic definition without a dash.  Keep accepting
        # that source form, but retain its exact line in provenance.
        if definition_match is None:
            loose = main.strip().split(None, 1)
            if loose and _CODE_RE.fullmatch(loose[0].upper()):
                definition_match = _DEFINITION_RE.fullmatch(
                    loose[0].upper() + (" - " + loose[1] if len(loose) > 1 else "")
                )
        if definition_match is None:
            continue
        code = definition_match.group(1).strip().upper()
        if code == "VCB":
            release_section = True
        kind = "release" if release_section else "translation"
        row = definitions.setdefault(code, _definition_row(code, kind))
        row["sources"].append(
            {
                "file": _NOTE_RELATIVE_PATH.as_posix(),
                "line": line_number,
                "raw": raw_line.strip(),
            }
        )
        name = _clean_text(definition_match.group(2))
        if name:
            _append_unique(row["names"], name)
        if alias:
            _append_unique(row["aliases"], alias)

    translation = [row for row in definitions.values() if row["kind"] == "translation"]
    release = [row for row in definitions.values() if row["kind"] == "release"]
    return translation, release, combinations


def _walk_press_group_codes(value: Any) -> Iterable[str]:
    if isinstance(value, dict):
        raw = value.get("press_group")
        if isinstance(raw, str):
            code = raw.strip().upper()
            if code not in _PLACEHOLDER_CODES:
                yield code
        for child in value.values():
            yield from _walk_press_group_codes(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_press_group_codes(child)


def observed_catalog_group_codes(catalog_root: str | Path | None = None) -> tuple[str, ...]:
    root = Path(catalog_root or default_collection_catalog_root()).expanduser().resolve()
    codes: set[str] = set()
    if not root.is_dir():
        return ()
    for yaml_path in sorted(root.glob("*.yaml")):
        try:
            raw = load_yaml(yaml_path)
        except (OSError, ValueError):
            continue
        codes.update(_walk_press_group_codes(raw))
    return tuple(sorted(codes))


def _normalize_base_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(rows, key=lambda row: str(row.get("code") or ""))


def build_media_group_registry(
    *,
    note_path: str | Path | None = None,
    catalog_root: str | Path | None = None,
    generated_at: datetime | None = None,
) -> dict[str, Any]:
    note = Path(note_path or default_media_group_note_path()).expanduser().resolve()
    if not note.is_file():
        raise FileNotFoundError(f"media group note not found: {note}")
    translation, release, combinations = _parse_note(note)

    base_by_code = {row["code"]: row for row in (*translation, *release)}
    for code, extra in _CATALOG_RELEASE_GROUPS.items():
        row = base_by_code.get(code)
        if row is None:
            row = _definition_row(code, "release")
            release.append(row)
            base_by_code[code] = row
        for name in extra["names"]:
            _append_unique(row["names"], name)
        for alias in extra["aliases"]:
            _append_unique(row["aliases"], alias)
        row["sources"].append({"kind": extra["source"]})

    combination_by_code: dict[str, dict[str, Any]] = {}
    normalized_combinations: list[dict[str, Any]] = []
    for row in release:
        row["classifier_family"] = str(row["code"])
    for row in combinations:
        code = str(row["code"])
        if code in combination_by_code:
            raise ValueError(f"duplicate media group combination: {code}")
        members = [str(member) for member in row["members"]]
        if not 2 <= len(members) <= 4:
            raise ValueError(f"media group combination {code} must contain 2-4 members")
        release_members = [member for member in members if base_by_code.get(member, {}).get("kind") == "release"]
        translation_members = [
            member for member in members if base_by_code.get(member, {}).get("kind") == "translation"
        ]
        unknown_members = [member for member in members if member not in base_by_code]
        classifier_family = (
            "VCB"
            if "VCB" in release_members
            else "JSUM"
            if "JSUM" in release_members
            else release_members[0]
            if len(release_members) == 1
            else ""
        )
        normalized = {
            **row,
            "release_groups": release_members,
            "translation_groups": translation_members,
            "unknown_members": unknown_members,
            "classifier_family": classifier_family,
        }
        combination_by_code[code] = normalized
        normalized_combinations.append(normalized)

    observed = observed_catalog_group_codes(catalog_root)
    known_codes = set(base_by_code) | set(combination_by_code)
    legacy = [
        {
            "code": code,
            "kind": "catalog-only",
            "names": [],
            "aliases": [],
            "source": "collection-detail catalog",
            "classifier_family": "VCB" if code.startswith("VCB") else "",
        }
        for code in observed
        if code not in known_codes
    ]

    release = _normalize_base_rows(release)
    translation = _normalize_base_rows(translation)
    normalized_combinations.sort(key=lambda row: str(row["code"]))
    legacy.sort(key=lambda row: str(row["code"]))
    note_hash = hashlib.sha256(note.read_bytes()).hexdigest()
    moment = generated_at or datetime.now()
    all_codes = sorted(known_codes | {row["code"] for row in legacy})
    duplicate_definitions = [
        {
            "code": str(row["code"]),
            "reason": "Note.h contains multiple definitions; names and aliases were retained",
            "sources": [dict(source) for source in row.get("sources") or []],
        }
        for row in (*translation, *release)
        if len(row.get("sources") or []) > 1 and str(row["code"]) not in _CATALOG_RELEASE_GROUPS
    ]
    corrected_combinations = [
        {
            "code": str(row["code"]),
            "reason": "undefined historic member spelling was normalized",
            "corrections": [dict(correction) for correction in row.get("corrections") or []],
            "sources": [dict(source) for source in row.get("sources") or []],
        }
        for row in normalized_combinations
        if row.get("corrections")
    ]
    return {
        "version": 1,
        "generated_at": moment.isoformat(timespec="seconds"),
        "sources": {
            "note": {
                "path": _NOTE_RELATIVE_PATH.as_posix(),
                "sha256": note_hash,
            },
            "catalog_root": "data/features/collection-detail/db",
        },
        "rules": {
            "combination_member_limit": 4,
            "catalog_storage_field": "press_group",
            "member_corrections": dict(_MEMBER_CORRECTIONS),
        },
        "release_groups": release,
        "translation_groups": translation,
        "combinations": normalized_combinations,
        "catalog_only_groups": legacy,
        "review_required": [*duplicate_definitions, *corrected_combinations],
        "press_group_codes": all_codes,
        "statistics": {
            "release_group_count": len(release),
            "translation_group_count": len(translation),
            "combination_count": len(normalized_combinations),
            "catalog_only_group_count": len(legacy),
            "press_group_code_count": len(all_codes),
            "observed_catalog_code_count": len(observed),
        },
    }


def _validate_group_code(code: Any, *, label: str) -> str:
    value = unicodedata.normalize("NFKC", _clean_text(code))
    if not value.isascii() or not _CODE_RE.fullmatch(value.upper()):
        raise ValueError(f"{label} has invalid code: {code!r}")
    return value.upper()


def validate_media_group_registry(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ValueError("media group registry must be a version 1 YAML object")
    seen: set[str] = set()
    atomic_codes: set[str] = set()
    combination_rows: list[dict[str, Any]] = []
    for section in ("release_groups", "translation_groups", "combinations", "catalog_only_groups"):
        rows = raw.get(section)
        if not isinstance(rows, list):
            raise ValueError(f"media group registry section must be a list: {section}")
        for index, row in enumerate(rows):
            if not isinstance(row, dict):
                raise ValueError(f"{section}[{index}] must be an object")
            code = _validate_group_code(row.get("code"), label=f"{section}[{index}]")
            if code in seen:
                raise ValueError(f"duplicate media group code: {code}")
            seen.add(code)
            if section in {"release_groups", "translation_groups"}:
                atomic_codes.add(code)
            if section == "combinations":
                combination_rows.append(row)
                members = row.get("members")
                if not isinstance(members, list) or not 2 <= len(members) <= 4:
                    raise ValueError(f"combination {code} must contain 2-4 members")
                normalized_members = [
                    _validate_group_code(member, label=f"combination {code} member")
                    for member in members
                ]
                if len(normalized_members) != len(set(normalized_members)):
                    raise ValueError(f"combination {code} contains duplicate members")
    for row in combination_rows:
        code = _validate_group_code(row.get("code"), label="combination")
        members = [_validate_group_code(member, label=f"combination {code} member") for member in row["members"]]
        unknown = sorted(set(members) - atomic_codes)
        if unknown:
            raise ValueError(
                f"combination {code} references undefined or non-atomic members: {', '.join(unknown)}"
            )
        translation_groups = row.get("translation_groups")
        if not isinstance(translation_groups, list) or len(translation_groups) > 4:
            raise ValueError(f"combination {code} translation_groups must be a list of at most 4 codes")
        normalized_translations = {
            _validate_group_code(member, label=f"combination {code} translation group")
            for member in translation_groups
        }
        if not normalized_translations.issubset(set(members)):
            raise ValueError(f"combination {code} translation_groups must be members of the combination")
    codes = raw.get("press_group_codes")
    if not isinstance(codes, list):
        raise ValueError("press_group_codes must be a list")
    normalized_codes = [
        _validate_group_code(code, label=f"press_group_codes[{index}]")
        for index, code in enumerate(codes)
    ]
    if len(normalized_codes) != len(set(normalized_codes)):
        raise ValueError("press_group_codes contains duplicate codes")
    if set(normalized_codes) != seen:
        raise ValueError("press_group_codes does not match the registry sections")
    return raw


def load_media_group_registry(path: str | Path | None = None) -> dict[str, Any]:
    registry_path = Path(path or default_media_group_registry_path()).expanduser().resolve()
    if not registry_path.is_file():
        return validate_media_group_registry(build_media_group_registry())
    return validate_media_group_registry(load_yaml(registry_path))


def _group_label(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


class _GroupIndex:
    """Keep historical ambiguous labels readable without guessing their owner."""

    def __init__(self, raw: dict[str, Any]):
        self.kinds: dict[str, str] = {}
        self.labels: dict[str, set[str]] = {}
        self.joint: dict[frozenset[str], set[str]] = {}
        for kind, section in _SECTIONS.items():
            for row in raw[section]:
                code = _validate_group_code(row["code"], label=section)
                self.kinds[code] = kind
                for name in (code, *row.get("names", []), *row.get("aliases", [])):
                    if name:
                        self.labels.setdefault(_group_label(str(name)), set()).add(code)
                if kind == "combination":
                    members = frozenset(_validate_group_code(v, label=code) for v in row["members"])
                    self.joint.setdefault(members, set()).add(code)

    def resolve(self, value: str, *, atomic: bool = False) -> str:
        label = _group_label(value)
        hits = self.labels.get(label)
        if not hits and not atomic and _JOINT.search(label):
            members = self.members(_JOINT.split(label))
            hits = self.joint.get(frozenset(members))
        if not hits:
            raise ValueError(f"组名或简称「{value}」未登记，请先核对简称表并确认新增")
        if len(hits) != 1:
            raise ValueError(f"组名「{value}」有歧义，请指定简称：{'、'.join(sorted(hits))}")
        code, = hits
        if self.kinds[code] == "catalog-only":
            raise ValueError(f"「{code}」仅见于历史收集记录，尚未在简称表确认")
        if atomic and self.kinds[code] == "combination":
            raise ValueError(f"联合组不能作为其他联合组的成员：{code}")
        return code

    def members(self, values: list[str]) -> list[str]:
        if not 2 <= len(values) <= 4:
            raise ValueError("联合组需要 2 至 4 个已登记成员")
        codes = [self.resolve(value, atomic=True) for value in values]
        if len(set(codes)) != len(codes):
            raise ValueError("联合组不能包含重复成员")
        return codes


def resolve_press_group(value: str | None, path: str | Path | None = None) -> str:
    """Resolve an explicit choice for a new catalog value. Never infer a new code."""
    if value is not None and not isinstance(value, str):
        raise ValueError("组名或简称必须为文本")
    group = normalize_press_group(value)
    if not group:
        return ""
    try:
        registry = load_media_group_registry(path)
    except FileNotFoundError as exc:
        raise ValueError("尚无组简称表，请先确认并登记首个组") from exc
    return _GroupIndex(registry).resolve(group)


def _empty_media_group_registry() -> dict[str, Any]:
    return {"version": 1, **{key: [] for key in _SECTIONS.values()}, "press_group_codes": [],
            "rules": {"combination_member_limit": 4, "catalog_storage_field": "press_group"}}


def _read_registry_for_edit(path: str | Path | None) -> tuple[Path, bytes | None, dict[str, Any]]:
    target = Path(path or default_media_group_registry_path()).expanduser()
    if not target.is_absolute() or target.is_symlink():
        raise ValueError("组简称表必须是普通文件的绝对路径")
    if target.exists():
        previous = target.read_bytes()
        return target, previous, validate_media_group_registry(load_yaml_string(previous.decode("utf-8")))
    if path is None and default_media_group_note_path().is_file():
        raw = build_media_group_registry()
    else:
        raw = _empty_media_group_registry()
    return target, None, validate_media_group_registry(raw)


def _registration_text(value: str) -> str:
    if (not isinstance(value, str) or not normalize_press_group(value) or len(value) > 120
            or any(unicodedata.category(c) in ("Cc", "Cf") for c in value)):
        raise ValueError("请提供有效的组名、别名或成员，最长 120 个字符")
    return value.strip()


def _catalog_placeholder(raw, code):
    for row in raw["catalog_only_groups"]:
        if _validate_group_code(row["code"], label="catalog-only") == code:
            if row.get("names") or row.get("aliases") or row.get("kind") != "catalog-only":
                raise ValueError("历史组已有名称、别名或其他角色，请先核对原记录")
            return row
    raise ValueError("找不到待确认的历史简称，请重新核对简称表")


def _registration(raw, previous, name, code, kind, aliases, members, *, confirm_catalog=False):
    if kind not in ("release", "translation", "combination"):
        raise ValueError("请选择压制组、字幕组或联合组")
    if not isinstance(code, str) or not re.fullmatch(r"[A-Za-z0-9]{1,16}", unicodedata.normalize("NFKC", code).strip(" ")):
        raise ValueError("组简称只能包含 1 至 16 个英文字母或数字")
    code = _validate_group_code(code, label="组简称")
    name = _registration_text(name)
    if not isinstance(aliases, (tuple, list)) or not isinstance(members, (tuple, list)):
        raise ValueError("组别名和联合组成员须为数组")
    aliases = [_registration_text(value) for value in aliases]
    members = [_registration_text(value) for value in members]
    if type(confirm_catalog) is not bool:
        raise ValueError("确认历史简称需要明确的布尔值")
    if confirm_catalog:
        if (kind not in ("release", "translation") or aliases or members
                or _validate_group_code(name, label="历史组名") != code):
            raise ValueError("确认历史简称只能用原码作为同名压制组或字幕组，不可追加别名或成员")
        _catalog_placeholder(raw, code)
        name = code
    index = _GroupIndex(raw)
    if kind == "combination":
        members = index.members(members)
    elif members:
        raise ValueError("只有联合组可以指定成员")
    labels = [code, name, *aliases]
    keys = [_group_label(label) for label in labels]
    if len(set(keys)) != len(set(keys[:2])) + len(aliases):
        raise ValueError("组别名重复或与组名、简称相同")
    existing = index.kinds.get(code) == kind
    for label, key in zip(labels, keys):
        owners = index.labels.get(key, set())
        if owners and (not (existing or confirm_catalog) or owners != {code}):
            raise ValueError(f"简称、组名或别名「{label}」已被占用：{'、'.join(sorted(owners))}")
        if existing and not owners:
            raise ValueError(f"简称 {code} 已登记，不能直接覆盖原组名或别名")
        if _JOINT.search(key):
            if not members or set(index.members(_JOINT.split(key))) != set(members):
                raise ValueError("组名或别名包含联合组分隔符，请核对成员并按联合组登记")
    if members:
        registered = index.joint.get(frozenset(members), set())
        if registered != ({code} if existing else set()):
            raise ValueError("联合组成员已登记或与原组不一致，请核对简称：" + "、".join(sorted(registered)))
    title = {"release": "压制组", "translation": "字幕组", "combination": "联合组"}[kind]
    action = "已登记" if existing else "初始化组简称表并新增" if previous is None else "新增"
    summary = f"{action}{title}「{name}」简称 {code}"
    if confirm_catalog:
        summary = f"确认历史简称 {code} 为正式{title}「{code}」，保留原收集记录"
    if aliases:
        summary += "，别名 " + "、".join(aliases)
    if members:
        summary += "，成员 " + " + ".join(members)
    if len(summary) > 320:
        raise ValueError("登记确认摘要过长，请缩短组名或别名")
    # A legacy Note.h import generates a timestamp on every read. Bind only the stable content.
    snapshot = previous if previous is not None else dump_yaml_string(
        {k: v for k, v in raw.items() if k != "generated_at"}).encode("utf-8")
    return {"status": "existing" if existing else "ready", "code": code, "name": name,
            "aliases": aliases, "members": members, "kind": kind, "summary": summary,
            **({"confirm_catalog": True} if confirm_catalog else {}),
            "registry_sha256": hashlib.sha256(snapshot).hexdigest()}


def preview_add_media_group(name: str, code: str, *, kind: str = "release", aliases=(), members=(),
                            confirm_catalog: bool = False, path: str | Path | None = None) -> dict[str, Any]:
    """Read-only registration preview, including first use in an empty workspace."""
    _, previous, raw = _read_registry_for_edit(path)
    return _registration(raw, previous, name, code, kind, aliases, members, confirm_catalog=confirm_catalog)


def _write_registry(target: Path, previous: bytes | None, raw: dict[str, Any]) -> None:
    text = dump_yaml_string(validate_media_group_registry(raw))
    if previous and b"\r\n" in previous:
        text = text.replace("\n", "\r\n")
    history = target.parent.parent / "history" if target.parent.name == "db" else target.parent / "history"
    commit_file_writes([FileWrite(target, text.encode("utf-8"), previous, history / history_snapshot_name(target))])


def apply_add_media_group(plan: dict[str, Any], *, summary: str,
                          path: str | Path | None = None) -> dict[str, Any]:
    """Recheck the session-owned preview under the registry lock before saving."""
    if not isinstance(plan, dict) or not summary or summary != plan.get("summary"):
        raise ValueError("简称登记摘要未确认或不匹配，请重新预览")
    target, previous, raw = _read_registry_for_edit(path)
    confirm_catalog = plan.get("confirm_catalog", False)
    if _registration(raw, previous, *(plan.get(k) for k in ("name", "code", "kind", "aliases", "members")),
                     confirm_catalog=confirm_catalog) != plan:
        raise ValueError("组简称表或登记计划已变化，请重新预览")
    if plan["status"] == "existing":
        return dict(plan)
    target.parent.mkdir(parents=True, exist_ok=True)
    with directory_write_transaction(target.parent):
        code, kind, members = plan["code"], plan["kind"], plan["members"]
        row = {}
        if confirm_catalog:
            row = _catalog_placeholder(raw, code)
            raw["catalog_only_groups"].remove(row)
        else:
            raw["press_group_codes"].append(code)
            raw["press_group_codes"].sort()
        row.update(code=code, kind=kind, names=[plan["name"]], aliases=plan["aliases"])
        row["sources"] = [*row.get("sources", []), {"kind": "user-confirmed"}]
        if kind == "release":
            row["classifier_family"] = code
        if kind == "combination":
            index = _GroupIndex(raw)
            releases = [m for m in members if index.kinds[m] == "release"]
            translations = [m for m in members if index.kinds[m] == "translation"]
            family = next((m for m in ("VCB", "JSUM") if m in releases), releases[0] if len(releases) == 1 else "")
            row.update(members=members, release_groups=releases, translation_groups=translations,
                       unknown_members=[], classifier_family=family)
        raw[_SECTIONS[kind]].append(row)
        stats = raw.setdefault("statistics", {})
        for section in (*_SECTIONS.values(), "press_group_codes"):
            stats[section[:-1] + "_count"] = len(raw[section])
        _write_registry(target, previous, raw)
    return {**plan, "status": "applied"}


def save_media_group_registry(
    *,
    path: str | Path | None = None,
    note_path: str | Path | None = None,
    catalog_root: str | Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    registry_path = Path(path or default_media_group_registry_path()).expanduser()
    payload = validate_media_group_registry(
        build_media_group_registry(note_path=note_path, catalog_root=catalog_root)
    )
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    with directory_write_transaction(registry_path.parent):
        previous = registry_path.read_bytes() if registry_path.is_file() else None
        if previous is not None:
            current = validate_media_group_registry(load_yaml_string(previous.decode("utf-8")))
            for section in _SECTIONS.values():
                if any(row not in payload[section] for row in current[section]):
                    raise ValueError("重新导入会覆盖既有简称表中的记录，请先核对差异")
        _write_registry(registry_path, previous, payload)
    return registry_path, payload


def media_group_registry_api_payload(path: str | Path | None = None, *, allow_uninitialized: bool = False) -> dict[str, Any]:
    # A new workspace has neither a registry nor a legacy import. Reading UI
    # options must not create a registry or change the rules for accepting codes.
    target = Path(path or default_media_group_registry_path()).expanduser()
    if allow_uninitialized and not os.path.lexists(target) and not os.path.lexists(default_media_group_note_path()):
        raw = _empty_media_group_registry()
    else:
        raw = load_media_group_registry(path)
    options: list[dict[str, Any]] = []
    for section in ("release_groups", "translation_groups", "combinations", "catalog_only_groups"):
        for row in raw[section]:
            code = str(row["code"])
            names = [str(name) for name in row.get("names", []) if str(name).strip()]
            members = [str(member) for member in row.get("members", []) if str(member).strip()]
            label = (
                f"{code} = {' + '.join(members)}"
                if members
                else f"{code} · {' / '.join(names)}"
                if names
                else code
            )
            options.append(
                {
                    "code": code,
                    "label": label,
                    "kind": str(row.get("kind") or ""),
                    "members": members or [code],
                    "release_groups": list(row.get("release_groups") or ([code] if section == "release_groups" else [])),
                    "translation_groups": list(
                        row.get("translation_groups") or ([code] if section == "translation_groups" else [])
                    ),
                    "classifier_family": str(row.get("classifier_family") or ("VCB" if code == "VCB" else "")),
                }
            )
    kind_order = {"release": 0, "combination": 1, "translation": 2, "catalog-only": 3}
    options.sort(key=lambda item: (kind_order.get(str(item["kind"]), 9), str(item["code"])))
    return {
        **raw,
        "registry_path": str(Path(path or default_media_group_registry_path()).expanduser().resolve()),
        "options": options,
    }


def media_group_code_known(code: str, path: str | Path | None = None) -> bool:
    wanted = normalize_press_group(code).upper()
    raw = load_media_group_registry(path)
    return any(_validate_group_code(row["code"], label=section) == wanted
               for section in ("release_groups", "translation_groups", "combinations") for row in raw[section])


def media_group_classifier_family(code: str, path: str | Path | None = None) -> str:
    wanted = _clean_text(code).upper()
    if wanted.startswith("VCB"):
        return "VCB"
    raw = load_media_group_registry(path)
    for section in ("release_groups", "combinations", "catalog_only_groups"):
        for row in raw[section]:
            if str(row.get("code") or "").upper() != wanted:
                continue
            if wanted == "VCB":
                return "VCB"
            return _clean_text(row.get("classifier_family")).upper()
    return ""


__all__ = [
    "apply_add_media_group",
    "preview_add_media_group",
    "resolve_press_group",
    "normalize_press_group",
    "normalized_press_group",
    "build_media_group_registry",
    "default_collection_catalog_root",
    "default_media_group_note_path",
    "default_media_group_registry_path",
    "load_media_group_registry",
    "media_group_classifier_family",
    "media_group_code_known",
    "media_group_registry_api_payload",
    "observed_catalog_group_codes",
    "save_media_group_registry",
    "validate_media_group_registry",
]

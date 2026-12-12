"""Read-only release inference from a verified directory snapshot.

Press groups here are suggestions. Only the user's per-version choice belongs
in the target layout and catalog. No media or release-supplied text is opened.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
import unicodedata

from work_catalog_yaml.common.log_files import ordinary_log_file
from work_catalog_yaml.layout import feature_data_root
from work_catalog_yaml.media_groups import media_group_registry_api_payload
from work_catalog_yaml.storage.filesystem import ordinary_directory

from .category_rules import SUBTITLE_EXTENSIONS, VIDEO_EXTENSIONS
from .snapshots import relative_path
from .strategies import GenericOrganizer, PUBLISHER_CONTAINERS, infer_release_metadata, propose_layout


_TAG = re.compile(r"\[([^\[\]]+)\]|【([^【】]+)】|\(([^()]+)\)")
_YEAR = re.compile(r"(?i)(?<![\dx×])((?:19|20)\d{2})(?![\dx×pi])")
_HEIGHT = re.compile(r"(?i)(?<!\d)(?:\d{3,4}[x×](\d{3,4})|(\d{3,4})[pi])(?!\d)")
_PAGE_SIZE = 10


def _key(value):
    return unicodedata.normalize("NFKC", value).strip().casefold()


def _unique(values):
    distinct = set(values) - {""}
    return next(iter(distinct)) if len(distinct) == 1 else ""


def lookup_groups(query, page=1):
    groups = _Groups()
    rows, total = groups.page(query, page)
    return {"groups": rows, "group_total": total, "page": page,
            "group_page_size": _PAGE_SIZE, "group_registry_available": groups.available}


class _Groups:
    def __init__(self):
        self.lookup = defaultdict(set)
        self.rows = {}
        self.combos = defaultdict(set)
        try:
            registry = media_group_registry_api_payload()
        except FileNotFoundError:
            # A fresh workspace may have neither the registry nor a legacy note.
            self.available = False
            return
        self.available = True
        for row in registry["options"]:
            code = row["code"]
            self.rows[code] = row
            if row["kind"] == "combination":
                self.combos[frozenset(row["members"])].add(code)
        for section in ("release_groups", "translation_groups", "combinations", "catalog_only_groups"):
            for group in registry[section]:
                for alias in [group["code"], *group.get("names", []), *group.get("aliases", [])]:
                    if alias:
                        self.lookup[_key(alias)].add(group["code"])

    def page(self, query, page):
        if type(page) is not int or page < 1:
            raise ValueError("组别页码必须是正整数")
        query = _key(query)
        hits = {code for alias, codes in self.lookup.items() if query in alias for code in codes}
        matches = [row for row in self.rows.values() if hits.intersection(row["members"]) or row["code"] in hits]
        matches.sort(key=lambda row: row["code"] not in self.lookup.get(query, ()))
        start = (page - 1) * _PAGE_SIZE
        return [{"code": row["code"], "label": row["label"][:140], "kind": row["kind"],
                 "release_groups": row["release_groups"][:4], "translation_groups": row["translation_groups"][:4]}
                for row in matches[start:start + _PAGE_SIZE]], len(matches)

    def roles(self, value):
        codes = set()
        ambiguous = False
        tokens = [value] if _key(value) in self.lookup else re.split(r"\s*[+&×]\s*", value)
        for token in tokens:
            matches = self.lookup.get(_key(token), set())
            codes.update(matches)
            ambiguous |= len(matches) > 1
        if not codes:
            return set(), set()
        combinations = self.combos.get(frozenset(codes), set())
        releases = {code for code in codes if self.rows[code]["kind"] in {"release", "combination"}}
        subtitles = {group for code in codes for group in self.rows[code]["translation_groups"]}
        if combinations and not ambiguous:
            releases = combinations
        return releases, subtitles


@dataclass(frozen=True)
class _Labels:
    title: str
    press_format: str
    resolution: str
    releases: frozenset[str]
    subtitles: frozenset[str]


def _labels(name, groups):
    releases, subtitles = set(), set()

    def strip_group(match):
        token = next(value for value in match.groups() if value)
        press, translation = groups.roles(token)
        releases.update(press)
        subtitles.update(translation)
        return " " if press or translation else match[0]

    cleaned = _TAG.sub(strip_group, name)
    registered = groups.combos.get(frozenset(releases | subtitles))
    if registered and len(releases) == 1:
        releases = registered
    resolution = _unique((match[1] or match[2]) + "p" for match in _HEIGHT.finditer(cleaned))
    metadata = infer_release_metadata(_HEIGHT.sub(" ", cleaned))
    if not releases:
        suggested = infer_release_metadata(name)["press_group"]
        if suggested:
            press, translation = groups.roles(suggested)
            subtitles.update(translation)
            if press:
                releases.update(press)
            elif not translation:
                releases.add(suggested)
    return _Labels(metadata["title"], metadata["press_format"], resolution, frozenset(releases), frozenset(subtitles))


def _release_prefix(path, groups, organizer):
    first, separator, _ = path.partition("/")
    if not separator or first.casefold() in PUBLISHER_CONTAINERS:
        return ""
    rule = organizer.filter_directory([first])
    if rule and (rule.category != "Others" or rule.prefix_length):
        return ""
    label = _labels(first, groups)
    if label.press_format or label.resolution or label.releases or groups.roles(first)[0]:
        return first + "/"
    return ""


def _split_versions(files, groups, organizer, assignments):
    """Split explicit release folders or repeated main episodes with different encodes."""
    prefixes = {}
    episodes = {}
    labels = {}
    for path in files:
        name = Path(path)
        if name.suffix.lower() not in VIDEO_EXTENSIONS:
            continue
        prefix = _release_prefix(path, groups, organizer)
        local = path.removeprefix(prefix)
        if organizer.classify_file(local).category != "Disc":
            continue
        episodes[path] = organizer.episode_key(local)
        prefixes[path] = prefix
        labels[path] = _labels(name.stem, groups)

    split_fields = defaultdict(list)
    for key in ("press_format", "resolution", "releases"):
        by_episode = defaultdict(set)
        for path, episode in episodes.items():
            value = getattr(labels[path], key)
            # A movie may have two full encodes and no episode number.
            identity = episode or _key(labels[path].title)
            if value and identity:
                by_episode[prefixes[path], identity].add(value)
        for (prefix, _), choices in by_episode.items():
            if len(choices) > 1 and key not in split_fields[prefix]:
                split_fields[prefix].append(key)

    buckets = {}
    for path, label in labels.items():
        prefix = prefixes[path]
        identity = (prefix, *(getattr(label, field) for field in split_fields[prefix]))
        buckets.setdefault(identity, []).append(path)
    if not buckets:
        buckets[("",)] = []
    if len(buckets) > 32:
        raise ValueError("识别出超过 32 个版本，请缩小为单部作品目录")
    versions = {}
    assigned = {}
    for index, (identity, main) in enumerate(buckets.items(), 1):
        version_id = f"v{index}"
        versions[version_id] = {"version_id": version_id, "_prefix": identity[0], "_files": [],
                                "_labels": dict(zip(split_fields[identity[0]], identity[1:])), "_main": main}
        for path in main:
            assigned[path] = version_id

    unassigned = []
    if assignments.keys() - files.keys() or any(version not in versions for version in assignments.values()):
        raise ValueError("手动归属必须引用本次扫描的文件和版本编号")
    for path in files:
        selected = assignments.get(path) or assigned.get(path)
        if path in assigned and selected != assigned[path]:
            raise ValueError("正片决定版本划分，只能为附件改选归属")
        if not selected:
            candidates = list(versions)
            if len(candidates) > 1:
                explicit = [key for key, row in versions.items() if row["_prefix"] and path.startswith(row["_prefix"])]
                candidates = explicit or candidates
                label = _labels(Path(path).stem, groups)
                candidates = [key for key in candidates
                              if all(not getattr(label, field) or getattr(label, field) == value
                                     for field, value in versions[key]["_labels"].items())]
            if len(candidates) != 1:
                unassigned.append(path)
                continue
            selected = candidates[0]
        versions[selected]["_files"].append(path)
    return list(versions.values()), unassigned, episodes, labels


def inspect_release(source: Path, facts: dict, *, group_query="", page=1, assignments=None):
    """Build bounded MCP evidence. Underscore fields remain local to the session."""
    if not facts["files"]:
        raise ValueError("目录里没有可登记的文件")
    files = {relative_path(row["relative_path"]): row["size"] for row in facts["files"]}
    groups = _Groups()
    options, total = groups.page(group_query, page)
    organizer = GenericOrganizer()
    versions, unassigned, episodes, labels = _split_versions(files, groups, organizer, assignments or {})
    root = _labels(source.name, groups)
    for version in versions:
        prefix = version["_prefix"].rstrip("/")
        folder = _labels(prefix, groups) if prefix else root
        main = version.pop("_main")
        split = version.pop("_labels")
        press = set(folder.releases)
        translation = set(folder.subtitles)
        if prefix:
            press.update(groups.roles(prefix)[0])
        for path in main:
            press.update(labels[path].releases)
            translation.update(labels[path].subtitles)
        for path in version["_files"]:
            if Path(path).suffix.lower() in SUBTITLE_EXTENSIONS:
                translation.update(_labels(Path(path).stem, groups).subtitles)
        # A combination on the release wrapper and its encoder on the video
        # are compatible evidence. Loose subtitle credits never form a combo.
        for code in tuple(press):
            row = groups.rows.get(code)
            if row and row["kind"] == "combination":
                press.difference_update(row["release_groups"])
        group = _unique(press)
        number_list = sorted({episodes[path] for path in main if episodes[path]})
        version.update(
            press_format=split.get("press_format") or folder.press_format or
                         _unique(labels[path].press_format for path in main) or root.press_format,
            resolution=_unique(labels[path].resolution for path in main) or folder.resolution or root.resolution,
            press_group=group,
            group_candidates=sorted(press)[:6],
            translation_groups=sorted(translation)[:6],
            episode_count=len(number_list),
            episode_sample=number_list[:12],
            file_count=len(version["_files"]),
            size_bytes=sum(files[path] for path in version["_files"]),
            evidence=[name[:128] for name in [prefix or source.name, *main[:2]]],
        )
    issues = list(facts.get("issues", ()))[:10]
    if unassigned:
        issues.append({"code": "attachment-ambiguous", "blocking": True,
                       "message": "存在归属不明的附件，请根据源相对路径指定版本后重新扫描"})
    year = _YEAR.search(source.name)
    titles = list(dict.fromkeys(label.title[:160] for label in labels.values() if label.title))[:5]
    return {"title": root.title or (titles[0] if titles else ""), "title_candidates": titles,
            "year": int(year[1]) if year else None, "versions": versions,
            "file_count": len(files), "total_bytes": sum(files.values()), "issues": issues,
            "unassigned": unassigned[:10], "unassigned_count": len(unassigned),
            "groups": options, "group_total": total, "page": page, "group_page_size": _PAGE_SIZE,
            "group_registry_available": groups.available}


def _receipt_samples(path):
    """Read only category evidence from completed organizer/transfer receipts."""
    samples = set()
    complete = False
    source = None
    groups = None
    with path.open("rb") as stream:
        for line in stream:
            row = json.loads(line)
            if row["version"] != 1:
                return set()
            event = row["event"]
            if event in {"start", "execution-start"}:
                source = row["source"]
                if "release_groups" in row:
                    groups = row["release_groups"]
                    if not isinstance(groups, dict) or not all(isinstance(g, str) for g in groups.values()):
                        raise ValueError("整理收据中的版本与压制组映射无效")
            elif event in {"complete", "execution-complete"}:
                complete = True
            elif source and event in {"verified", "move-complete"}:
                if event == "verified":
                    original = Path(row["name"])
                    published = Path(row["target"])
                else:
                    original = Path(row["file"]["source"]).relative_to(row["source"])
                    # The ordinary organizer moves one release, intake moves
                    # several releases under a single work root.
                    published = Path(row["file"]["target"]).relative_to(row["target"])
                    if ((groups is None and len(published.parts) == len(original.parts))
                            or (groups is not None and published.parts and published.parts[0] not in groups)):
                        published = Path(row["target"]).name / published
                if len(published.parts) < 3:
                    continue
                release = published.parts[0]
                if groups is not None and not groups.get(release):
                    continue  # An explicit empty group overrides even a group-looking folder name.
                if (groups is not None and len(original.parts) == len(published.parts)
                        and (infer_release_metadata(original.parts[0])["press_format"]
                             or _key(original.parts[0]) == _key(groups[release]))):
                    original = Path(*original.parts[1:])
                # Learn only a direct wrapper replacement. Never propagate a
                # historical filename or an arbitrary target from a receipt.
                if len(original.parts) >= 2 and original.parts[1:] == published.parts[2:]:
                    prefix, _, label = published.parts[1].rpartition("_")
                    group = None if groups is None else groups[release]
                    samples.add((str(source), release, group, prefix, _key(original.parts[0]), label))
    return samples if complete else set()


def _group_history(press_format, press_group, originals):
    """Vote once per source package, never per file. Keep explicit rules authoritative."""
    if not press_group:
        return {}
    organizer = GenericOrganizer()
    folders = {name.split("/", 1)[0] for name in originals if "/" in name}
    unknown = {_key(folder) for folder in folders if (rule := organizer.filter_directory([folder])) and
               rule.category == "Others" and not rule.prefix_length and _key(folder) not in PUBLISHER_CONTAINERS}
    if not unknown:
        return {}
    root = feature_data_root("directory-organizer") / "history"
    if not ordinary_directory(str(root)):
        return {}
    votes = defaultdict(lambda: defaultdict(set))
    candidates = []
    for receipt in root.glob("*.jsonl"):
        try:
            stat = receipt.lstat()
        except OSError as error:
            logging.warning("整理收据状态不可用 (%s)", type(error).__name__)
            continue
        if ordinary_log_file(stat) and stat.st_size <= 1_048_576:
            candidates.append((stat.st_mtime_ns, receipt))
    for _, receipt in sorted(candidates, reverse=True)[:32]:
        try:
            samples = _receipt_samples(receipt)
        except (OSError, TypeError, KeyError, ValueError, RecursionError) as error:
            logging.warning("已排除无法读取的整理收据 (%s)", type(error).__name__)
            continue
        for source, release, group, prefix, folder, category in samples:
            if folder not in unknown or category not in organizer.category_names or category == "Others":
                continue
            if group is None:
                previous = infer_release_metadata(release)
                group, fmt = previous["press_group"], previous["press_format"]
            else:
                # A custom outer name need not include the format. The
                # normalized inner category still has the work_format prefix.
                fmt = prefix.rpartition("_")[2] if "_" in prefix else infer_release_metadata(release)["press_format"]
            if _key(group) == _key(press_group) and _key(fmt) == _key(press_format):
                votes[folder][category].add(_key(source))
    hints = {}
    for folder, choices in votes.items():
        if len(choices) == 1:
            category, packages = next(iter(choices.items()))
            if len(packages) >= 2:
                hints[folder] = (category, len(packages))
    return hints


def plan_version(source: Path, facts: dict, version: dict, *, title: str, press_format: str,
                 press_group: str, targets: dict):
    """Plan inside one release, then restore original snapshot-relative identities."""
    originals = {}
    available = {row["relative_path"] for row in facts["files"]}
    for path in version["_files"]:
        if path not in available:
            raise ValueError("版本引用了快照之外的文件")
        local = path.removeprefix(version["_prefix"])
        if local in originals:
            raise ValueError("去除发布包装目录后出现同名文件，请核对附件归属")
        originals[local] = path
    overrides = {local: relative_path(targets[path]) for local, path in originals.items() if path in targets}
    history = _group_history(press_format, press_group, originals)
    historical = {}
    if history:
        organizer = GenericOrganizer()
        prefix = organizer.release_prefix(title=title, press_format=press_format)
        for local in originals:
            folder, separator, remaining = local.partition("/")
            mapping = history.get(_key(folder))
            if separator and mapping and local not in overrides and organizer.classify_file(local).category == "Others":
                historical[local] = mapping
                overrides[local] = f"{prefix}_{mapping[0]}/{remaining}"
    plan = propose_layout(source.name, [{"relative_path": path} for path in originals],
                          overrides={"title": title, "press_format": press_format,
                                     "press_group": press_group, "targets": overrides})
    for row in plan["files"]:
        if row["source_rel"] in historical:
            category, count = historical[row["source_rel"]]
            row.update(category=category, reason=f"同组同格式的 {count} 个独立成功收据采用此分类")
        row["source_rel"] = originals[row["source_rel"]]
    for issue in plan["issues"]:
        if issue.get("path") in originals:
            issue["path"] = originals[issue["path"]]
    return plan

"""Build a single, complete mapping for the selected release and all its editions."""
from collections import Counter
from dataclasses import dataclass
import os
from pathlib import Path
import string

from work_catalog_yaml.media_groups import resolve_press_group
from work_catalog_yaml.media_groups_naming import is_music_format, is_standard_release_name, release_directory_names

from .category_rules import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS
from .release_inspection import inspect_release, plan_version
from .snapshots import digest, existing_directory, relative_path, safe_target, snapshot
from .strategies import _safe_directory_name


_MUSIC_HOLD = "音乐包仅按原名和原层级暂存于对应版本的 _CD 或 CD 目录，已存放的保持原位，暂不登记收集或创建快捷方式"
_CD_STORAGE = _MUSIC_HOLD + "。独立原包暂存请用 cd_press_path 指定已登记版本目录，press_groups 传空数组"
_MIXED_HOLD = _MUSIC_HOLD + "。请用 file_ranges 只选视频和配套资源，排除音乐包"


def _local_drives():
    import ctypes

    kernel = ctypes.windll.kernel32
    mask = kernel.GetLogicalDrives()
    for index, letter in enumerate(string.ascii_uppercase):
        drive = f"{letter}:\\"
        if mask & (1 << index) and kernel.GetDriveTypeW(drive) in (2, 3):
            yield Path(drive)


def _release_path(raw):
    if os.name != "nt" or not raw.startswith((":\\", ":/")):
        return safe_target(existing_directory(raw))
    # Only probe that literal directory on local volumes. No glob expansion,
    # recursive search or choosing the first of several matches.
    tail = relative_path(Path(raw[2:]).as_posix())
    choices = [drive / tail for drive in _local_drives() if (drive / tail).is_dir()]
    if len(choices) != 1:
        drives = "、".join(choice.drive for choice in choices)
        reason = f"多个盘存在相同目录（{drives}）" if drives else "本地盘未找到该目录"
        raise ValueError(reason + "，请指定完整路径")
    return safe_target(existing_directory(str(choices[0])))


def directory_name(value):
    name = relative_path(value)
    if "/" in name or name.casefold().startswith(".intake-"):
        raise ValueError("请指定单层的作品或版本目录名")
    return name


def _numbered_options(entries, files, *, targets=False):
    result = {}
    for entry in entries:
        number, _, value = entry.partition("=")
        if targets and "-" in number:
            first, _, last = number.partition("-")
            if (not first.isdecimal() or not last.isdecimal() or not 1 <= int(first) <= int(last) <= len(files)
                    or not value.endswith("/")):
                raise ValueError("批量目标请用 起号-止号=相对目录/，保留原文件名")
            folder = relative_path(value[:-1])
            for row in files[int(first) - 1:int(last)]:
                path = row["relative_path"]
                if path in result:
                    raise ValueError("同一文件只能指定一次")
                result[path] = folder + "/" + Path(path).name
            continue
        if not number.isdecimal() or not 1 <= int(number) <= len(files) or not value.strip():
            raise ValueError("请按扫描结果中的文件序号传入 序号=值")
        path = files[int(number) - 1]["relative_path"]
        if path in result:
            raise ValueError("同一文件只能指定一次")
        result[path] = value.strip()
    return result


def _stop_on_issues(issues):
    errors = [issue for issue in issues if issue.get("blocking", True)]
    if errors:
        first = errors[0]
        raise ValueError(f"{first['message']} {first.get('path', '')}（共 {len(errors)} 项）")


@dataclass
class ReleaseScan:
    source: Path
    category: str
    facts: dict
    analysis: dict
    completion: dict
    soundtrack: bool = False
    full_snapshot: dict | None = None

    @classmethod
    def read(cls, args, completion_store):
        source = _release_path(args["source"])
        if source == source.parent:
            raise ValueError("请选中一部作品的发布目录，不能扫描整个卷")
        completion = completion_store.get(source)
        facts = snapshot(source)
        _stop_on_issues(facts["issues"])
        extensions = {Path(row["relative_path"]).suffix.lower() for row in facts["files"]}
        soundtrack = args.get("content") == "soundtrack"
        if soundtrack:
            if extensions & VIDEO_EXTENSIONS or not extensions & (AUDIO_EXTENSIONS - {".cue"}):
                raise ValueError("原声专辑需要音频文件，不能包含正片视频")
            if args.get("assignments"):
                raise ValueError(_CD_STORAGE)
        elif not extensions & VIDEO_EXTENSIONS:
            if extensions & AUDIO_EXTENSIONS:
                raise ValueError("未找到视频文件，独立音乐包请用 content=soundtrack 扫描后整包暂存到 CD 目录")
            raise ValueError("未找到视频文件，请核对所选发布目录")
        assignments = _numbered_options(args.get("assignments", []), facts["files"])
        analysis = inspect_release(source, facts, assignments=assignments,
                                   group_query=args.get("group_query", ""), page=args.get("page", 1))
        if soundtrack:
            analysis["versions"] = []
            analysis["issues"] = [{"code": "music-deferred", "blocking": False, "message": _CD_STORAGE}]
        return cls(source, args["category"].strip(), facts, analysis, completion, soundtrack)

    def select(self, ranges):
        """Re-analyze a single work in a flat box set, retaining full snapshot proof."""
        if not ranges or self.soundtrack or self.full_snapshot is not None:
            raise ValueError("请选择视频套装中的一个非空文件范围")
        numbers = set()
        for text in ranges:
            low, sep, high = text.strip().partition("-")
            if not sep:
                high = low
            if not low.isdecimal() or not high.isdecimal() or not 1 <= int(low) <= int(high) <= len(self.facts["files"]):
                raise ValueError("请按原扫描结果填写文件序号或起号-止号")
            selected = range(int(low), int(high) + 1)
            if not numbers.isdisjoint(selected):
                raise ValueError("所选文件序号重复")
            numbers.update(selected)
        rows = [self.facts["files"][i - 1] for i in sorted(numbers)]
        if not any(Path(r["relative_path"]).suffix.lower() in VIDEO_EXTENSIONS for r in rows):
            raise ValueError("请把套装附件和对应的视频一起选择")
        subset = dict(self.facts, files=rows)
        return ReleaseScan(self.source, self.category, subset, inspect_release(self.source, subset),
                           self.completion, full_snapshot=self.facts)

    def describe(self, page):
        result = dict(self.analysis)
        versions = self.analysis["versions"]
        start = (page - 1) * 8
        result["versions"] = [{k: v for k, v in version.items() if not k.startswith("_")}
                              for version in versions[start:start + 8]]
        result.update(version_count=len(versions), version_page_size=8)
        return {**result, "category": self.category, "source": str(self.source),
                "completed": self.completion["completion_marked"], **self.file_page(page)}

    def file_page(self, page, targets=None, reasons=None):
        size = 12
        start = (page - 1) * size
        files = []
        selected = self.facts["files"][start:start + size]
        paths = {row["relative_path"] for row in selected}
        assigned = {path: version["version_id"] for version in self.analysis["versions"]
                    for path in version["_files"] if path in paths}
        for number, row in enumerate(selected, start + 1):
            path = row["relative_path"]
            item = {"number": number, "source": path, "bytes": row["size"], "version_id": assigned.get(path)}
            if targets is not None:
                item["target"] = targets[path]
                item["reason"] = reasons[path]
            files.append(item)
        return {"files": files, "file_page": page, "file_page_size": size,
                "file_count": len(self.facts["files"])}

    def layout(self, args, title, *, existing=()):
        if self.soundtrack:
            raise ValueError(_CD_STORAGE)
        if self.completion["completion_marked"]:
            raise ValueError("该目录已标记完成，请使用现有登记与快捷方式工具，保留原文件布局")
        _stop_on_issues(self.analysis["issues"])
        versions = self.analysis["versions"]
        if not 1 <= len(versions) <= 32:
            raise ValueError("请缩小选择范围，单次可整理 1 至 32 版")
        for field in ("press_groups", "press_formats", "release_names", "continuation_titles"):
            if field in args and len(args[field]) != len(versions):
                raise ValueError(f"{field} 须按识别顺序填写全部 {len(versions)} 版；已确认无组时填写 -")
        overrides = _numbered_options(args.get("file_targets", []), self.facts["files"], targets=True)
        choices = []
        for index, version in enumerate(versions):
            selected = args["press_groups"][index].strip()
            group = resolve_press_group(selected)
            if not group and selected != "-":
                raise ValueError("请选择压制组，明确未知时用单个 -")
            fmt = args["press_formats"][index] if "press_formats" in args else "auto"
            fmt = (version["press_format"] if fmt == "auto" else fmt).strip()
            if is_music_format(fmt):
                raise ValueError(_MUSIC_HOLD)
            if not fmt or len(fmt) > 80 or len(group) > 120:
                raise ValueError("请核对每版的压制格式和组名，无法识别时传入 press_formats")
            choices.append({"press_format": fmt, "press_group": group})
        names = release_directory_names(title, choices, existing=existing)
        targets, reasons, rows, used = {}, {}, [], set()
        for index, (version, choice) in enumerate(zip(versions, choices)):
            fmt, group = choice["press_format"], choice["press_group"]
            title_override = args["continuation_titles"][index] if "continuation_titles" in args else "-"
            continuation = "" if title_override == "-" else title_override.strip()
            plan = plan_version(self.source, self.facts, version, title=_safe_directory_name(title),
                                press_format=fmt, press_group=group, targets=overrides)
            # Only check after companion matching. An external episode audio track
            # becomes Disc, while album art and cue sheets stay with the music.
            held = [row["source_rel"] for row in plan["files"] if row["category"] in {"CD", "Music"}]
            if held:
                raise ValueError(f"{_MIXED_HOLD}（{held[0]} 等 {len(held)} 项）")
            _stop_on_issues(plan["issues"])
            name = args["release_names"][index] if "release_names" in args else "auto"
            if name != "auto" and (is_standard_release_name(name, title, fmt, group)
                                  or is_standard_release_name(name, title, fmt, args["press_groups"][index])):
                if name.casefold() != names[index].casefold():
                    raise ValueError("标准版本目录应使用 " + names[index] + "，请改用 auto")
            release = directory_name(names[index] if name == "auto" else name)
            if release.casefold() in used:
                raise ValueError("不同版本的目标目录重名，请按版本指定不同的 release_names")
            used.add(release.casefold())
            counts = Counter()
            for file in plan["files"]:
                original, target = file["source_rel"], relative_path(file["target_rel"])
                if original in targets:
                    raise ValueError("同一文件被分配到多个版本，请核对归属")
                targets[original] = f"{release}/{target}"
                reasons[original] = file.get("reason", "")
                counts[target.split("/")[0] if "/" in target else "."] += 1
            rows.append({"version_id": version["version_id"], "press_path": release, "press_format": fmt, "press_group": group,
                         "resolution": version["resolution"], "size_bytes": version["size_bytes"],
                         "continuation_title": continuation, "file_count": len(plan["files"]),
                         "folders": dict(counts.most_common(12))})
        if set(targets) != {f["relative_path"] for f in self.facts["files"]}:
            raise ValueError("存在遗漏或未知文件，请检查分版及附件归属")
        if len({path.casefold() for path in targets.values()}) != len(targets):
            raise ValueError("文件目标重名，请修正后重新预览")
        return rows, targets, reasons

    def transfer_id(self, work_root, targets, policy):
        binding = [str(self.source), str(work_root), self.facts["fingerprint"], targets, policy]
        if self.full_snapshot is not None:
            binding.append("selection")
        return digest(binding)[:32]

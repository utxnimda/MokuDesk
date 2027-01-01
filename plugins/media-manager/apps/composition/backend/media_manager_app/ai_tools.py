"""Public catalog operations shared by the MokuDesk bridge and local MCP."""
from __future__ import annotations

from copy import deepcopy
import re

from work_catalog_yaml.layout import application_root


WORKFLOWS = ("media-add-work", "media-add-collection", "media-intake", "media-yande-sync", "media-site-collection")


def _text(description, length=500):
    return {"type": "string", "description": description, "minLength": 1, "maxLength": length}


def _strings(description):
    return {"type": "array", "description": description, "items": {"type": "string"}, "maxItems": 32}


def _tool(name, title, description, properties, required, *, write=False):
    return {
        "contractVersion": 2, "name": name, "method": "nimda." + name.replace("_", "."),
        "title": title, "description": description, "access": "write" if write else "read",
        "readOnly": not write,
        "inputSchema": {"type": "object", "properties": properties, "required": required,
                        "additionalProperties": False},
    }


_PLAN = _text("当前会话预览返回的计划 ID", 100)
_APPLY = {"plan_id": _PLAN, "summary": _text("逐字传回预览里的变更摘要，供核对后执行", 320)}
_PAGE = {"type": "integer", "minimum": 1}
_WORK = _text("查找或建档后取得的作品标识")
_YANDE_ID = {**_PAGE, "maximum": 2_147_483_647}
_YANDE_SOURCE = {
    "pool_id": {**_YANDE_ID, "description": "yande.re 图集 Pool 编号"},
    "post_ids": {"type": "array", "description": "上传编号列表，最多 100 个",
                 "items": _YANDE_ID, "minItems": 1, "maxItems": 100},
}
_SITE_RANGE = {
    "site": {**_text("站点，默认 yande.re"), "enum": ["yande.re"]},
    "kind": {**_text("编号类型，默认 pool"), "enum": ["pool", "post"]},
    "number": {**_YANDE_ID, "description": "单个编号，详情必填"},
    "start_id": {**_YANDE_ID, "description": "起始编号，或进度视图显示起点"},
    "end_id": {**_YANDE_ID, "description": "结束编号，含此编号"},
    "decision": {**_text("意愿，分别为未决定、想收集、关注、暂缓、忽略"),
                 "enum": ["undecided", "collect", "follow", "later", "ignore"]},
}
_ASK_FIRST = "未明确指定的新增项须先列给用户确认，确认前不得写库。整理或复制指令不包含新增授权。"
_TOOLS = {
    tool["name"]: tool for tool in (
        _tool("get_workflow", "读取作品管理器技能", "归档资源目录用 media-intake，站点进度用 media-site-collection，图集补收用 media-yande-sync，单独建档或登记版本用相应技能。",
              {"workflow": {**_text("技能名"), "enum": list(WORKFLOWS)},
               "group_query": _text("按名称或简称查询原组表", 120), "page": _PAGE}, ["workflow"]),
        _tool("find_work", "查找本地作品", "按片名、别名、作品标识或已绑定的来源 ID 查找作品及已有收集。按页返回。",
              {"query": _text("片名、别名、work_key 或已绑定的来源 ID"),
               "year": {"type": "integer", "minimum": 1, "maximum": 9999},
               "page": {"type": "integer", "minimum": 1},
               "resource_page": {"type": "integer", "minimum": 1, "description": "按准确 work_key 查找时的收集版本页码"}}, ["query"]),
        _tool("preview_add_work", "预览新增作品", "先通过 get_workflow 读取 media-add-work。核对候选并返回已有作品、歧义或新增计划。",
              {"title": _text("作品名称", 240), "country": _text("国家代码", 32),
               "domain": _text("作品品类", 64), "release_type": _text("发行类型", 64),
               "start_date": _text("已知的首播日期 YYYYMMDD", 8),
               "aliases": {"type": "array", "items": {"type": "string"}, "maxItems": 24},
               "work_path": _text("已知的作品媒体根目录，可省略")}, ["title", "country", "domain", "release_type"]),
        _tool("preview_add_collection", "预览收集版本、片名或组简称", "先读 media-add-collection。默认追加收集。register_group 预检组简称，confirm_catalog 确认历史码，normalize_directory 规范版本目录，rename_work 按用户选定的片名同步单版本作品、目录和链接。",
              {"work_key": _text("查找结果中的作品标识"), "press_format": _text("发行或压制格式", 80),
               "press_path": _text("作品媒体根目录内的相对或绝对资源路径"),
               "press_group": _text("已登记组或联合组，登记新组时填拟用简称", 120),
               "continuation_title": _text("补充收集标题；主收集省略", 240),
               "work_path": _text("作品尚未登记媒体根目录时指定的根目录"),
               "operation": {**_text("预览类型，默认 add"), "enum": ["add", "register_group", "confirm_catalog", "normalize_directory", "rename_work"]},
               "new_title": _text("用户明确选择的新片名。英文与片假名转写并存时先询问，英文各词首字母大写。", 120),
               "group_name": _text("登记组的全名", 120),
               "group_kind": {**_text("组类型"), "enum": ["release", "translation", "combination"]},
               "members": _strings("联合组各成员的原表简称"),
               "incoming_group": _text("为追加同格式版本整理旧目录时，指定即将追加的组", 120)}, []),
        _tool("get_plan", "查看本次变更计划", "读取本次会话的作品、收集版本、图集补收或站点计划。",
              {"plan_id": _PLAN, "page": _PAGE}, ["plan_id"]),
        _tool("apply_work", "保存新增作品", "按已预览的作品和变更摘要保存，返回实际写入结果。",
              _APPLY, ["plan_id", "summary"], write=True),
        _tool("apply_collection", "保存收集变更", "按确认的摘要追加版本、登记简称或同步版本目录和快捷方式。",
              _APPLY, ["plan_id", "summary"], write=True),
        _tool("inspect_release", "识别资源目录与组别", "先读取 media-intake 并向用户确定分类。只读扫描单个发布目录，列出版本、文件证据和压制组候选。",
              {"source": _text("单个资源目录的绝对路径，Windows 可用 :/ 开头查找唯一匹配的本地盘"), "category": _text("用户指定的分类，如日漫、韩剧", 48),
               "group_query": _text("查组简称或全名", 120), "page": _PAGE,
               "assignments": _strings("歧义附件归属，每项为文件序号=v1 或 v2 等版本编号"),
               "content": {**_text("视频或仅供 CD 暂存的独立音乐包"), "enum": ["video", "soundtrack"]}},
              ["source", "category"]),
        _tool("lookup_source", "查询作品站点与预览资料", "按片名查站点，或指定已有作品和站点条目预览待采纳的资料。只发送检索词或条目号。",
              {"provider": {**_text("来源平台"), "enum": ["bangumi", "tmdb", "wikipedia"]},
               "query": _text("片名或明确的来源条目", 200), "offset": {"type": "integer", "minimum": 0, "maximum": 1000},
               "work_key": _WORK, "subject_id": {"type": "integer", "minimum": 1},
               "season_number": {"type": "integer", "minimum": 0},
               "episode_start": _PAGE, "episode_end": _PAGE, "fields": _strings("采用的字段名，按差异预览核对")},
              ["provider"]),
        _tool("apply_source", "保存作品来源与选定资料", "核对签名和作品版本后保存本次选择的来源字段。",
              _APPLY, ["plan_id", "summary"], write=True),
        _tool("get_work_inventory", "核对已有版本及资源盘", "显示已有资源位置、磁盘状态与推荐根目录。可按已存的相对版本路径预检快捷方式。",
              {"work_key": _WORK, "scan_id": _text("本次扫描编号", 80), "page": _PAGE,
               "press_paths": _strings("指定要核对和补建快捷方式的版本相对目录")}, ["work_key"]),
        _tool("preview_archive", "预览作品归档", "核对分版、压制组、目标盘和源目录策略。按版本顺序传组名；只在用户确认未知时传 -。修改会使旧归档预览失效。",
              {"scan_id": _text("本次扫描编号", 80), "work_key": _WORK,
               "press_groups": _strings("逐版已选压制组或联合组简称；- 表示明确留空"),
               "cd_press_path": _text("音乐原包暂存用的已登记版本目录名。传空组列表，仅允许 preview 或 keep，不建收集和链接", 240),
               "press_formats": _strings("逐版格式，auto 使用识别值"),
               "release_names": _strings("逐版自定义目录名，auto 使用标准命名"),
               "continuation_titles": _strings("逐版补充收集标题，- 表示主收集"),
               "target_root": _text("从本库候选中指定资源根"), "folder_name": _text("新作品总目录名", 200),
               "file_targets": _strings("序号=相对目标，或 起号-止号=目标子目录/ 保留原文件名。分批时用选中后的序号"),
               "file_ranges": _strings("从整包选取一部作品的文件序号，如 1-13、42，仅允许保留来源"),
               "shared_folder": _text("明确同意多个系列条目共用的作品总目录名，需指定 target_root", 200),
               "source_policy": {**_text("保留做种用 keep，允许移走用 cleanup，仅预览用 preview"), "enum": ["keep", "cleanup", "preview"]}},
              ["scan_id", "work_key", "press_groups", "source_policy"]),
        _tool("apply_archive", "归档资源或暂存音乐包", "按确认计划归档视频并登记版本。CD 暂存只复制校验，保留来源，不关联作品或创建快捷方式。",
              _APPLY, ["plan_id", "summary"], write=True),
        _tool("apply_shortcuts", "生成并核验版本快捷方式", "仅按本次预检结果补建快捷方式并检查目标。",
              _APPLY, ["plan_id", "summary"], write=True),
        _tool("cleanup_source", "清理已核验的归档源文件", "仅限用户明确选择清理的复制任务，复核目标、DB、快捷方式及原件后清理本次文件。",
              _APPLY, ["plan_id", "summary"], write=True),
        _tool("preview_album_layout", "预览图集分组目录", "按已核实的图集主标题在已登记的 Albums 根目录下预览路径。只读，不创建目录，不确认归属。",
              {"title": _text("已核实的图集主标题", 120), "folder_name": _text("需要区分重名或处理文件名特殊字符时指定单层名称", 150)}, ["title"]),
        _tool("inspect_yande_collection", "查询本地 yande.re 收集", "先读 media-yande-sync。只查本地图集及版本，按 Pool、上传编号或关键词筛选。",
              {**_YANDE_SOURCE, "query": _text("本地图集关键词", 120), "page": _PAGE,
               "page_size": {**_PAGE, "maximum": 20, "description": "每页条数，默认 10"}}, []),
        _tool("preview_yande_sync", "预览 yande.re 图集补全", "仅查询站点元数据并核对本地收集。指定 Pool、Post 列表、闭区间或 variant_of 同图参照编号，不下载图片。",
              {**_YANDE_SOURCE, "start_id": {**_YANDE_ID, "description": "起始上传编号，区间最多 100 项"},
               "variant_of": {**_YANDE_ID, "description": "已收录的参照 Post，自动查关联版本。可用 post_ids 指定候选。"},
               "end_id": {**_YANDE_ID, "description": "结束上传编号"},
               "directory": _text("用户指定的图片目录"), "album_id": _text("已有图集标识"),
               "variant_index": {"type": "integer", "minimum": 0, "maximum": 255, "description": "已有图集的版本序号，从 0 开始"},
               "title": _text("新图集标题", 120), "variant_label": _text("收集版本名", 120),
               "limit": {**_PAGE, "maximum": 100, "description": "本批最多下载或补登的图片数，默认 50"}}, []),
        _tool("apply_yande_sync", "补全 yande.re 图集收集", "仅按用户确认的计划下载缺图并登记收集，原样传回计划编号和摘要。",
              _APPLY, ["plan_id", "summary"], write=True),
        _tool("inspect_site_collection", "查询站点收集", "先读 media-site-collection。只查本地 yande.re 站点概览、资源、待处理、历史、进度或单项详情，不联网。",
              {**_SITE_RANGE,
               "view": {**_text("默认 overview"), "enum": ["overview", "resources", "pending", "history", "progress", "detail"]},
               "query": _text("按标题或编号搜索", 120),
               "state": {**_text("核对状态或筛选条件"), "enum": [
                   "registered", "unknown", "complete", "partial", "missing", "unavailable", "offline",
                   "conflict", "unregistered", "failed", "legacy_only", "variants", "updated", "unchecked", "pending",
                   "undownloaded", "unlinked_pool"]},
               "page": _PAGE, "page_size": {**_PAGE, "maximum": 50}}, []),
        _tool("preview_site_change", "预览站点收集变更", "仅 scan 联网核对 1 个 Pool 或至多 100 个 Post。不下载图片，不保存。decision 最多 100 项，标记或撤销人工核对最多 100 万项。导入只读工作区固定台账。",
              {**_SITE_RANGE,
               "action": {**_text("待预览的变更"), "enum": ["import_legacy", "decision", "scan", "mark_checked",
                                                          "reset_checked", "rebuild_index"]},
               "note": _text("仅用于 decision 的备注", 200)}, ["action"]),
        _tool("apply_site_change", "执行站点收集计划", "仅按用户确认的 site_ 计划执行站点变更，原样传回计划编号和摘要。不下载图片，不新增作品或收集版本。",
              _APPLY, ["plan_id", "summary"], write=True),
    )
}


def tool_descriptors():
    tools = deepcopy(list(_TOOLS.values()))
    for tool in tools:
        if tool["name"] in {"apply_work", "apply_collection", "apply_source", "apply_archive", "apply_yande_sync"}:
            tool["description"] += _ASK_FIRST
    return tools


def _check_text(value, field, limit):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in value)
            or ".." in re.split(r"[\\/]", value)):
        raise ValueError(f"字段 {field} 需要不含控制字符或上级路径的短文本")


def _check_integer(value, field, rule):
    if type(value) is not int or value < rule["minimum"] or ("maximum" in rule and value > rule["maximum"]):
        raise ValueError(f"字段 {field} 需要范围内的整数")


def _validate(name, args):
    if not isinstance(name, str) or name not in _TOOLS:
        raise ValueError("未知的作品管理器工具")
    schema = _TOOLS[name]["inputSchema"]
    properties = schema["properties"]
    if not isinstance(args, dict) or args.keys() - properties.keys() or set(schema["required"]) - args.keys():
        raise ValueError(f"{name} 的参数与工具清单不符")
    for key, value in args.items():
        rule = properties[key]
        if rule["type"] == "string":
            _check_text(value, key, rule["maxLength"])
            if "enum" in rule and value not in rule["enum"]:
                raise ValueError(f"字段 {key} 不在可选范围内")
        elif rule["type"] == "integer":
            _check_integer(value, key, rule)
        elif rule["type"] == "array":
            if not isinstance(value, list) or not rule.get("minItems", 0) <= len(value) <= rule["maxItems"]:
                raise ValueError(f"字段 {key} 的列表超出范围")
            for item in value:
                if rule["items"]["type"] == "integer":
                    _check_integer(item, key, rule["items"])
                else:
                    _check_text(item, key, 240)


class ToolSession:
    """One transport session owns its preview handles, using the application's catalog writer."""

    def __init__(self, settings):
        from catalog_library.ai_operations import CatalogOperations
        from site_collection.service import SiteSession
        self.settings = settings
        self.operations = CatalogOperations(settings)
        self.intake = None
        self.sources = None
        self.yande = None
        self.site = SiteSession()

    def call(self, name, arguments):
        _validate(name, arguments)
        result = self._dispatch(name, arguments)
        if result.get("new_entries") and result.get("status") in ("ready", "preview"):
            result["confirmation_instructions"] = _ASK_FIRST
        return result

    def _dispatch(self, name, arguments):
        if name == "preview_add_collection":
            operation = arguments.get("operation", "add")
            required, optional = {
                "add": ({"work_key", "press_format", "press_path"}, {"press_group", "continuation_title", "work_path"}),
                "register_group": ({"group_name", "group_kind", "press_group"}, {"members"}),
                "confirm_catalog": ({"group_name", "group_kind", "press_group"}, set()),
                "normalize_directory": ({"work_key", "press_path"}, {"incoming_group"}),
                "rename_work": ({"work_key", "new_title"}, set()),
            }[operation]
            keys = arguments.keys() - {"operation"}
            if not required <= keys <= required | optional:
                raise ValueError(f"{operation} 参数不符，必填 {', '.join(sorted(required))}")
        if name == "get_workflow":
            workflow = arguments["workflow"]
            skill = application_root() / "skills" / workflow / "SKILL.md"
            instructions = skill.read_text(encoding="utf-8")
            if "group_query" in arguments:
                from directory_organizer.release_inspection import lookup_groups
                return {"workflow": workflow, "instructions": instructions,
                        **lookup_groups(arguments["group_query"], arguments.get("page", 1))}
            if workflow in ("media-intake", "media-yande-sync", "media-site-collection"):
                return {"workflow": workflow, "instructions": instructions}
            fields = ("country", "domain", "release_type") if workflow == "media-add-work" else ("press_format", "press_group")
            from work_catalog_yaml.jp_tv.browse_settings import jp_tv_browse_merged_enum_bundle_for_api
            values, labels, _ = jp_tv_browse_merged_enum_bundle_for_api(self.settings)
            options = {key: [{"value": value[:100], "label": labels.get(key, {}).get(value, value)[:100]}
                             for value in values.get(key, ())[:32]] for key in fields}
            return {"workflow": workflow, "instructions": instructions,
                    "field_examples": options}
        plan_id = arguments.get("plan_id", "")
        if name == "preview_album_layout":
            from image_manager.layout_preview import preview
            return preview(**arguments)
        if (name in ("inspect_site_collection", "preview_site_change", "apply_site_change")
                or name == "get_plan" and plan_id.startswith("site_")):
            return self.site.call(name, arguments)
        if (name in ("inspect_yande_collection", "preview_yande_sync", "apply_yande_sync")
                or name == "get_plan" and plan_id.startswith("yande_")):
            from .yande_plans import YandeSession
            if self.yande is None:
                self.yande = YandeSession()
            return self.yande.call(name, arguments)
        if name in ("lookup_source", "apply_source") or (name == "get_plan" and plan_id.startswith("src_")):
            from catalog_library.intake_sources import SourceSession
            if self.sources is None:
                self.sources = SourceSession(self.settings)
            return self.sources.call(name, arguments)
        if (name in ("inspect_release", "get_work_inventory", "preview_archive", "apply_archive",
                     "apply_shortcuts", "cleanup_source")
                or name == "preview_add_collection" and arguments.get("operation", "add") != "add"
                or name in ("get_plan", "apply_collection") and plan_id.startswith("arc_")):
            from .intake import IntakeSession
            if self.intake is None:
                self.intake = IntakeSession(self.settings)
            return self.intake.call(name, arguments)
        return self.operations.call(name, arguments)

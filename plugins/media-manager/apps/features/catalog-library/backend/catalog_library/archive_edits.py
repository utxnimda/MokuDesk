"""Bind proposed editions to one catalog record using the existing editor."""
from copy import deepcopy
from pathlib import Path

from collection_detail import link_index
from collection_detail.catalog_edit_service import resolve_record_directory

from . import service
from .ai_operations import _collection, _key, append_collection


def selected_work(settings, key):
    for item in service._records(settings):
        if _key(item) == key:
            return item
    raise ValueError("作品已变化或不存在，请先重新查找")


def _same_version(press, row):
    return (press["press_path"].rstrip("/").casefold() == row["press_path"].casefold()
            and press["press_format"] == row["press_format"]
            and press["press_group"] == row["press_group"]
            and press["segment"] == ("continuation" if row["continuation_title"] else "main")
            and service._normal(press["continuation_title"]) == service._normal(row["continuation_title"]))


def verify_editions(settings, key, root, editions):
    item = selected_work(settings, key)
    if resolve_record_directory(item) != root:
        raise ValueError("作品目录绑定已改变，请先核对已保存的版本")
    for row in editions:
        if sum(_same_version(press, row) for press in item["press"]) != 1:
            raise ValueError("未能唯一核实已登记的版本：" + row["press_path"])


def preview_editions(settings, work, root, editions):
    record = deepcopy(work["record"])
    collection = _collection(record)
    if collection is None:
        raise ValueError("作品缺少收集结构，请先核对作品资料")
    if work["path"]:
        if resolve_record_directory(work) != root:
            raise ValueError("已有作品须沿用原来的实际目录")
    elif work["press"]:
        raise ValueError("原有版本的作品根目录未绑定，请先核实原有版本的位置")
    else:
        collection["path"] = root.as_posix()

    index_root = link_index._shortcut_root_for_work(work)
    destinations = {index_root / link_index._index_relpath_for(work, p)[0] for p in work["press"]}
    for row in editions:
        path = row["press_path"]
        if any(Path(p["press_path"]) == Path(path) for p in work["press"] if p["press_path"]):
            raise ValueError("该版本目录已经登记，请核对原收集项：" + path)
        proposed = index_root / link_index._index_relpath_for(work, row)[0]
        if proposed in destinations:
            raise ValueError(f"快捷方式重名，请核对格式、组别或索引模板：{proposed}")
        row["shortcut"] = str(proposed)
        destinations.add(proposed)
        if not append_collection(collection, path, row["press_format"], row["press_group"], row["continuation_title"]):
            raise ValueError("同一收集版本已存在：" + path)
    return validate_edit(settings, {"ref": work["ref"], "record": record})


def validate_edit(settings, edit):
    preview = service.preview_edits({"edits": [edit]}, settings=settings)
    if not preview["ok"]:
        raise ValueError(preview["issues"][0]["message"])
    return preview["edits"][0]


def save_editions(settings, edit):
    result = service.apply_edits({"edits": [edit]}, settings=settings)
    if not result["db_committed"]:
        raise ValueError("作品库写入结果尚未确定，请先检查版本和收据")
    return result

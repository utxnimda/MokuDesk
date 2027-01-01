"""Read-only, bounded projections for the UI, MCP and DSH."""
from __future__ import annotations

import json
from image_manager.library import display_name
from image_manager.yande_catalog import integer, text

from . import ledger as log

_PENDING = """decision NOT IN ('ignore','later') AND (
    state IN ('partial','missing','offline','conflict','unregistered','failed') OR
    (legacy AND NOT registered AND state='unknown' AND NOT covered(kind,number)) OR
    (decision IN ('collect','follow') AND state!='complete') OR variants>0)"""
# A legacy entry or a collection preference proves only that we know the Pool.
# "unregistered" is a separate scan outcome: files exist without a Pool link.
_POOL_FILTERS = {
    "undownloaded": ("kind='pool' AND NOT registered AND state='missing' "
                     "AND total>0 AND verified=0 AND missing=total"),
    "unlinked_pool": "kind='pool' AND NOT registered AND state='unknown'",
}
RESOURCE_SELECT = f"""SELECT *,
    ({_POOL_FILTERS['undownloaded']}) undownloaded,
    ({_POOL_FILTERS['unlinked_pool']}) unlinked_pool FROM resources"""
_FILTERS = {
    "legacy_only": "legacy AND NOT registered",
    "variants": "variants>0",
    "unchecked": "NOT covered(kind,number)",
    "pending": _PENDING,
    "updated": "added + removed + changed > 0",
}
_FIELDS = {"view", "kind", "site", "state", "decision", "query", "page", "page_size",
           "number", "numbers", "start_id", "end_id", "order"}


def validate(body, fields):
    if not isinstance(body, dict) or body.keys() - fields or body.get("site", log.SITE) != log.SITE:
        raise ValueError("请检查站点参数，目前仅支持 yande.re")
    kind = body.get("kind", "pool")
    if kind not in log.KINDS:
        raise ValueError("类型须为 pool 或 post")
    return kind


def page(body):
    return integer(body.get("page", 1), "页码"), integer(body.get("page_size", 20), "每页数量", high=50)


def _resource(idx, kind, number, row=None, *, detail=False, small=False):
    r = dict(row) if row else {}
    result = dict(kind=kind, number=number, decision=r.get("decision", "undecided"),
                  state=r.get("state", "unknown"), registered=bool(r.get("registered")),
                  legacy=bool(r.get("legacy")), checked=idx.checked(kind, number))
    if kind == "pool":
        result.update(undownloaded=bool(r.get("undownloaded")), unlinked_pool=bool(r.get("unlinked_pool")))
    if small:
        return result
    owners = idx.owners.get((kind, number), {})
    album = next(iter(owners.values())) if len(owners) == 1 else None
    cover = album.get("coverUrl") if album and kind == "pool" else ""
    if not cover and album:
        cover = f"/api/site-collection/thumbnail/{kind}/{number}"
    result.update(title=log.compact(r.get("title", ""), 96), note=r.get("note", ""),
                  reason=log.compact(r.get("reason", ""), 140), checked_at=r.get("checked_at", ""),
                  album_id=album["id"] if album else "", cover_url=cover,
                  **{k: r.get(k, 0) for k in ("total", "verified", "missing", "variants", "added", "removed", "changed")})
    if detail:
        result["albums"] = [
            dict(album_id=a["id"], title=display_name(a), variants=[
                dict(variant_index=i, label=v["label"]) for i, v in enumerate(a["variants"])])
            for a in owners.values()]
    return result


def _filter(body, kind, pending):
    parts, params = ["kind=?"], [kind]
    if pending:
        parts.append(_PENDING)
    if "state" in body:
        value = text(body["state"], "状态")
        if value in _POOL_FILTERS:
            if kind != "pool":
                raise ValueError("此筛选只适用于 Pool")
            parts.append(_POOL_FILTERS[value])
        elif value in _FILTERS:
            parts.append(_FILTERS[value])
        elif value in log.STATES:
            parts.append("state=?")
            params.append(value)
        else:
            raise ValueError("未知收集状态")
    if "decision" in body:
        if body["decision"] not in log.DECISIONS:
            raise ValueError("未知收集决定")
        parts.append("decision=?")
        params.append(body["decision"])
    if "query" in body:
        q = text(body["query"], "检索内容")
        parts.append("(instr(lower(title),lower(?)) OR instr(CAST(number AS TEXT),?) OR instr(note,?))")
        params.extend((q, q.lstrip("#"), q))
    if "numbers" in body:
        values = body["numbers"]
        if not isinstance(values, list) or not 1 <= len(values) <= 20:
            raise ValueError("请提供 1 至 20 个 Pool 编号")
        numbers = [integer(value, "Pool 编号") for value in values]
        if len(set(numbers)) != len(numbers):
            raise ValueError("Pool 编号不能重复")
        parts.append("number IN (" + ",".join("?" for _ in numbers) + ")")
        params.extend(numbers)
    start = integer(body.get("start_id", 1), "起始编号")
    end = integer(body.get("end_id", log.MAX_ID), "结束编号", low=start)
    parts.append("number BETWEEN ? AND ?")
    return " AND ".join(parts), (*params, start, end)


def inspect(idx, body):
    kind = validate(body, _FIELDS)
    view = body.get("view", "overview")
    order = body.get("order", "asc")
    if order not in ("asc", "desc") or ("order" in body and view not in ("resources", "pending")):
        raise ValueError("仅资源和待处理列表支持按编号升序或降序")
    p, size = page(body)
    offset = (p - 1) * size
    if view != "detail" and "number" in body:
        raise ValueError("仅查看详情时使用 number")
    if "numbers" in body and (view != "resources" or kind != "pool"):
        raise ValueError("仅查询 Pool 资源列表时使用 numbers")
    stats = idx.db.execute(f"""SELECT count(*) FILTER(WHERE legacy) legacy,
        count(*) FILTER(WHERE legacy AND NOT registered) legacy_only,
        count(*) FILTER(WHERE {_POOL_FILTERS['undownloaded']}) undownloaded_pools,
        count(*) FILTER(WHERE {_POOL_FILTERS['unlinked_pool']}) unlinked_pools,
        count(*) FILTER(WHERE {_PENDING}) pending,
        count(*) FILTER(WHERE added+removed+changed>0) updates,
        count(*) FILTER(WHERE state='failed') failed,
        (SELECT count(DISTINCT post_id) FROM candidate) variants FROM resources""").fetchone()
    data = dict(status="ok", site=log.SITE, view=view, kind=kind, page=p, page_size=size,
                stats={**idx.counts, **dict(stats)}, progress=idx.progress)
    if view in ("overview", "history"):
        history = idx.events[::-1]
        if view == "overview":
            history = history[:5]
        data.update(total=len(history), items=history[offset:offset+size])
    elif view == "detail":
        n = integer(body.get("number"), "资源编号")
        row = idx.db.execute(RESOURCE_SELECT + " WHERE kind=? AND number=?", (kind, n)).fetchone()
        result = _resource(idx, kind, n, row, detail=True)
        raw = idx.db.execute("SELECT items FROM fact WHERE kind=? AND number=?", (kind, n)).fetchone()
        members = json.loads(raw[0]) if raw else []
        data.update(resource=result, total=len(members), items=members[offset:offset+size])
    elif view == "progress":
        start = integer(body.get("start_id", idx.progress[kind]["first"] or 1), "起始编号")
        end = min(start + 99, log.MAX_ID)
        rows = {r["number"]: r for r in idx.db.execute(
            RESOURCE_SELECT + " WHERE kind=? AND number BETWEEN ? AND ?", (kind, start, end))}
        cells = [_resource(idx, kind, n, rows.get(n), small=True) for n in range(start, end + 1)]
        data.update(total=len(cells), page=1, page_size=len(cells), start_id=start, end_id=end, items=cells)
    elif view in ("resources", "pending"):
        where, args = _filter(body, kind, view == "pending")
        total = idx.db.execute("SELECT count(*) FROM resources WHERE " + where, args).fetchone()[0]
        sort = " DESC" if order == "desc" else " ASC"
        rows = idx.db.execute(RESOURCE_SELECT + " WHERE " + where + " ORDER BY number" + sort + " LIMIT ? OFFSET ?",
                              (*args, size, offset))
        data.update(total=total, items=[_resource(idx, kind, r["number"], r) for r in rows])
    else:
        raise ValueError("未知站点视图")
    if len(log.encode(data).encode("utf-8")) > 54000:
        raise ValueError("当前结果过大，请减少每页数量或按编号查询")
    return data

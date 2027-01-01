"""Explicit, read-only browsing of the remote Pool index with a local overlay."""
from image_manager.yande_catalog import integer
from image_manager.yande_source import POOL_DIRECTORY_SIZE, YandeSource

from . import index, ledger, query


def browse(body):
    if not isinstance(body, dict) or set(body) != {"page"}:
        raise ValueError("浏览 Pool 目录只接受页码")
    page = integer(body["page"], "目录页码", high=(ledger.MAX_ID - 1) // POOL_DIRECTORY_SIZE + 1)
    workspace = ledger.root()
    # The network queue must not hold the local index lock across a remote read.
    pools = YandeSource().pool_directory(page)
    items = []
    with index._LOCK:
        if workspace != ledger.root():
            raise ValueError("工作区已切换，请重新读取 Pool 目录")
        if pools:
            idx = index.current()
            sql = query.RESOURCE_SELECT + " WHERE kind='pool' AND number IN (" + ",".join("?" for _ in pools) + ")"
            rows = {r["number"]: r for r in idx.db.execute(sql, [p["id"] for p in pools])}
            for pool in pools:
                number = pool["id"]
                item = query._resource(idx, "pool", number, rows.get(number))
                title = ledger.compact(pool["name"].replace("_", " "), 96)
                # The current site count is not the denominator of an older verification.
                item.update(title=title or item["title"], directory_total=pool["post_count"],
                            local_record=number in rows)
                items.append(item)
    # The upstream index has no total. A short page is the only definite end.
    return dict(status="ok", site=ledger.SITE, page=page, page_size=POOL_DIRECTORY_SIZE,
                has_more=len(pools) == POOL_DIRECTORY_SIZE, items=items)

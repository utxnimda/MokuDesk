"""Serve a registered local page at reader thumbnail size. Never fetch by URL."""
from functools import lru_cache
from pathlib import Path

from starlette.responses import Response

from image_manager import reader, service as albums
from image_manager.scan import _POST
from image_manager.yande_catalog import integer
from work_catalog_yaml.api_runtime import WorkQueueBusy, WorkQueueClosed

from . import index, ledger


def _catalog_stamp():
    catalog = albums._path()
    return catalog, reader._identity(catalog.stat())


@lru_cache(maxsize=1)
def _owners(stamp):
    # bind() replaces this mapping on album changes. A page of cards shares a
    # single snapshot until a catalog replacement or workspace switch.
    with index._LOCK:
        owners = index.current().owners
        if stamp != _catalog_stamp():
            raise ValueError("图集已变更")
        return owners


@lru_cache(maxsize=12)
def _pages(root, stamp, members=None):
    # Consecutive Post cards often share one folder of hundreds of files.
    # A file edit is separately checked by reader.thumbnail at decode time.
    version = {"path": str(root)}
    if members is not None:
        version["fileNames"] = list(members)
    files = reader.list_files(version)
    posts = {}
    for path in files:
        match = _POST.search(path.name)
        if match:
            posts.setdefault(match[1].lstrip("0"), path)
    if reader._identity(reader._local_stat(root)) != stamp:
        raise ValueError("版本目录已变更")
    return files[0], posts


def _read(kind, number):
    stamp = _catalog_stamp()
    owners = _owners(stamp).get((kind, number), {})
    if len(owners) != 1:
        raise ValueError("没有唯一的本地图集")
    album = next(iter(owners.values()))
    post = str(number) if kind == "post" else None
    last_error = None
    for version in album["variants"]:
        if post and post not in version["yandePostIds"]:
            continue
        try:
            root = Path(version["path"])
            members = tuple(version["fileNames"]) if "fileNames" in version else None
            first, posts = _pages(root, reader._identity(reader._local_stat(root)), members)
            path = posts.get(post) if post else first
            if path is None:
                continue
            data = reader.thumbnail(path)
        except (OSError, ValueError) as exc:
            # Another registered version can still be online.
            last_error = exc
            continue
        if stamp != _catalog_stamp():
            raise ValueError("图集已变更")
        return data
    raise ValueError("没有可读取的本地缩略图") from last_error


async def thumbnail(request):
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
               "Cross-Origin-Resource-Policy": "same-origin", "Content-Security-Policy": "default-src 'none'; sandbox"}
    kind = request.path_params.get("kind")
    if kind not in ledger.KINDS or request.query_params:
        return Response(status_code=404, headers=headers)
    try:
        number = integer(request.path_params.get("number"), "编号")
        data = await request.app.state.api_disk_queue.run(_read, kind, number)
    except (WorkQueueBusy, WorkQueueClosed):
        return Response(status_code=503, headers={**headers, "Retry-After": "1"})
    except (ValueError, OSError, RuntimeError):
        return Response(status_code=404, headers=headers)
    headers["Content-Length"] = str(len(data))
    return Response(b"" if request.method == "HEAD" else data, media_type="image/jpeg", headers=headers)

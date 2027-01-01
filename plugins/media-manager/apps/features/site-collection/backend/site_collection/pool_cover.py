"""Transient online Pool previews, separate from local media and download jobs."""
import json

from starlette.responses import JSONResponse, Response

from image_manager.yande_catalog import integer
from image_manager.yande_source import YandeError, YandeNotFound, YandeSource
from work_catalog_yaml.api_runtime import WorkQueueBusy, WorkQueueClosed

from .ledger import _unique
from .originals import preview_opener


_LIMIT = 128
_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Resource-Policy": "same-origin", "Content-Security-Policy": "default-src 'none'; sandbox"}


def _error(status, message):
    headers = {**_HEADERS, "Retry-After": "1"} if status == 503 else _HEADERS
    return JSONResponse({"ok": False, "error": message}, status_code=status, headers=headers)


def _read(pool_id):
    return YandeSource(preview_opener_factory=preview_opener).pool_cover(pool_id)


async def pool_cover(request):
    # A cover should not create a persistent operation log for every visible card.
    # Keep the JSON input bounded and use the same network lane as pool-directory.
    if request.query_params:
        return _error(400, "Pool 封面不接受查询参数")
    if request.headers.get("content-type", "").partition(";")[0].strip().lower() != "application/json":
        return _error(415, "请使用 application/json 请求 Pool 封面")
    length = request.headers.get("content-length")
    if length is not None:
        if not length.isdecimal() or len(length) > 10:
            return _error(400, "请求长度无效")
        if int(length) > _LIMIT:
            return _error(413, "封面请求过大")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > _LIMIT:
            return _error(413, "封面请求过大")
        raw.extend(chunk)
    if length is not None and int(length) != len(raw):
        return _error(400, "请求长度与内容不符")
    try:
        body = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        if not isinstance(body, dict) or set(body) != {"pool_id"}:
            raise ValueError
        pool_id = integer(body["pool_id"], "Pool 编号")
    except ValueError:
        return _error(400, "请仅提交一个有效的 Pool 编号（正整数）")
    try:
        data = await request.app.state.api_network_queue.run(_read, pool_id)
    except (WorkQueueBusy, WorkQueueClosed) as exc:
        return _error(503, str(exc))
    except YandeNotFound:
        return _error(404, "未找到该 Pool 的预览资源")
    except (YandeError, OSError):
        return _error(502, "未能获取 yande.re 封面，请稍后重试")
    if data is None:
        return Response(status_code=204, headers=_HEADERS)
    return Response(data, media_type="image/jpeg", headers=_HEADERS)

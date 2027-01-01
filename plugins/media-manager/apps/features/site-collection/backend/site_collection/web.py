"""Per-application site endpoints. Network scans do not occupy the serial disk queue."""
from starlette.responses import JSONResponse
from starlette.routing import Route

from work_catalog_yaml.api_runtime import json_endpoint, query_endpoint
from work_catalog_yaml.common.http import RecordResponse, error_response

from .service import SiteSession
from .download_queue import DownloadQueue
from .download import DownloadProcessor
from . import pool_directory
from .pool_cover import pool_cover
from .thumbnail import thumbnail


def download_queue():
    return DownloadQueue(DownloadProcessor())


def routes(sync, downloads):
    site = SiteSession()

    @query_endpoint
    def download_status(params):
        try:
            if params:
                raise ValueError("查询下载进度不接受参数")
            return JSONResponse({"ok": True, **downloads.call({"action": "status"})},
                                headers={"Cache-Control": "no-store"})
        except (ValueError, RuntimeError, OSError) as exc:
            return error_response(str(exc), status_code=400 if isinstance(exc, ValueError) else 500,
                                  context={"stage": "站点收集", "action": "download-status"})

    def endpoint(path, invoke, *, network=False):
        @json_endpoint(network=network, max_body_bytes=8192)
        def handle(body):
            try:
                result = invoke(body)
                response = RecordResponse if path in ("inspect", "plan") else JSONResponse
                return response({"ok": True, **result}, headers={"Cache-Control": "no-store"})
            except (ValueError, RuntimeError, OSError) as exc:
                return error_response(str(exc), status_code=400 if isinstance(exc, ValueError) else 500,
                                      context={"stage": "站点收集", "action": path})
        return Route("/site-collection/" + path, endpoint=handle, methods=["POST"], name="site-" + path)

    def preview_sync(body):
        # The browser can only use existing versions; additional directories belong to the explicit MCP flow.
        keys = set(body) - {"album_id", "variant_index"}
        if (not {"album_id", "variant_index"} <= body.keys()
                or keys not in ({"pool_id"}, {"post_ids"}, {"variant_of"})
                or not isinstance(body["album_id"], str) or not body["album_id"]
                or type(body["variant_index"]) is not int):
            raise ValueError("请指定已登记的图集及版本，选择一种补收方式")
        return sync.call("preview_yande_sync", body)

    def plan(body):
        if not isinstance(body.get("plan_id"), str) or body.keys() - {"plan_id", "page"}:
            raise ValueError("请提供计划编号和页码")
        target = sync if body["plan_id"].startswith("yande_") else site
        return target.call("get_plan", body)

    def apply_sync(body):
        if set(body) != {"plan_id", "summary"} or any(not isinstance(v, str) for v in body.values()):
            raise ValueError("请确认补收计划及摘要")
        return sync.call("apply_yande_sync", body)

    return [
        Route("/site-collection/thumbnail/{kind}/{number:int}", endpoint=thumbnail, methods=["GET"], name="site-thumbnail"),
        Route("/site-collection/download-status", endpoint=download_status, methods=["GET"], name="site-download-status"),
        endpoint("download", downloads.call),
        Route("/site-collection/pool-cover", endpoint=pool_cover, methods=["POST"], name="site-pool-cover"),
        endpoint("pool-directory", pool_directory.browse, network=True),
        endpoint("inspect", lambda b: site.call("inspect_site_collection", b)),
        endpoint("preview", lambda b: site.call("preview_site_change", b), network=True),
        endpoint("apply", lambda b: site.call("apply_site_change", b)),
        endpoint("plan", plan),
        endpoint("sync-preview", preview_sync, network=True),
        endpoint("sync-apply", apply_sync, network=True),
    ]

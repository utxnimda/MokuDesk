"""Reading and cover generation are explicit operations on registered versions."""
from starlette.responses import JSONResponse, Response

from work_catalog_yaml.api_runtime import WorkQueueBusy, WorkQueueClosed, json_endpoint
from work_catalog_yaml.common.http import error_response

from . import auto_covers, library, link_index, reader, service, year_index


def _call(action, body):
    try:
        result = action(body)
        if "albums" in result:
            # List/save responses can refresh the sheet without reloading unsaved video edits.
            result = {**result, "album_rows": library.collection_rows(result["albums"])}
        return JSONResponse({"ok": True, **result}, headers={"Cache-Control": "no-store"})
    except (ValueError, OSError, RuntimeError) as exc:
        return error_response(str(exc), status_code=400 if isinstance(exc, ValueError) else 500,
                              context={"stage": "图集管理", "action": action.__name__})


@json_endpoint(max_body_bytes=1024)
def list_albums(body):
    return _call(service.list_albums, body)


@json_endpoint(max_body_bytes=2 * 1024**2)
def save(body):
    return _call(service.save, body)


@json_endpoint(max_body_bytes=1024)
def auto_cover(body):
    return _call(auto_covers.apply_cover, body)


@json_endpoint(max_body_bytes=1024)
def open_album(body):
    return _call(reader.open_album, body)


@json_endpoint(max_body_bytes=1024)
def preview_year_index(body):
    return _call(year_index.preview, body)


@json_endpoint(max_body_bytes=1024)
def generate_year_index(body):
    return _call(year_index.generate, body)


@json_endpoint(max_body_bytes=1024)
def preview_index(body):
    return _call(link_index.preview, body)


@json_endpoint(max_body_bytes=1024)
def generate_index(body):
    return _call(link_index.generate, body)


async def page(request):
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff",
               "Cross-Origin-Resource-Policy": "same-origin", "Content-Security-Policy": "default-src 'none'; sandbox"}
    try:
        data, mime = await request.app.state.api_disk_queue.run(
            reader.read_page, request.path_params["key"], request.path_params["kind"])
    except (WorkQueueBusy, WorkQueueClosed):
        return Response(status_code=503, headers={**headers, "Retry-After": "1"})
    except (ValueError, OSError, RuntimeError):
        return Response(status_code=404, headers=headers)
    headers["Content-Length"] = str(len(data))
    return Response(b"" if request.method == "HEAD" else data, media_type=mime, headers=headers)

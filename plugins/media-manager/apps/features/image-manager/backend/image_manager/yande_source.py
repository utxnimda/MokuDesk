"""Read public yande.re metadata and verify original images before publication."""
from __future__ import annotations

import hashlib
from http.client import HTTPException
import io
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from PIL import Image


_MAX_POSTS = 2000
_MAX_PAGES = 100
POOL_DIRECTORY_SIZE = 20
_BATCH = 50
_MAX_RELATED_GROUPS = 20
_RELATED_PAGE = 100
_JSON_BYTES = 8 * 1024**2
_PREVIEW_BYTES = 256 * 1024
_PREVIEW_EDGE = 512
_IMAGE_BYTES = 128 * 1024**2
_PIXELS = 80_000_000
RATING_RESTRICTION = "仅支持明确标为 safe 的图片"
_FORMATS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "gif": "GIF", "webp": "WEBP"}
_ORIGINAL = re.compile(r"https://files\.yande\.re/image/([a-f0-9]{32})/([^/\\?#]+)\.(jpg|jpeg|png|gif|webp)")
_AGENT = "MokuDesk/1.0 (https://github.com/utxnimda/MokuDesk)"


class YandeError(ValueError):
    """A source error safe to return without exposing raw URLs or server text."""


class YandeNotFound(YandeError):
    """A missing public resource is distinct from an interrupted connection."""


class _NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _valid_id(value):
    return type(value) is int and 1 <= value <= 2_147_483_647


def _id(value):
    if not _valid_id(value):
        raise YandeError("yande.re 编号须为正整数且不超过 2147483647")
    return value


def _pool_name(value):
    if not isinstance(value, str) or len(value) > 512 or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", value):
        raise YandeError("Pool 名称无效")
    return value


def _unavailable(data):
    if data.get("is_held") or data.get("is_pending"):
        return "图片仍在暂缓发布或审核中"
    if data.get("status") != "active" or data.get("unavailable"):
        return "图片状态不可用"
    if data.get("rating") != "s":
        return RATING_RESTRICTION
    return None


def _original_reference(url):
    match = None
    if isinstance(url, str) and len(url) <= 4096 and url.isascii() and url.isprintable():
        match = _ORIGINAL.fullmatch(url)
    filename = unquote(match[2]) if match else ""
    return match, filename, re.match(r"yande\.re ([0-9]+)\b", filename)


def _post(data: dict) -> dict:
    if not isinstance(data, dict):
        raise YandeError("yande.re 返回的图片记录格式错误")
    post_id = _id(data.get("id"))
    parent = data.get("parent_id")
    post = {
        "id": post_id,
        "parent_id": parent if _valid_id(parent) and parent != post_id else None,
        "has_children": data.get("has_children") is True,
    }
    for key in ("file_size", "width", "height"):
        value = data.get(key)
        post[key] = value if type(value) is int and value > 0 else 0
    for key in ("md5", "file_url", "file_ext", "rating", "status"):
        post[key] = data[key] if isinstance(data.get(key), str) else ""
    post["md5"] = post["md5"].lower()
    url = post["file_url"]
    match, filename, named_id = _original_reference(url)
    # pool/show.json can omit file_ext. Only the original URL may supply it.
    if match and not post["file_ext"]:
        post["file_ext"] = match[3]
    post["file_ext"] = post["file_ext"].lower()
    if reason := _unavailable(data):
        post["unavailable"] = reason
    elif (not match or match[1] != post["md5"] or match[3] != post["file_ext"] or " " in url
          or re.search(r"[/\\\x00-\x1f\x7f]", filename) or (named_id and named_id[1] != str(post_id))):
        post["unavailable"] = "原图地址、编号、格式或 MD5 无效"
    elif not 0 < post["file_size"] <= _IMAGE_BYTES:
        post["unavailable"] = "原图大小无效或超过 128 MiB"
    elif max(post["width"], post["height"]) > 32768 or not 0 < post["width"] * post["height"] <= _PIXELS:
        post["unavailable"] = "原图尺寸无效或超过限制"
    if "unavailable" in post:
        post["file_url"] = ""
    return post


def _preview_url(row):
    # Only the site's exact, digest-sharded JPEG path is allowed. No fallback
    # to original/sample URLs, redirects, or arbitrary URLs from the caller.
    digest = row.get("md5")
    if not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{32}", digest):
        raise YandeError("Pool 预览图片标识无效")
    # The preview path itself has no numeric ID. Cross-check the site's
    # filename hint when supplied, without ever fetching the original.
    match, _, named_id = _original_reference(row.get("file_url"))
    if (match and match[1] != digest) or (named_id and named_id[1] != str(row["id"])):
        raise YandeError("Pool 预览与图片编号不符")
    url = f"https://assets.yande.re/data/preview/{digest[:2]}/{digest[2:4]}/{digest}.jpg"
    if row["preview_url"] != url:
        raise YandeError("Pool 预览地址与站点记录不符")
    return url


def _cover_jpeg(stream, size):
    try:
        stream.seek(0)
        with Image.open(stream, formats=["JPEG"]) as image:
            if image.size != size:
                raise YandeError("Pool 预览尺寸与站点记录不符")
            image.load()
            clean = image.convert("RGB")
            clean.info.clear()
            output = io.BytesIO()
            clean.save(output, format="JPEG", quality=86)
            if output.tell() > _PREVIEW_BYTES:
                raise YandeError("Pool 预览超过大小限制")
            return output.getvalue()
    except YandeError:
        raise
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as exc:
        raise YandeError("Pool 预览无法完整解码或格式不符") from exc


def _verify_image(stream, post):
    fmt = _FORMATS[post["file_ext"]]
    size = post["width"], post["height"]
    try:
        stream.seek(0)
        with Image.open(stream, formats=[fmt]) as image:
            if image.size != size:
                raise YandeError("原图尺寸与站点记录不符")
            image.verify()
        # verify() alone does not check a truncated JPEG's pixel data.
        stream.seek(0)
        with Image.open(stream, formats=[fmt]) as image:
            for index in range(65):
                if index:
                    try:
                        image.seek(index)
                    except EOFError:
                        break
                if index >= 64 or image.width * image.height * (index + 1) > _PIXELS:
                    raise YandeError("动图帧数或解码像素总数超过限制")
                image.load()
    except YandeError:
        raise
    except (OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as exc:
        raise YandeError("原图无法完整解码或格式不符") from exc


class YandeSource:
    def __init__(self, *, progress=None, original_opener=None, original_opener_factory=None,
                 preview_opener_factory=None):
        self._opener = build_opener(_NoRedirects())
        self._original_opener = original_opener
        self._original_opener_factory = original_opener_factory
        self._preview_opener_factory = preview_opener_factory
        self._next_request = 0.0
        self._progress = progress

    def _notify(self, post, transferred):
        if self._progress is not None:
            self._progress(post, transferred)

    def _get(self, url, stream, *, post=None, preview=False, deadline=None):
        """Only originals can resume, and only within this one verified transfer."""
        if post:
            mime, limit = "image/" + _FORMATS[post["file_ext"]].lower(), post["file_size"]
        elif preview:
            mime, limit = "image/jpeg", _PREVIEW_BYTES
        else:
            mime, limit = "application/json", _JSON_BYTES
        request_headers = {"User-Agent": _AGENT, "Accept": mime, "Accept-Encoding": "identity"}
        # Resolve the workspace route once per original, including after a pause.
        # Metadata, local-only registration and previews never need that route.
        opener = self._opener
        if post:
            route = self._original_opener_factory() if self._original_opener_factory else self._original_opener
            opener = route or opener
        elif preview and self._preview_opener_factory:
            try:
                opener = self._preview_opener_factory() or opener
            except (ValueError, OSError) as exc:
                raise YandeError("无法读取 Pool 预览连接设置") from exc
        # Allow slow originals down to 3 KiB/s plus connection and retry overhead.
        # All attempts share one budget. Metadata and previews keep their short limits.
        attempts, idle = 2, 8
        if deadline is None:
            budget = min(14 * 3600, 120 + limit / (3 * 1024)) if post else 60
            deadline = time.monotonic() + budget
            attempts, idle = 3, 45 if post else 15
        digest = None
        for attempt in range(attempts):
            offset = stream.tell() if post and digest is not None else 0
            if offset == limit:
                offset = 0
            request = Request(url, headers=request_headers)
            if offset:
                request.add_header("Range", f"bytes={offset}-")
            self._notify(post, offset)
            if self._next_request >= deadline:
                raise YandeError("yande.re 读取超时")
            wait = self._next_request - time.monotonic()
            while wait > 0:
                delay = min(wait, .25) if self._progress is not None else wait
                time.sleep(delay)
                self._notify(post, offset)
                wait -= delay
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise YandeError("yande.re 读取超时")
            self._next_request = time.monotonic() + 1
            try:
                with opener.open(request, timeout=min(idle, remaining)) as response:
                    headers = response.headers
                    length = headers.get("Content-Length")
                    if response.status == 206 and offset and digest is not None:
                        if (headers.get("Content-Range") != f"bytes {offset}-{limit - 1}/{limit}"
                                or length != str(limit - offset)):
                            raise YandeError("原图续传范围或长度与请求不符")
                    elif response.status == 200:
                        if post and headers.get("Content-Range") is not None:
                            raise YandeError("原图完整响应包含异常范围")
                        # The server may ignore Range and send the entire file.
                        if offset:
                            self._notify(post, 0)
                        offset = 0
                        stream.seek(0)
                        stream.truncate()
                        digest = hashlib.md5(usedforsecurity=False)
                    else:
                        raise YandeError(f"yande.re 返回异常 HTTP {response.status}")
                    if preview and getattr(response, "url", url) != url:
                        raise YandeError("Pool 预览不允许重定向")
                    if headers.get("Content-Type", "").partition(";")[0].strip().lower() != mime:
                        raise YandeError("yande.re 响应类型与请求不符")
                    if headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise YandeError("yande.re 响应编码不受支持")
                    if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length) or not 0 < int(length) <= limit):
                        raise YandeError("yande.re 响应字节数无效或超过限制")
                    if post and length is not None and int(length) != limit - offset:
                        raise YandeError("yande.re 响应字节数不符")
                    while True:
                        chunk = response.read1(min(128 * 1024, limit + 1 - stream.tell()))
                        if time.monotonic() > deadline:
                            raise YandeError("yande.re 读取超时")
                        if not chunk:
                            break
                        if stream.tell() + len(chunk) > limit:
                            raise YandeError("yande.re 响应字节数超过限制")
                        stream.write(chunk)
                        digest.update(chunk)
                        self._notify(post, stream.tell())
                    if post and length is not None and stream.tell() < limit:
                        # read1() can report a clean EOF on a dropped connection.
                        raise HTTPException("incomplete original")
                    if (length is not None and int(length) != stream.tell() - offset) or (post and stream.tell() != limit):
                        raise YandeError("yande.re 响应字节数不符")
                    if post and digest.hexdigest() != post["md5"]:
                        raise YandeError("原图 MD5 与站点记录不符")
                    return
            except HTTPError as exc:
                exc.close()
                if exc.code == 404:
                    raise YandeNotFound("yande.re 返回 HTTP 404，未找到资源") from None
                retry = (exc.headers or {}).get("Retry-After", "")
                restart = bool(offset and exc.code == 416)
                if (attempt + 1 == attempts or (not restart and exc.code not in (408, 429, 500, 502, 503, 504))
                        or (retry and (not re.fullmatch(r"[0-9]{1,2}", retry) or int(retry) > 10))):
                    raise YandeError(f"yande.re 返回 HTTP {exc.code}，请稍后重试") from None
                if restart:
                    digest = None
                self._next_request = time.monotonic() + max(2 ** attempt, int(retry or 0))
            except (URLError, TimeoutError, ConnectionError, HTTPException):
                if attempt + 1 == attempts:
                    if preview:
                        raise YandeError("无法连接 assets.yande.re，请检查预览网络后重试") from None
                    raise YandeError("无法连接 yande.re，请检查网络后重试") from None
                self._next_request = time.monotonic() + 2 ** attempt

    def _json(self, endpoint, *, _deadline=None, **params):
        stream = io.BytesIO()
        options = {} if _deadline is None else {"deadline": _deadline}
        self._get(f"https://yande.re/{endpoint}.json?{urlencode(params)}", stream, **options)
        try:
            return json.loads(stream.getvalue().decode("utf-8"))
        except (ValueError, RecursionError) as exc:
            raise YandeError("yande.re 未返回有效 JSON") from exc

    def posts(self, ids: list[int]) -> dict[int, dict]:
        if len(ids) > _MAX_POSTS:
            raise YandeError(f"每批最多查询 {_MAX_POSTS} 个上传编号")
        unique = list(dict.fromkeys(_id(value) for value in ids))
        result = {}
        for offset in range(0, len(unique), _BATCH):
            batch = unique[offset:offset + _BATCH]
            rows = self._json("post", tags="id:" + ",".join(map(str, batch)), limit=len(batch))
            if not isinstance(rows, list) or len(rows) > len(batch):
                raise YandeError("yande.re 编号查询响应格式或数量错误")
            for row in rows:
                post = _post(row)
                if post["id"] not in batch or post["id"] in result:
                    raise YandeError("yande.re 查询返回重复或未请求的编号")
                result[post["id"]] = post
        return {i: result[i] for i in unique if i in result}

    def post(self, post_id: int) -> dict | None:
        return self.posts([post_id]).get(post_id)

    def related(self, posts: list[dict]) -> list[dict]:
        """Return one-hop family candidates from source posts. Never expand a returned row."""
        if len(posts) > _MAX_POSTS:
            raise YandeError(f"每批最多核对 {_MAX_POSTS} 个原始编号")
        originals, groups = {}, {}
        for row in posts:
            post = _post(row)
            number, parent = post["id"], post["parent_id"]
            if number in originals and originals[number] != parent:
                raise YandeError("同一上传编号的父帖不一致，请重新预览")
            originals[number] = parent
            if parent is not None:
                groups.setdefault(parent, number)
            if post["has_children"]:
                groups[number] = number
        if len(groups) > _MAX_RELATED_GROUPS:
            raise YandeError(f"关联查询每批最多 {_MAX_RELATED_GROUPS} 组父帖，请缩小编号范围")

        candidates = {}
        # parent:N includes N itself and its direct children. The site only
        # honors one parent per search, even when multiple IDs are supplied.
        for group, anchor in groups.items():
            seen = set()
            for page in range(1, _MAX_PAGES + 1):
                rows = self._json("post", tags=f"rating:safe parent:{group}", limit=_RELATED_PAGE, page=page)
                if not isinstance(rows, list) or len(rows) > _RELATED_PAGE:
                    raise YandeError("yande.re 关联查询响应格式或数量错误")
                for row in rows:
                    post = _post(row)
                    number, parent = post["id"], post["parent_id"]
                    if number != group and parent != group:
                        raise YandeError("yande.re 返回了与指定父帖无关的上传编号")
                    if number in seen:
                        raise YandeError("yande.re 关联分页编号重复，请重新预览")
                    seen.add(number)
                    if number in originals:
                        if parent != originals[number]:
                            raise YandeError("原始编号的父帖发生变化，请重新预览")
                        continue
                    if number in candidates:
                        if candidates[number][1] != post:
                            raise YandeError("关联编号的元数据发生变化，请重新预览")
                        continue
                    if len(candidates) >= _MAX_POSTS:
                        raise YandeError(f"关联候选超过 {_MAX_POSTS} 张，请缩小编号范围")
                    candidates[number] = (group if group in originals else anchor, post)
                if len(rows) < _RELATED_PAGE:
                    break
            else:
                raise YandeError("关联查询超过页数限制，请缩小编号范围")
        return [dict(post, related_to=anchor) for anchor, post in candidates.values()]

    def pool_directory(self, page: int) -> list[dict]:
        """Read a single Moebooru index page without requesting any Pool members."""
        rows = self._json("pool", page=_id(page), order="id")
        if not isinstance(rows, list) or len(rows) > POOL_DIRECTORY_SIZE:
            raise YandeError("yande.re Pool 目录格式或每页数量错误")
        result = []
        for row in rows:
            if not isinstance(row, dict):
                raise YandeError("yande.re Pool 目录项格式错误")
            number = _id(row.get("id"))
            if result and result[-1]["id"] <= number:
                raise YandeError("yande.re Pool 目录编号重复或顺序异常，请重新读取")
            count = row.get("post_count")
            if type(count) is not int or not 0 <= count <= 2_147_483_647:
                raise YandeError("yande.re Pool 目录图片数量无效")
            result.append(dict(id=number, name=_pool_name(row.get("name")), post_count=count))
        return result

    def pool_cover(self, pool_id: int) -> bytes | None:
        """Fetch only the first safe thumbnail on page one, in Pool order."""
        pool_id = _id(pool_id)
        # Share a single short budget between the metadata and JPEG requests.
        deadline = time.monotonic() + 22
        data = self._json("pool/show", id=pool_id, page=1, _deadline=deadline)
        if not isinstance(data, dict) or _id(data.get("id")) != pool_id:
            raise YandeError("yande.re Pool 预览编号不符")
        rows, count = data.get("posts"), data.get("post_count")
        if (not isinstance(rows, list) or type(count) is not int
                or not len(rows) <= count <= 2_147_483_647 or len(rows) > _MAX_POSTS):
            raise YandeError("yande.re Pool 预览列表错误")
        if data.get("is_public", True) is not True:
            return None
        seen = set()
        for row in rows:
            if not isinstance(row, dict) or _id(row.get("pool_id", pool_id)) != pool_id:
                raise YandeError("Pool 预览记录无效")
            post_id = _id(row.get("id"))
            if post_id in seen:
                raise YandeError("Pool 预览图片编号重复")
            seen.add(post_id)
        for row in rows:
            if _unavailable(row) or not row.get("preview_url"):
                continue
            url = _preview_url(row)
            # preview_width/height are CSS sizes. The JPEG can be twice as large.
            size = row.get("actual_preview_width"), row.get("actual_preview_height")
            if not all(type(n) is int and 0 < n <= _PREVIEW_EDGE for n in size):
                raise YandeError("Pool 预览尺寸无效或超过限制")
            stream = io.BytesIO()
            self._get(url, stream, preview=True, deadline=deadline)
            return _cover_jpeg(stream, size)
        return None

    def pool(self, pool_id: int) -> dict:
        pool_id = _id(pool_id)
        seen = set()
        posts = []
        initial = None
        for page in range(1, _MAX_PAGES + 1):
            data = self._json("pool/show", id=pool_id, page=page)
            if not isinstance(data, dict) or _id(data.get("id")) != pool_id or not isinstance(data.get("posts"), list):
                raise YandeError("yande.re Pool 返回编号或列表错误")
            count = data.get("post_count")
            name = _pool_name(data.get("name"))
            if type(count) is not int or not 0 <= count <= _MAX_POSTS:
                raise YandeError(f"Pool 总数无效或超过 {_MAX_POSTS} 张")
            version = (name, count, data.get("updated_at"))
            if initial is None:
                initial = version
            elif initial != version:
                raise YandeError("Pool 在读取期间发生变化，请重新预览")
            for row in data["posts"]:
                post = _post(row)
                if post["id"] in seen or len(posts) >= count:
                    raise YandeError("Pool 分页编号重复或超过声明总数")
                seen.add(post["id"])
                posts.append(post)
            if len(posts) == count:
                return {"id": pool_id, "name": name, "posts": posts}
            if not data["posts"]:
                break
        raise YandeError("Pool 分页不完整或超过页数限制")

    def download(self, post: dict, dest: Path) -> None:
        post = _post(post)
        if "unavailable" in post:
            raise YandeError(post["unavailable"])
        if not dest.is_absolute():
            raise YandeError("原图下载需要绝对目标路径")
        if os.path.lexists(dest):
            raise FileExistsError(dest)
        stream = tempfile.NamedTemporaryFile(dir=dest.parent, suffix=".part", delete=False)
        temp = Path(stream.name)
        try:
            with stream:
                self._get(post["file_url"], stream, post=post)
                _verify_image(stream, post)
            # Both operations fail if the target appeared while downloading.
            if os.name == "nt":
                temp.rename(dest)
            else:
                os.link(temp, dest)
        finally:
            temp.unlink(missing_ok=True)

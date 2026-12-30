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
_BATCH = 50
_MAX_RELATED_GROUPS = 20
_RELATED_PAGE = 100
_JSON_BYTES = 8 * 1024**2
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
    match = _ORIGINAL.fullmatch(url) if len(url) <= 4096 and url.isascii() and url.isprintable() else None
    # pool/show.json can omit file_ext. Only the original URL may supply it.
    if match and not post["file_ext"]:
        post["file_ext"] = match[3]
    post["file_ext"] = post["file_ext"].lower()
    filename = unquote(match[2]) if match else ""
    named_id = re.match(r"yande\.re ([0-9]+)\b", filename)
    if data.get("is_held") or data.get("is_pending"):
        post["unavailable"] = "图片仍在暂缓发布或审核中"
    elif post["status"] != "active" or data.get("unavailable"):
        post["unavailable"] = "图片状态不可用"
    elif post["rating"] != "s":
        post["unavailable"] = RATING_RESTRICTION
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
    def __init__(self, *, progress=None, original_opener=None):
        self._opener = build_opener(_NoRedirects())
        self._original_opener = original_opener
        self._next_request = 0.0
        self._progress = progress

    def _notify(self, post, transferred):
        if self._progress is not None:
            self._progress(post, transferred)

    def _get(self, url, stream, *, post=None):
        """Retry only idempotent reads. Reset the sink after any partial response."""
        mime = "image/" + _FORMATS[post["file_ext"]].lower() if post else "application/json"
        limit = post["file_size"] if post else _JSON_BYTES
        request = Request(url, headers={"User-Agent": _AGENT, "Accept": mime, "Accept-Encoding": "identity"})
        # Larger lossless scans can still be making progress after two minutes.
        # Keep a short idle timeout and a bounded total transfer budget.
        budget = max(120, min(600, limit / (192 * 1024))) if post else 60
        deadline = time.monotonic() + budget
        for attempt in range(3):
            self._notify(post, 0)
            wait = self._next_request - time.monotonic()
            while wait > 0:
                delay = min(wait, .25) if self._progress is not None else wait
                time.sleep(delay)
                self._notify(post, 0)
                wait -= delay
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise YandeError("yande.re 读取超时")
            self._next_request = time.monotonic() + 1
            stream.seek(0)
            stream.truncate()
            try:
                opener = self._original_opener if post and self._original_opener else self._opener
                with opener.open(request, timeout=min(15, remaining)) as response:
                    if response.status != 200:
                        raise YandeError(f"yande.re 返回异常 HTTP {response.status}")
                    headers = response.headers
                    if headers.get("Content-Type", "").partition(";")[0].strip().lower() != mime:
                        raise YandeError("yande.re 响应类型与请求不符")
                    if headers.get("Content-Encoding", "identity").lower() != "identity":
                        raise YandeError("yande.re 响应编码不受支持")
                    length = headers.get("Content-Length")
                    if length is not None and (not re.fullmatch(r"[0-9]{1,10}", length) or not 0 < int(length) <= limit):
                        raise YandeError("yande.re 响应字节数无效或超过限制")
                    digest = hashlib.md5(usedforsecurity=False)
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
                    if (length is not None and int(length) != stream.tell()) or (post and stream.tell() != limit):
                        raise YandeError("yande.re 响应字节数不符")
                    if post and digest.hexdigest() != post["md5"]:
                        raise YandeError("原图 MD5 与站点记录不符")
                    return
            except HTTPError as exc:
                exc.close()
                if exc.code == 404:
                    raise YandeNotFound("yande.re 返回 HTTP 404，未找到资源") from None
                retry = (exc.headers or {}).get("Retry-After", "")
                if (attempt == 2 or exc.code not in (408, 429, 500, 502, 503, 504)
                        or (retry and (not re.fullmatch(r"[0-9]{1,2}", retry) or int(retry) > 10))):
                    raise YandeError(f"yande.re 返回 HTTP {exc.code}，请稍后重试") from None
                self._next_request = time.monotonic() + max(2 ** attempt, int(retry or 0))
            except (URLError, TimeoutError, ConnectionError, HTTPException):
                if attempt == 2:
                    raise YandeError("无法连接 yande.re，请检查网络后重试") from None
                self._next_request = time.monotonic() + 2 ** attempt

    def _json(self, endpoint, **params):
        stream = io.BytesIO()
        self._get(f"https://yande.re/{endpoint}.json?{urlencode(params)}", stream)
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
            name = data.get("name")
            if type(count) is not int or not 0 <= count <= _MAX_POSTS:
                raise YandeError(f"Pool 总数无效或超过 {_MAX_POSTS} 张")
            if not isinstance(name, str) or len(name) > 512 or re.search(r"[\x00-\x1f\x7f\ud800-\udfff]", name):
                raise YandeError("Pool 名称无效")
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

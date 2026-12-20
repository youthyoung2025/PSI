# Modified in PSI 2.8.0-local (2026-12-16). See CHANGELOG.md.
"""Bounded per-process cache for JXC's bundled browser files only.

This middleware replaces GZipMiddleware in its existing position. Request IDs,
access checks and client-facing Cache-Control remain in the outer middleware.
Neither ASGI responses nor request keys, cookies or query strings are cached.
"""
from collections import OrderedDict
from email.utils import parsedate
import gzip
import hashlib
import os
from pathlib import Path
import re
import stat
from threading import Lock

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers
from starlette.middleware.gzip import GZipMiddleware
from starlette.responses import FileResponse, Response


# Intentionally not a directory crawl. Unlisted files use the original app.
_BUNDLED = {
    "/static/" + name: name for name in """
    amounts.js forms.js forms.css workspace.css workspace.js theme.css desktop280.css desktop280.js
    vue_bom_pages.js vue_crud.js vue_invoice.js vue_menu.js vue_page_shell.js
    vue_settings.js vue_users.js vue_warehouse.js
    vendor/element-plus.css vendor/element-plus.full.min.js vendor/element-plus-icons.iife.min.js
    vendor/vue.global.prod.js mobile/app.js mobile/business.js mobile/app.css
    index.html mobile/index.html
    """.split()
}
_BUNDLED.update({"/": "index.html", "/m": "mobile/index.html"})
_DIST = re.compile(r"/static/dist/app\.[0-9a-f]{8}\.js")


def _encoding(headers):
    """Honor explicit refusals, including 'gzip;q=0, *;q=1'."""
    quality = {}
    for line in headers.getlist("accept-encoding"):
        for item in line.lower().split(","):
            name, *options = item.split(";")
            value = 1.0
            for opt in options:
                key, _, raw = opt.partition("=")
                if key.strip() == "q":
                    try:
                        value = float(raw)
                    except ValueError:
                        value = 0
            quality[name.strip()] = value if 0 <= value <= 1 else 0
    gz = quality.get("gzip", quality.get("*", 0))
    identity = quality.get("identity", 0 if quality.get("*") == 0 else 1)
    return gz > 0 and gz >= quality.get("identity", 0), identity > 0


def _unchanged(request, response):
    tags = request.get("if-none-match")
    if tags is not None:
        return any(tag.strip().removeprefix("W/") in ("*", response["etag"]) for tag in tags.split(","))
    if "if-modified-since" in request:
        since = parsedate(request["if-modified-since"])
        return since is not None and parsedate(response["last-modified"]) <= since
    return False


def _signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


class AssetCacheMiddleware:
    def __init__(self, app, directory, minimum_size=1400, compresslevel=4, max_bytes=None):
        self.app = app
        self.fallback = GZipMiddleware(app, minimum_size=minimum_size, compresslevel=compresslevel)
        self.root = Path(directory).resolve()
        self.minimum_size = minimum_size
        self.level = compresslevel
        if max_bytes is None:
            try:
                megabytes = int(os.environ.get("JXC_ASSET_CACHE_MB", "4"))
            except ValueError:
                megabytes = 4
            max_bytes = max(0, min(32, megabytes)) * 1024**2
        self.limit = max_bytes
        self._items = OrderedDict()
        self._used = 0
        self._guard = Lock()
        # Same-file misses share the work. Unrelated cold loads can run concurrently.
        self._locks = {key: Lock() for key in (*_BUNDLED.values(), "dist")}

    def _load(self, name, use_gzip, require_gzip):
        path = self.root / name
        with self._locks.get(name, self._locks["dist"]):
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > min(2 * 1024**2, self.limit):
                return None
            encode = use_gzip and (require_gzip or info.st_size >= self.minimum_size)
            key = (name, encode)
            signature = _signature(info)
            with self._guard:
                hit = self._items.get(key)
                if hit and hit[0] == signature:
                    self._items.move_to_end(key)
                    return hit[1], hit[2], info
            if path.resolve(strict=True) != path:
                return None
            with path.open("rb") as stream:
                data = stream.read(info.st_size + 1)
                opened = _signature(os.fstat(stream.fileno()))
                # On Windows handle and path APIs can report different ctime values.
                # Verify identity, size and mtime on the handle and the full path signature twice.
                same = (opened[:-1] == signature[:-1] and _signature(path.lstat()) == signature
                        if os.name == "nt" else opened == signature)
                if len(data) != info.st_size or not same:
                    return None
            headers = dict(FileResponse(path, stat_result=info).headers)
            headers["vary"] = "Accept-Encoding"
            if encode:
                data = gzip.compress(data, compresslevel=self.level, mtime=0)
                headers["content-encoding"] = "gzip"
            headers["content-length"] = str(len(data))
            headers["etag"] = '"' + hashlib.sha256(data).hexdigest() + '"'
            with self._guard:
                old = self._items.pop(key, None)
                if old:
                    self._used -= len(old[1])
                if len(data) <= self.limit:
                    while self._items and (self._used + len(data) > self.limit or len(self._items) >= 64):
                        self._used -= len(self._items.popitem(last=False)[1][1])
                    self._items[key] = (signature, data, headers)
                    self._used += len(data)
            return data, headers, info

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        name = _BUNDLED.get(path)
        if not name and _DIST.fullmatch(path):
            name = path[len("/static/"):]
        if not name or scope["method"] not in ("GET", "HEAD"):
            # Starlette's substring matching alone also accepts "gzip;q=0".
            for key, value in scope["headers"]:
                if key == b"accept-encoding" and b";" in value and not _encoding(Headers(scope=scope))[0]:
                    return await self.app(scope, receive, send)
            return await self.fallback(scope, receive, send)
        headers = Headers(scope=scope)
        use_gzip, identity = _encoding(headers)
        if not use_gzip and not identity:
            return await Response(status_code=406, headers={"Vary": "Accept-Encoding"})(scope, receive, send)
        # Byte ranges refer to the original file. Let Starlette validate and stream them.
        ranged = "range" in headers and identity
        use_gzip = use_gzip and not ranged
        try:
            cached = await run_in_threadpool(self._load, name, use_gzip, not identity) if self.limit else None
        except (OSError, RuntimeError):
            cached = None
        if cached is None:
            fallback = self.fallback if use_gzip else self.app
            return await fallback(scope, receive, send)
        data, fields, info = cached
        if _unchanged(headers, fields):
            response = Response(status_code=304, headers={k: fields[k] for k in ("etag", "last-modified", "vary")})
        elif ranged:
            response = FileResponse(self.root / name, stat_result=info, headers=fields)
        else:
            response = Response(b"" if scope["method"] == "HEAD" else data, headers=fields)
        await response(scope, receive, send)

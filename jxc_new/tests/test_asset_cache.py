"""Exercise the cache without database access and with only synthetic, bundled paths."""
import asyncio
from pathlib import Path
import sys
from unittest.mock import Mock

import httpx
import pytest
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient


@pytest.fixture
def assets(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    import asset_cache
    for name in ("index.html", "mobile/index.html", "mobile/app.js", "dist/app.1a2b3c4d.js", "forms.css"):
        file = tmp_path / name
        file.parent.mkdir(exist_ok=True)
        file.write_bytes((name.encode() + b" ") * 512)

    async def original(scope, receive, send):
        return await PlainTextResponse("fallback " + scope["query_string"].decode())(scope, receive, send)

    app = asset_cache.AssetCacheMiddleware(original, directory=tmp_path)
    return app, TestClient(app), tmp_path


@pytest.mark.parametrize("route", ["/", "/m", "/static/mobile/app.js", "/static/forms.css", "/static/dist/app.1a2b3c4d.js"])
def test_compression_head_range_and_validation(assets, route):
    _, client, _ = assets
    gz = {"Accept-Encoding": "gzip"}
    full = client.get(route, headers=gz)
    assert full.status_code == 200 and full.headers["content-encoding"] == "gzip"
    assert full.headers["vary"] == "Accept-Encoding" and full.headers["accept-ranges"] == "bytes"
    head = client.head(route, headers=gz)
    assert not head.content and head.headers == full.headers
    tag = full.headers["etag"]
    for validator in ("*", tag, '"other", W/' + tag):
        res = client.get(route, headers={**gz, "If-None-Match": validator})
        assert res.status_code == 304 and not res.content and res.headers["etag"] == tag
    assert client.get(route, headers={**gz, "If-Modified-Since": full.headers["last-modified"]}).status_code == 304
    identity = client.get(route, headers={"Accept-Encoding": "gzip;q=0, *;q=1", "If-None-Match": tag})
    assert identity.content == full.content and identity.headers["etag"] != tag
    assert "content-encoding" not in identity.headers
    assert client.get(route, headers={"Accept-Encoding": "identity;q=0, gzip;q=0"}).status_code == 406
    partial = client.get(route, headers={**gz, "Range": "bytes=2-8", "If-Range": identity.headers["etag"]})
    assert partial.status_code == 206 and partial.content == full.content[2:9]
    assert "content-encoding" not in partial.headers
    assert client.get(route, headers={**gz, "Range": "bytes=999999-"}).status_code == 416
    assert client.get(route, headers={**gz, "Range": "bytes=2-8", "If-Range": '"old"'}).status_code == 200


def test_limits_invalidation_and_fallback(assets):
    app, client, root = assets
    hdr = {"Accept-Encoding": "identity"}
    app.limit = 7000
    first = client.get("/", headers=hdr)
    assert first.content.startswith(b"index")
    client.get("/static/forms.css", headers=hdr)
    assert app._used <= app.limit and len(app._items) == 1
    path = root / "forms.css"
    old = client.get("/static/forms.css", headers=hdr)
    replacement = root / "updated.css"
    replacement.write_bytes(b"Z" * len(old.content))
    replacement.replace(path)
    changed = client.get("/static/forms.css", headers={**hdr, "If-None-Match": old.headers["etag"]})
    assert changed.content.startswith(b"Z") and changed.headers["etag"] != old.headers["etag"]
    path.unlink()
    assert client.get("/static/forms.css").text == "fallback "
    for path in ("/api/products", "/static/uploads/file.js", "/static/test.css"):
        for value in ("one", "two"):
            assert client.get(path + "?id=" + value).text == "fallback id=" + value
    assert client.post("/").text == "fallback "
    app.limit = 0
    assert client.get("/").text == "fallback "


def test_single_build_under_concurrent_requests(assets, monkeypatch):
    app, _, _ = assets
    module = sys.modules["asset_cache"]
    compress = Mock(wraps=module.gzip.compress)
    monkeypatch.setattr(module.gzip, "compress", compress)

    async def run():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local") as client:
            return await asyncio.gather(*(client.get("/static/forms.css?v=" + str(i)) for i in range(16)))

    responses = asyncio.run(run())
    assert all(r.content.startswith(b"forms.css") for r in responses)
    assert compress.call_count == 1 and len(app._items) == 1

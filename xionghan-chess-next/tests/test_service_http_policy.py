"""HTTP 层防护守卫：安全响应头、API 禁缓存、静态长缓存、GZip 与请求体上限。"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from starlette.responses import JSONResponse  # noqa: E402

from xionghan_chess import __version__  # noqa: E402
from xionghan_chess.service.app import app  # noqa: E402
from xionghan_chess.service.http_policy import (  # noqa: E402
    MAX_REQUEST_BYTES,
    BodySizeLimitMiddleware,
    cache_control_for,
)


def test_middleware_wiring_and_order() -> None:
    names = [item.cls.__name__ for item in app.user_middleware]
    assert names == [
        "SecurityHeadersMiddleware",
        "BodySizeLimitMiddleware",
        "GZipMiddleware",
        "RateLimitMiddleware",
    ]


def test_api_health_has_security_headers_and_no_store() -> None:
    with TestClient(app) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "camera=()" in response.headers["permissions-policy"]
    assert response.headers["cache-control"] == "no-store"


def test_html_no_cache_and_versioned_asset_immutable() -> None:
    with TestClient(app) as client:
        html = client.get("/")
        asset = client.get(f"/js/app.js?v={__version__}")
        legacy_asset = client.get("/js/app.js")
    assert html.status_code == 200
    assert html.headers["cache-control"] == "no-cache"
    assert html.headers["x-content-type-options"] == "nosniff"
    assert asset.status_code == 200
    assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
    assert legacy_asset.status_code == 200
    assert "cache-control" not in legacy_asset.headers


def test_cache_control_matrix() -> None:
    assert cache_control_for({"type": "http", "path": "/api/rooms", "query_string": b""}) == b"no-store"
    assert cache_control_for({"type": "http", "path": "/api", "query_string": b""}) == b"no-store"
    assert cache_control_for({"type": "http", "path": "/", "query_string": b""}) == b"no-cache"
    assert cache_control_for({"type": "http", "path": "/record.html", "query_string": b""}) == b"no-cache"
    assert (
        cache_control_for({"type": "http", "path": "/js/app.js", "query_string": f"v={__version__}".encode()})
        == b"public, max-age=31536000, immutable"
    )
    assert cache_control_for({"type": "http", "path": "/js/app.js", "query_string": b"foo=1"}) is None
    assert cache_control_for({"type": "http", "path": "/js/app.js", "query_string": b"v="}) is None


def test_large_json_is_gzipped_and_small_response_is_not() -> None:
    with TestClient(app) as client:
        big = client.get("/api/profiles", headers={"Accept-Encoding": "gzip"})
        small = client.get("/api/health", headers={"Accept-Encoding": "gzip"})
    assert big.status_code == 200
    assert big.headers.get("content-encoding") == "gzip"
    assert isinstance(big.json(), list) and big.json()
    assert small.status_code == 200
    assert "content-encoding" not in small.headers


def test_oversized_request_is_rejected_before_parsing() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/rooms",
            content=b"x" * (MAX_REQUEST_BYTES + 1),
            headers={"content-type": "application/json"},
        )
    assert response.status_code == 413
    assert response.json() == {"detail": "请求体过大"}
    assert response.headers["x-content-type-options"] == "nosniff"


def test_body_limit_middleware_unit() -> None:
    inner_calls: list[dict[str, Any]] = []

    async def inner(scope: Any, receive: Any, send: Any) -> None:
        inner_calls.append(scope)
        await JSONResponse({"ok": True})(scope, receive, send)

    async def run(content_length: bytes) -> list[dict[str, Any]]:
        middleware = BodySizeLimitMiddleware(inner, max_bytes=16)
        messages: list[dict[str, Any]] = []

        async def receive() -> dict[str, Any]:
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message: dict[str, Any]) -> None:
            messages.append(message)

        scope = {
            "type": "http",
            "method": "POST",
            "path": "/api/rooms",
            "headers": [(b"content-length", content_length)],
        }
        await middleware(scope, receive, send)
        return messages

    rejected = asyncio.run(run(b"17"))
    assert rejected[0]["status"] == 413
    assert inner_calls == []

    accepted = asyncio.run(run(b"16"))
    assert accepted[0]["status"] == 200
    assert len(inner_calls) == 1

    invalid = asyncio.run(run(b"not-a-number"))
    assert invalid[0]["status"] == 200
    assert len(inner_calls) == 2

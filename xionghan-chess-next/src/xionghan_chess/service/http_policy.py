"""HTTP 层基础防护：安全响应头、缓存策略与请求体大小上限。

为什么放在独立模块
------------------
`app.py` 已经承载路由与业务装配；这三条策略都是**与具体端点无关**的横切规则，
集中在这里便于单测，并且全部写成**纯 ASGI 中间件**（与 `ratelimit.py` 同款）：
不包响应流、不额外起 task。

缓存策略为什么是这三档
----------------------
* `/api`（含 `/api/...`）→ ``no-store``：对局快照、云备份、账户接口是动态/私有数据，
  既不该被浏览器启发式缓存，也不该被任何共享代理缓存。之前没有这个头，
  Service Worker 的 cache-first 才会把接口旧响应「钉死」（前端同轮修复）。
* `/` 与 ``.html`` → ``no-cache``：入口 HTML 必须每次重新验证，才能及时拿到新的
  ``?v=`` 资源版本号；否则发布后用户仍加载旧脚本。
* 带 ``v=`` 查询参数的静态资源 → ``public, max-age=31536000, immutable``：入口里的
  ``app.css?v=2.4.0`` / ``app.js?v=2.4.0`` 已由版本号做 cache-busting，可安全长缓存。
  未带版本参数的静态文件不强行加长缓存，交给 StaticFiles 的 ETag/Last-Modified。

请求体上限为什么是 8 MiB
-------------------------
WebSocket 帧已有 64 KB 上限，但 HTTP JSON 没有。正常云备份里用户自定义背景以
~1.9 MB data URL 随偏好同步（`webapp/js/ui/app.js` 的 `handleBackgroundFile`），
2 MiB 会误伤，8 MiB 留足余量又能挡住匿名超大请求体。这里只预检 ``Content-Length``：
浏览器 `fetch` 的 JSON 请求都会带该头；分块传输的流式超限在业务解析前仍受
ASGI server 自身限制，不在此处做逐块缓冲（避免把正常上传读两遍）。
"""

from __future__ import annotations

from urllib.parse import parse_qs

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

#: HTTP 请求体上限（8 MiB）。理由见模块 docstring。
MAX_REQUEST_BYTES = 8 * 1024 * 1024

#: 全站统一安全响应头。`X-Frame-Options: DENY` 防点击劫持；nosniff 防 MIME 嗅探；
#: `no-referrer` 避免把带房间号/查询参数的 URL 泄给外链；Permissions-Policy 关掉
#: 本应用用不到且敏感的浏览器能力。
SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"permissions-policy", b"camera=(), microphone=(), geolocation=()"),
)

_IMMUTABLE_CACHE = b"public, max-age=31536000, immutable"


def cache_control_for(scope: Scope) -> bytes | None:
    """按请求路径返回 Cache-Control 值；返回 ``None`` 表示不改写默认行为。"""
    raw_path = scope.get("path", "")
    path = raw_path if isinstance(raw_path, str) else ""
    if path == "/api" or path.startswith("/api/"):
        return b"no-store"
    if path in ("", "/") or path.endswith(".html"):
        return b"no-cache"
    raw_query = scope.get("query_string", b"")
    if isinstance(raw_query, bytes):
        query = parse_qs(raw_query.decode("latin1"))
        if any(value for value in query.get("v", [])):
            return _IMMUTABLE_CACHE
    return None


class SecurityHeadersMiddleware:
    """给每个 HTTP 响应补安全头与缓存头（已有的同名头不重复添加）。"""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        extra: list[tuple[bytes, bytes]] = list(SECURITY_HEADERS)
        cache_control = cache_control_for(scope)
        if cache_control is not None:
            extra.append((b"cache-control", cache_control))

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {name.lower() for name, _ in headers}
                headers.extend((name, value) for name, value in extra if name not in present)
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def _content_length(scope: Scope) -> int | None:
    raw_headers = scope.get("headers", [])
    headers: list[tuple[bytes, bytes]] = list(raw_headers) if isinstance(raw_headers, list) else []
    for name, value in headers:
        if name.lower() != b"content-length":
            continue
        try:
            return int(value.decode("latin1").strip())
        except (UnicodeDecodeError, ValueError):
            return None
    return None


class BodySizeLimitMiddleware:
    """``Content-Length`` 超限时直接回 413，不进入业务解析。"""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_REQUEST_BYTES) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") == "http":
            length = _content_length(scope)
            if length is not None and length > self.max_bytes:
                response = JSONResponse(
                    status_code=413,
                    content={"detail": "请求体过大"},
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)

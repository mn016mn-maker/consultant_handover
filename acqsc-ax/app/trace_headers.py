"""현재 HTTP 요청의 분산 추적 헤더를 모델과 MCP 호출에 전달한다."""

from contextvars import ContextVar

import httpx
from starlette.types import ASGIApp, Receive, Scope, Send


TRACE_HEADERS = ("traceparent", "tracestate", "baggage")
_trace_headers: ContextVar[tuple[tuple[bytes, bytes], ...]] = ContextVar(
    "trace_headers", default=(),
)


class TraceHeadersMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        incoming = scope["headers"]
        headers = []
        for name in TRACE_HEADERS:
            key = name.encode("ascii")
            values = [value for raw_key, value in incoming if raw_key.lower() == key and value.strip()]
            if values:
                value = values[0] if name == "traceparent" else b",".join(values)
                headers.append((key, value))
        token = _trace_headers.set(tuple(headers))
        try:
            await self.app(scope, receive, send)
        finally:
            _trace_headers.reset(token)


def current_trace_headers() -> httpx.Headers:
    return httpx.Headers(_trace_headers.get())


def create_model_http_client(base_url: str) -> httpx.AsyncClient:
    target = httpx.URL(base_url)

    async def forward_trace_headers(request: httpx.Request) -> None:
        if (request.url.scheme, request.url.host, request.url.port) == (
            target.scheme, target.host, target.port,
        ):
            request.headers.update(current_trace_headers())
        else:
            for name in TRACE_HEADERS:
                request.headers.pop(name, None)

    return httpx.AsyncClient(
        follow_redirects=True, event_hooks={"request": [forward_trace_headers]},
    )

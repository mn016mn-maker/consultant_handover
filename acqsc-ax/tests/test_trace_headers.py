import asyncio
import unittest
from unittest.mock import patch

import httpx

from app.trace_headers import TraceHeadersMiddleware, create_model_http_client, current_trace_headers


class TraceHeadersTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_requests_forward_only_their_trace_headers(self):
        def respond(request):
            return httpx.Response(200, json=dict(request.headers))

        async_client = httpx.AsyncClient
        with patch("app.trace_headers.httpx.AsyncClient") as client_class:
            client_class.side_effect = lambda **kwargs: async_client(
                transport=httpx.MockTransport(respond), **kwargs
            )
            model_client = create_model_http_client("https://model.test/v1")

        async with model_client:
            async def downstream(scope, receive, send):
                await asyncio.sleep(0)
                model_response = await model_client.post("https://model.test/v1/chat/completions")
                mcp_response = await model_client.post("https://mcp.test")
                scope["result"] = (model_response.json(), dict(current_trace_headers()), mcp_response.json())

            async def run(traceparent):
                scope = {"type": "http", "headers": [
                    (b"traceparent", traceparent.encode()),
                    (b"tracestate", b"vendor=value"),
                    (b"baggage", b"tenant=one"),
                    (b"authorization", b"Bearer incoming-secret"),
                ]}
                await TraceHeadersMiddleware(downstream)(scope, None, None)
                model_headers, mcp_headers, other_origin = scope["result"]
                expected = {"traceparent": traceparent, "tracestate": "vendor=value", "baggage": "tenant=one"}
                self.assertEqual({key: model_headers[key] for key in expected}, expected)
                self.assertEqual(mcp_headers, expected)
                self.assertNotIn("authorization", model_headers)
                self.assertNotIn("traceparent", other_origin)
                self.assertFalse(current_trace_headers())

            await asyncio.gather(run("request-one"), run("request-two"))

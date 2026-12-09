"""진입 전 오류, 복구된 오류, 동시 요청 및 스트림 전송의 관측 계약."""
import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

import httpx
from fastapi.testclient import TestClient

from app import observability as obs
from app.api import create_app
from app.guardrail import BastionGuardianClient, GuardrailContext
from app.history import RedisChatHistoryStore
from tests.test_guardrail_controls import settings
from tests import test_langfuse_observability as fixtures


class LangfuseErrorCoverageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = fixtures._FakeLangfuseClient()
        for name, value in {
            "_LANGFUSE_CLIENT": self.client, "_LANGFUSE_ENABLED": True,
            "_LANGFUSE_PROPAGATE_ATTRIBUTES": fixtures._fake_propagate_attributes,
        }.items():
            p = patch.object(obs, name, value)
            p.start()
            self.addCleanup(p.stop)

    def errors(self):
        return [o.updates[-1]["metadata"]["error"] for o in self.client.manual]

    async def test_concurrent_request_ids_do_not_mix_and_scope_resets(self):
        async def worker(label):
            with obs.langfuse_error_scope(requestId=label):
                await asyncio.sleep(0)
                obs.capture_langfuse_error(ValueError(label), stage="preflight")
        await asyncio.gather(worker("request-a"), worker("request-b"))
        records = self.client.manual
        self.assertEqual({o.updates[-1]["metadata"]["requestContext"]["requestId"] for o in records}, {"request-a", "request-b"})
        self.assertEqual(len({o.values["trace_context"]["trace_id"] for o in records}), 2)
        self.assertIsNone(obs._LANGFUSE_ERROR_STATE.get())

    def test_preflight_and_main_trace_share_id(self):
        with obs.langfuse_error_scope(requestId="req", sessionId="session"):
            obs.bind_langfuse_error_context(userId="employee", access_token="not-allowed")
            obs.capture_langfuse_error(ValueError("recoverable"), stage="employee.lookup")
            with obs.langfuse_request_trace(
                request_id="req", session_id="session", thread_id="thread",
                user_id="employee", endpoint="acqsc", frontend_agent_code=None,
                is_hitl_continuation=False, input_guardrail_action="PASS", input_length=1,
            ):
                pass
        self.assertEqual(self.client.manual[0].values["trace_context"], self.client.current[0].values["trace_context"])
        self.assertNotIn("not-allowed", repr(self.client.manual[0].updates))

    async def test_swallowed_redis_failure_is_recorded_and_fallback_unchanged(self):
        store = RedisChatHistoryStore(
            redis_url="redis://localhost", key_prefix="unit", dedupe_ttl_seconds=60,
        )
        store._client = AsyncMock()
        store._client.lrange.side_effect = OSError("redis read failed")
        store._client.eval.side_effect = OSError("redis write failed")
        with obs.langfuse_error_scope(requestId="redis"):
            self.assertEqual(await store.get_recent("u", "s", "RP", 10), [])
            self.assertFalse(await store.append_message(
                employee_id="u", session_id="s", agent_code="RP", role="user",
                content="text", message_id="m",
            ))
        self.assertEqual(len(self.errors()), 2)
        self.assertTrue(any("get_recent" in e["stage"] for e in self.errors()))
        self.assertTrue(any("append_message" in e["stage"] for e in self.errors()))
        self.assertTrue(all("redis " in e["traceback"] for e in self.errors()))

    async def test_fail_open_guardrail_error_is_recorded_but_block_is_not_error(self):
        async def failure(request):
            raise httpx.ReadTimeout("guardian timeout", request=request)
        async def blocked(request):
            return httpx.Response(200, json={"action": "BLOCK"})
        for handler, fail_open in [(failure, True), (blocked, False)]:
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
                client = BastionGuardianClient(
                    base_url="https://example.test", endpoint_path="guard", api_key="unit",
                    timeout_seconds=1, fail_open=fail_open, http_client=http,
                )
                result = await client.process_text(
                    "input", role="user", process_type="INPUT",
                    context=GuardrailContext(trace_id="r", session_id="s", user_id="u", metadata={"surface": "input.message"}),
                )
                self.assertEqual(result.allowed, fail_open)
        self.assertEqual(len(self.errors()), 1)
        self.assertEqual(self.errors()[0]["stage"], "guardrail.INPUT.input.message")

    def test_actual_api_validation_and_http_rejection_are_recorded(self):
        with patch("app.api.configure_langfuse"):
            app = create_app(
                settings=settings(guardrail_enabled=False), classifier=Mock(),
                subagent_router=Mock(registered_codes=Mock(return_value=[])),
                mcp_executor=AsyncMock(), answer_service=AsyncMock(),
            )
        with TestClient(app, raise_server_exceptions=False) as client:
            validation = client.post("/chat", json={})
            rejected = client.post("/chat", json={"message": "test"})
        self.assertIn(validation.status_code, (200, 422))
        self.assertEqual(rejected.status_code, 400)
        stages = [e["stage"] for e in self.errors()]
        self.assertIn("FastAPI 요청 본문 검증", stages)
        self.assertIn("http.request_rejected", stages)

    async def test_middleware_does_not_buffer_stream_or_swallow_error(self):
        first_sent = asyncio.Event()
        delivered = []
        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"first", "more_body": True})
            self.assertTrue(first_sent.is_set())
            raise RuntimeError("stream failure")
        async def send(message):
            delivered.append(message)
            if message.get("body") == b"first": first_sent.set()
        with self.assertRaisesRegex(RuntimeError, "stream failure"):
            await obs.LangfuseErrorMiddleware(app)({"type": "http", "path": "/chat", "headers": []}, AsyncMock(), send)
        self.assertEqual(delivered[-1]["body"], b"first")
        self.assertEqual(self.errors()[0]["stage"], "http.unhandled")

    def test_actual_api_input_guard_failure_before_sse_is_recorded(self):
        guard = AsyncMock()
        guard.enabled = True
        guard.process_text.side_effect = TimeoutError("input inspection failed")
        with patch("app.api.configure_langfuse"):
            app = create_app(
                settings=settings(guardrail_enabled=False, employee_lookup_enabled=False),
                classifier=Mock(), subagent_router=Mock(registered_codes=Mock(return_value=[])),
                mcp_executor=AsyncMock(), answer_service=AsyncMock(), guardrail_client=guard,
            )
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.post("/chat", json={"message": "test"}, headers={
                "X-Request-Id": "preflight-request", "X-Genos-Session-Id": "preflight-session",
                "X-Genos-Access-Token": "test-token",
            })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(any("input inspection failed" in e["traceback"] for e in self.errors()))
        recorded = next(o for o in self.client.manual if o.updates[-1]["metadata"]["error"]["stage"] == "http.unhandled")
        self.assertEqual(recorded.updates[-1]["metadata"]["requestContext"]["sessionId"], "preflight-session")
        self.assertNotIn("test-token", repr(recorded.updates))

    def test_diagnostic_records_error_outside_active_trace_and_disabled_is_noop(self):
        obs.log_failure_diagnostic(
            stage="Python 함수형 MCP handler", code_location="unit.handler",
            exc=ValueError("bad grid"), likely_cause="fixture", corrective_action="check",
        )
        self.assertEqual(self.errors()[0]["stage"], "Python 함수형 MCP handler")
        with patch.object(obs, "_LANGFUSE_ENABLED", False):
            obs.capture_langfuse_error(ValueError("disabled"), stage="test")
        self.assertEqual(len(self.errors()), 1)

    async def test_hitl_close_failure_is_recorded_without_interrupting_shutdown(self):
        from app.hitl_store import RedisHitlStateStore
        store = RedisHitlStateStore(redis_url="redis://localhost", key_prefix="unit", ttl_seconds=60)
        store._client = AsyncMock()
        store._client.aclose.side_effect = OSError("close failed")
        await store.aclose()
        self.assertEqual(self.errors()[0]["stage"], "app.hitl_store.RedisHitlStateStore.aclose")

    async def test_history_guardrail_schema_failure_is_recorded_and_not_saved(self):
        from app.redis_guardrail import GuardedRedisChatHistoryStore
        delegate = AsyncMock()
        store = GuardedRedisChatHistoryStore(delegate, AsyncMock())
        with patch("app.redis_guardrail._guard_json", new=AsyncMock(return_value={"content": 42, "metadata": {}})):
            saved = await store.append_message(employee_id="u", session_id="s", agent_code="RP",
                                               role="user", content="text", message_id="m")
        self.assertFalse(saved)
        delegate.append_message.assert_not_awaited()
        self.assertEqual(self.errors()[0]["stage"], "redis.chat_history.guardrail_schema")

    async def test_lifespan_failure_is_recorded(self):
        async def app(scope, receive, send):
            raise RuntimeError("shutdown failure")
        with self.assertRaises(RuntimeError):
            await obs.LangfuseErrorMiddleware(app)({"type": "lifespan"}, AsyncMock(), AsyncMock())
        self.assertEqual(self.errors()[0]["stage"], "lifespan.unhandled")


if __name__ == "__main__":
    unittest.main()

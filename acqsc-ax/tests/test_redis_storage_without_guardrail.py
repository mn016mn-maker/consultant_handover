"""Redis 모드에서 저장은 직접 위임하고 출력 검사는 유지하는 앱 조립 검증."""

import unittest
from unittest.mock import AsyncMock, Mock, patch

from app.api import create_app, _guard_output_text, _save_blocked_answer_prefix
from app.config import Settings
from app.guardrail import GuardrailContext, GuardrailDecision
from app.history import InMemoryChatHistoryStore
from app.hitl_store import InMemoryHitlStateStore


class RedisStorageWithoutGuardrailTests(unittest.IsolatedAsyncioTestCase):
    async def test_redis_backends_are_not_wrapped_and_save_original_values(self):
        settings = Settings(
            genos_url="https://unit.invalid", genos_serving_id=1, genos_model="test",
            genos_bearer_token=None, prompt_version=None, history_backend="redis",
            hitl_state_backend="redis", redis_url="redis://unit.invalid",
            redis_history_key_prefix="test", history_limit=10, redis_dedupe_ttl_seconds=86400,
            guardrail_enabled=True, langfuse_enabled=False,
        )
        history = InMemoryChatHistoryStore()
        hitl = InMemoryHitlStateStore()
        guard = AsyncMock()
        guard.enabled = True
        guard.process_text.side_effect = AssertionError("Storage must not call guardrail")
        router = Mock()
        router.registered_codes.return_value = []
        with patch("app.api.create_history_store", return_value=history), \
             patch("app.api.create_hitl_state_store", return_value=hitl), \
             patch("app.api.configure_langfuse"), patch("app.api.flush_langfuse"):
            app = create_app(settings=settings, classifier=Mock(), subagent_router=router,
                             mcp_executor=AsyncMock(), answer_service=AsyncMock(), guardrail_client=guard)
            async with app.router.lifespan_context(app):
                self.assertIs(app.state.graph._history_store, history)
                self.assertIs(app.state.graph._hitl_store, hitl)
                for role in ("user", "assistant"):
                    self.assertTrue(await history.append_message(
                        employee_id="u", session_id="s", agent_code="RP", role=role,
                        content="금호동 홍길동", message_id=role, metadata={"address": "금호동"}))
                rows = await history.get_recent("u", "s", "RP", 10, include_metadata=True)
                self.assertEqual(len(rows), 2)
                for row in rows:
                    self.assertEqual(row["content"], "금호동 홍길동")
                    self.assertEqual(row["metadata"]["address"], "금호동")
                await hitl.save(thread_id="t", hitl_type="MCP_PARAMETER_REQUIRED",
                                graph_state={"address": "금호동"},
                                interrupt={"type": "MCP_PARAMETER_REQUIRED", "action_code": "INPUT_ADDRESS"})
                self.assertEqual((await hitl.get("t")).graph_state["address"], "금호동")
                self.assertTrue(await _save_blocked_answer_prefix(
                    history, content="허용된 앞부분", agent_code="RP", employee_id="u",
                    session_id="s", message_id="partial"))
                guard.process_text.assert_not_awaited()
                # 동일 클라이언트는 출력 경로에서 계속 호출되고 BLOCK을 적용한다.
                guard.process_text.side_effect = None
                guard.process_text.return_value = GuardrailDecision("BLOCK", None, True)
                self.assertIsNone(await _guard_output_text(
                    "출력 검사 대상", guardrail_client=guard,
                    context=GuardrailContext(trace_id="t", session_id="s", user_id="u")))
                guard.process_text.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

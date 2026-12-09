"""가드레일 비활성, BLOCK 접두부 보존, 세부 계측 회귀 테스트."""
import unittest
from unittest.mock import AsyncMock, patch

from app.api import (_guard_langfuse_business_metadata, _guard_output_text,
                     _save_blocked_answer_prefix, _collect_stage_detail, _timed_answer_tokens)
from app.config import Settings
from app.guardrail import (create_guardrail_client, GuardrailDecision, GuardrailContext,
                          GuardrailUnavailableError)
from app.history import InMemoryChatHistoryStore
from app.hitl_store import InMemoryHitlStateStore
from app.redis_guardrail import GuardedRedisChatHistoryStore, GuardedRedisHitlStateStore
from app.observability import developer_trace_context

def settings(**kwargs):
    return Settings(genos_url="https://example.test", genos_serving_id=1,
                    genos_model="test", genos_bearer_token=None, prompt_version=None,
                    history_backend="memory", redis_url="redis://localhost",
                    redis_history_key_prefix="test", history_limit=10,
                    redis_dedupe_ttl_seconds=86400, **kwargs)


CONTEXT = GuardrailContext(trace_id="t", session_id="s", user_id="u",
                           metadata={"surface": "output.rag_token"})


class GuardrailControlsTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_off_needs_no_key_or_http_and_keeps_storage(self):
        with patch("app.guardrail.httpx.AsyncClient") as http:
            client = create_guardrail_client(settings(guardrail_enabled=False, guardrail_api_key=None))
            self.assertFalse(client.enabled)
            self.assertEqual(await _guard_output_text("원문", guardrail_client=client, context=CONTEXT), "원문")
            self.assertEqual(await _guard_langfuse_business_metadata(
                {"finalAnswer": "원문"}, guardrail_client=client, context=CONTEXT), {"finalAnswer": "원문"})
            store = GuardedRedisChatHistoryStore(InMemoryChatHistoryStore(), client)
            self.assertTrue(await store.append_message(employee_id="u", session_id="s", agent_code="RP",
                role="user", content="주소 원문", message_id="m"))
            self.assertEqual((await store.get_recent("u", "s", "RP", 10))[0]["content"], "주소 원문")
            hitl = GuardedRedisHitlStateStore(InMemoryHitlStateStore(), client)
            await hitl.save(thread_id="t", hitl_type="MCP_PARAMETER_REQUIRED",
                graph_state={"message": "주소 원문"}, interrupt={"type": "MCP_PARAMETER_REQUIRED", "action_code": "INPUT_ADDRESS"})
            self.assertEqual((await hitl.get("t")).graph_state["message"], "주소 원문")
            await client.aclose()
            http.assert_not_called()

    def test_on_still_requires_key(self):
        with self.assertRaises(ValueError):
            create_guardrail_client(settings(guardrail_enabled=True, guardrail_api_key=None))

    async def test_block_saves_only_already_delivered_prefix_without_reinspection(self):
        client = AsyncMock()
        client.enabled = True
        client.process_text.side_effect = [GuardrailDecision("PASS", "허용 ", True),
                                          GuardrailDecision("BLOCK", None, True)]
        stages = []
        passed = []
        with developer_trace_context(lambda p: _collect_stage_detail(stages, p)):
            for chunk in ["허용 ", "차단 청크", "미검사 청크"]:
                result = await _guard_output_text(chunk, guardrail_client=client, context=CONTEXT)
                if result is None:
                    break
                passed.append(result)
            store = InMemoryChatHistoryStore()
            self.assertTrue(await _save_blocked_answer_prefix(store, content="".join(passed),
                agent_code="RP", employee_id="u", session_id="s", message_id="m", project_code="acqsc"))
        rows = await store.get_recent("u", "s", "RP", 10, include_metadata=True, project_code="acqsc")
        self.assertEqual(rows[0]["content"], "허용 ")
        self.assertEqual(rows[0]["metadata"], {"partial": True, "terminationReason": "OUTPUT_BLOCK"})
        self.assertEqual(client.process_text.await_count, 2)
        self.assertEqual({r["phase"] for r in stages if r["kind"] == "guardrail"}, {"COMPLETED", "BLOCKED"})

    async def test_block_first_chunk_does_not_save_empty_message(self):
        store = AsyncMock()
        self.assertFalse(await _save_blocked_answer_prefix(store, content="", agent_code="RP"))
        store.append_message.assert_not_called()

    async def test_output_error_has_separate_failed_guardrail_stage(self):
        client = AsyncMock()
        client.enabled = True
        client.process_text.side_effect = GuardrailUnavailableError("timeout")
        stages = []
        with developer_trace_context(lambda p: _collect_stage_detail(stages, p)):
            with self.assertRaises(GuardrailUnavailableError):
                await _guard_output_text("text", guardrail_client=client, context=CONTEXT)
        row = next(r for r in stages if r["kind"] == "guardrail")
        self.assertEqual(row["phase"], "FAILED")
        self.assertIsNone(row["action"])

    async def test_stream_wait_is_separate_and_tokens_are_not_recorded(self):
        async def tokens():
            yield "private answer"
            yield "tail"
        stages = []
        with developer_trace_context(lambda p: _collect_stage_detail(stages, p)):
            self.assertEqual([t async for t in _timed_answer_tokens(tokens())], ["private answer", "tail"])
        self.assertEqual(len(stages), 1)
        self.assertEqual(stages[0]["stage"], "sse.answer_generation_wait")
        self.assertEqual(stages[0]["callCount"], 3)
        self.assertNotIn("private answer", repr(stages))

    def test_usage_metadata_preserves_missing_values_and_each_llm_call(self):
        stages = []
        for usage in ({"input": 10, "output": 4, "total": 14}, {}):
            _collect_stage_detail(stages, {"kind": "generation", "phase": "COMPLETED",
                "stage": "answer", "durationSeconds": 0.2, "usage": usage})
        self.assertEqual(len(stages), 2)
        self.assertEqual(stages[0]["totalTokens"], 14)
        self.assertIsNone(stages[1]["totalTokens"])

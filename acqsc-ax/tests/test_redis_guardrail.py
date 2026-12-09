"""Redis 저장 직전 가드레일 래퍼 테스트."""

import unittest
from unittest.mock import AsyncMock

from app.guardrail import GuardrailDecision, GuardrailUnavailableError
from app.hitl_store import InMemoryHitlStateStore, HitlStateStoreUnavailableError
from app.history import InMemoryChatHistoryStore
from app.redis_guardrail import (
    GuardedRedisChatHistoryStore,
    GuardedRedisHitlStateStore,
)


class _MaskingClient:
    enabled = True

    async def process_text(self, content, *, role, process_type, context):
        del role, process_type
        assert context.metadata["retain_masked_content"] is True
        return GuardrailDecision(
            "MASK",
            content.replace("홍길동", "[PERSON_NAME_1]").replace("금호동", "[ADDRESS_1]"),
            True,
        )

    async def aclose(self):
        return None


class RedisGuardrailTests(unittest.IsolatedAsyncioTestCase):
    async def test_chat_history_stores_only_masked_payload(self) -> None:
        delegate = InMemoryChatHistoryStore()
        store = GuardedRedisChatHistoryStore(delegate, _MaskingClient())

        saved = await store.append_message(
            employee_id="S123456",
            session_id="session",
            agent_code="RP",
            role="user",
            content="홍길동 아파트 조회",
            message_id="message",
            metadata={"answer": "홍길동"},
        )

        self.assertTrue(saved)
        history = await store.get_recent(
            "S123456", "session", "RP", 10, include_metadata=True
        )
        self.assertEqual(history[0]["content"], "[PERSON_NAME_1] 아파트 조회")
        self.assertEqual(history[0]["metadata"]["answer"], "[PERSON_NAME_1]")

    async def test_hitl_keeps_original_routing_and_business_text(self) -> None:
        delegate = InMemoryHitlStateStore()
        store = GuardedRedisHitlStateStore(delegate, _MaskingClient())
        await store.save(
            thread_id="thread",
            hitl_type="MCP_PARAMETER_REQUIRED",
            graph_state={
                "thread_id": "thread",
                "message_id": "message",
                "employee_id": "S123456",
                "session_id": "session",
                "frontend_agent_code": "RP",
                "subagent": {"parameters": {"address": "금호동"},
                             "matches": [{"parameters": {"address": "금호동"}}]},
                "classification": {
                    "classification_type": "AGENT",
                    "agent_code": "RP",
                    "refined_query": "홍길동 아파트 조회",
                },
            },
            interrupt={
                "type": "MCP_PARAMETER_REQUIRED",
                "message": "홍길동 주소를 입력해 주세요.",
            },
        )

        entry = await store.get("thread")
        assert entry is not None
        self.assertEqual(entry.graph_state["employee_id"], "S123456")
        self.assertEqual(entry.graph_state["classification"]["agent_code"], "RP")
        self.assertIn(
            "홍길동", entry.graph_state["classification"]["refined_query"]
        )
        self.assertIn("홍길동", entry.interrupt["message"])
        self.assertEqual(entry.graph_state["subagent"]["parameters"]["address"], "금호동")
        self.assertEqual(entry.graph_state["subagent"]["matches"][0]["parameters"]["address"], "금호동")

    async def test_hitl_rejects_block_unapplied_and_error_without_saving(self):
        for outcome in (
            GuardrailDecision("BLOCK", None, True),
            GuardrailDecision("PASS", "{}", False, "ERROR_FAIL_OPEN"),
            GuardrailUnavailableError("timeout"),
        ):
            with self.subTest(outcome=type(outcome).__name__):
                client = AsyncMock()
                if isinstance(outcome, Exception):
                    client.process_text.side_effect = outcome
                else:
                    client.process_text.return_value = outcome
                delegate = InMemoryHitlStateStore()
                store = GuardedRedisHitlStateStore(delegate, client)
                with self.assertRaises(HitlStateStoreUnavailableError):
                    await store.save(thread_id="blocked", hitl_type="MCP_PARAMETER_REQUIRED",
                                     graph_state={"subagent": {"parameters": {"address": "금호동"}}},
                                     interrupt={"type": "MCP_PARAMETER_REQUIRED"})
                self.assertIsNone(await delegate.get("blocked"))

    async def test_hitl_does_not_parse_masked_response_body(self):
        client = AsyncMock()
        client.process_text.return_value = GuardrailDecision("MASK", "[ADDRESS_1]", True)
        store = GuardedRedisHitlStateStore(InMemoryHitlStateStore(), client)
        original = {"subagent": {"parameters": {"address": "금호동"}}}
        await store.save(thread_id="original", hitl_type="MCP_PARAMETER_REQUIRED",
                         graph_state=original, interrupt={"type": "MCP_PARAMETER_REQUIRED"})
        saved = await store.get("original")
        self.assertEqual(saved.graph_state, original)
        client.process_text.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()

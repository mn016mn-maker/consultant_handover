"""HITL payload excludes MCP bodies before guardrail; existing resume order is preserved."""
import json
import unittest
from unittest.mock import patch

from app.graph import MasterIntentGraph, _hitl_mcp_result
from app.guardrail import GuardrailDecision
from app.hitl_store import InMemoryHitlStateStore
from app.redis_guardrail import GuardedRedisHitlStateStore
from app.mcp.models import McpExecutionResult
from app.mcp.scenarios.registry import SCENARIO_HANDLER_REGISTRY, ScenarioMcpHandlerSpec
from app.mcp.scenarios.performance_fee import WITHHOLDING_TAX_FAX_NUMBER_ACTION
from app.mcp.scenarios.contracts import ScenarioMcpOutput
from app.renderables import ScenarioAnswer
from app.subagents.models import SubagentResult


class SpyGuard:
    def __init__(self):
        self.payloads = []

    async def process_text(self, content, **kwargs):
        self.payloads.append(content)
        return GuardrailDecision("MASK", content, True)


class Executor:
    def __init__(self):
        self.calls = []

    async def execute(self, **kwargs):
        self.calls.append(kwargs["tool_name"])
        return McpExecutionResult(
            backend="fake", tool_name=kwargs["tool_name"],
            request_id=str(len(self.calls)), arguments=kwargs["arguments"], succeeded=True,
            result={"rows": "PRIVATE_MCP_BODY" * 100000},
        )


def output(context):
    return ScenarioMcpOutput(data={"raw_result": context.raw_result, "llm_markdown": "필요한 가공 결과"}, answer=ScenarioAnswer(text="완료"))


class MinimalHitlStorageTests(unittest.IsolatedAsyncioTestCase):
    async def test_roundtrip_drops_raw_payload_without_requery_or_resend(self):
        async def read(context):
            return await context.call(step_code="read", tool_name="read", arguments={})

        async def send(context):
            return await context.call(step_code="send", tool_name="send", arguments={"token": "SECRET"})

        async def wait_read(context):
            WITHHOLDING_TAX_FAX_NUMBER_ACTION.require(context.subagent.parameters)
            return await context.call(step_code="last", tool_name="last", arguments={})

        definitions = [
            ("FEE_ITEM_DETAILS", read, True),
            ("WITHHOLDING_TAX", send, False),
            ("WITHHOLDING_TAX_FAX_SEND", wait_read, True),
        ]
        overrides = {
            ("PERFORMANCE_FEE", code): ScenarioMcpHandlerSpec(
                code=code, handler=handler,
                output_handler=output, output_handler_code=code + ".output",
            ) for code, handler, replay in definitions
        }
        subagent = SubagentResult.model_validate({
            "agent_code": "PERFORMANCE_FEE", "prompt_version": "test",
            "matches": [{
                "scenario_code": "FEE_DETAILS", "scenario_name": "수수료",
                "detail_scenario_code": code, "detail_scenario_name": code,
                "parameters": {},
            } for code, _, _ in definitions],
        })
        guard = SpyGuard()
        graph = object.__new__(MasterIntentGraph)
        graph._mcp_executor = Executor()
        graph._hitl_store = GuardedRedisHitlStateStore(InMemoryHitlStateStore(), guard)
        state = {
            "thread_id": "t", "message_id": "m", "employee_id": "e", "session_id": "s",
            "frontend_agent_code": "PERFORMANCE_FEE", "classification": None,
            "subagent": subagent.model_dump(mode="json"),
        }
        with patch.dict(SCENARIO_HANDLER_REGISTRY, overrides):
            state.update(await graph._call_mcp(state))
            self.assertEqual(state["status"], "INPUT_REQUIRED")
            await graph._save_hitl_state(state)
            entry = await graph._hitl_store.get("t")
            serialized = json.dumps(entry.model_dump())
            for content in (serialized, *guard.payloads):
                self.assertNotIn("PRIVATE_MCP_BODY", content)
                self.assertNotIn("SECRET", content)
                self.assertLess(len(content), 15000)
            self.assertTrue(all(item["result"] is None for item in entry.graph_state["mcp_results"]))
            self.assertEqual(len(entry.graph_state["mcp_results"]), 2)
            # Invalid input is saved again without expanding the payload.
            resumed = {**entry.graph_state, "interrupt": entry.interrupt,
                       "hitl_type": entry.hitl_type, "human_input": {"INPUT_FAX": []}}
            resumed.update(graph._validate_mcp_parameter_input(resumed))
            self.assertEqual(resumed["status"], "INPUT_REQUIRED")
            await graph._save_hitl_state(resumed)
            entry = await graph._hitl_store.get("t")
            resumed = {**entry.graph_state, "interrupt": entry.interrupt,
                       "hitl_type": entry.hitl_type,
                       "human_input": {"INPUT_FAX": [
                           {"order": 1, "input": "02"}, {"order": 2, "input": "1234"},
                           {"order": 3, "input": "5678"},
                       ]}}
            resumed.update(graph._validate_mcp_parameter_input(resumed))
            self.assertEqual(resumed["status"], "PASS", resumed.get("interrupt"))
            self.assertEqual(resumed["mcp_start_index"], 2)
            resumed.update(await graph._call_mcp(resumed))
            self.assertEqual(resumed["status"], "PASS")
            self.assertEqual(graph._mcp_executor.calls, ["read", "send", "last"])
            self.assertEqual(len(resumed["mcp_results"]), 3)
            self.assertEqual(resumed["mcp_results"][0]["formatted_result"]["data"]["llm_markdown"], "필요한 가공 결과")



    def test_rag_retains_answer_documents_without_full_response(self):
        original = {"result_format": "raw.rag", "arguments": {"token": "secret"},
                    "result": {"debug": "large", "data": [{
                        "content": "필요한 문서", "title": "제목", "score": 0.9,
                        "unused_blob": "large", "source_uri": "doc:1",
                    }]}}
        saved = _hitl_mcp_result(original)
        self.assertEqual(saved["result"]["data"][0]["content"], "필요한 문서")
        self.assertNotIn("large", json.dumps(saved))
        self.assertEqual(original["arguments"]["token"], "secret")
        self.assertIsNone(_hitl_mcp_result(original, keep_formatted=False)["result"])

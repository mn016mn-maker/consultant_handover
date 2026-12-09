"""RP 복수 매칭의 안내 선응답과 주소조회 단독 재개 계약."""

import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.graph import MasterIntentGraph, _rp_answer_before_address_index
from app.hitl_store import InMemoryHitlStateStore
from app.subagents.models import SubagentResult
from app.mcp.models import McpExecutionResult
from app.mcp.scenarios.registry import SCENARIO_HANDLER_REGISTRY, ScenarioMcpHandlerSpec
from app.mcp.scenarios.rp import apartment_rp_list


GUIDE = "APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE"
ADDRESS = "APARTMENT_RP_LIST"


def match(code):
    return dict(scenario_code="RP", scenario_name="RP", detail_scenario_code=code,
                detail_scenario_name=code, parameters={})


def state():
    return dict(
        status="INPUT_REQUIRED", thread_id="thread", message_id="message",
        employee_id="employee", session_id="session", frontend_agent_code="RP",
        classification=dict(refined_query="관리비 연결방법과 주소조회", classification_type="AGENT",
                            agent_code="RP"),
        subagent=SubagentResult(agent_code="RP", prompt_version="v1",
                               matches=[match(GUIDE), match(ADDRESS)]).model_dump(mode="json"),
        interrupt=dict(type="MCP_PARAMETER_REQUIRED", action_code="SELECT_ADDRESS_TYPE",
                       message="주소 구분을 선택하세요", context=dict(
                           detail_scenario_code=ADDRESS, match_index=1)),
        mcp_results=[dict(backend="mock", tool_name="guide", request_id="guide",
                          arguments={}, succeeded=True, outcome="SUCCESS", result={"data": []})],
        mcp_workflow_results=[], mcp_start_index=1, request_context={},
    )


class RpAnswerBeforeActionTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_address_handler_waits_after_guide_and_resumes_without_guide(self):
        calls = []

        async def guide(context):
            calls.append("guide")
            return await context.call(step_code="guide", tool_name="guide", arguments={})

        async def address(context):
            calls.append("address")
            return await apartment_rp_list(context)

        graph = object.__new__(MasterIntentGraph)
        graph._mcp_executor = AsyncMock()
        graph._mcp_executor.execute.return_value = McpExecutionResult(
            backend="mock", tool_name="guide", request_id="guide",
            arguments={}, succeeded=True, result={"data": []},
        )
        graph._hitl_store = InMemoryHitlStateStore()
        graph._apply_rag_batch_second_search = AsyncMock()
        current = state()
        current.update(status="PASS", interrupt=None, mcp_results=[], mcp_start_index=0)
        overrides = {
            ("RP", GUIDE): ScenarioMcpHandlerSpec(code="test.guide", handler=guide),
            ("RP", ADDRESS): ScenarioMcpHandlerSpec(code="test.address", handler=address),
        }
        with patch.dict(SCENARIO_HANDLER_REGISTRY, overrides), patch(
            "app.graph.adapt_mcp_result", side_effect=lambda **kwargs: kwargs["execution"]
        ):
            current.update(await graph._call_mcp(current))
            self.assertEqual(calls, ["guide", "address"])
            self.assertEqual(current["status"], "INPUT_REQUIRED")
            self.assertTrue(current["mcp_results"][0]["succeeded"])
            await graph._save_hitl_state(current)
            response = graph._to_result("thread", current)
            self.assertEqual(response.status, "PASS")
            self.assertEqual(response.post_answer_interrupt["action_code"], "SELECT_ADDRESS_TYPE")
            entry = await graph._hitl_store.get("thread")
            self.assertEqual(entry.graph_state["subagent"]["detail_scenario_code"], ADDRESS)
            self.assertEqual(entry.graph_state["mcp_results"], [])

    async def test_address_is_last_even_when_model_returns_it_first(self):
        graph = object.__new__(MasterIntentGraph)
        graph._subagent_router = SimpleNamespace(classify=AsyncMock(return_value=SubagentResult(
            agent_code="RP", prompt_version="v1", matches=[match(ADDRESS), match(GUIDE)],
        )))
        update = await graph._run_subagent(state())
        result = SubagentResult.model_validate(update["subagent"])
        self.assertEqual([m.detail_scenario_code for m in result.matches], [GUIDE, ADDRESS])
        self.assertEqual(result.detail_scenario_code, GUIDE)

    async def test_saved_resume_has_only_unfinished_address_match(self):
        graph = object.__new__(MasterIntentGraph)
        graph._hitl_store = InMemoryHitlStateStore()
        current = state()
        before = deepcopy(current)
        await graph._save_hitl_state(current)
        entry = await graph._hitl_store.get("thread")
        self.assertEqual(entry.interrupt["context"]["match_index"], 0)
        self.assertEqual(entry.graph_state["mcp_start_index"], 0)
        self.assertEqual(entry.graph_state["mcp_results"], [])
        self.assertEqual([m["detail_scenario_code"] for m in entry.graph_state["subagent"]["matches"]],
                         [ADDRESS])
        self.assertEqual(current, before)

    def test_api_gets_completed_guide_with_action_after_answer(self):
        current = state()
        result = MasterIntentGraph._to_result("thread", current)
        self.assertEqual(result.status, "PASS")
        self.assertIsNone(result.interrupt)
        self.assertEqual(result.post_answer_interrupt["action_code"], "SELECT_ADDRESS_TYPE")
        self.assertEqual([m.detail_scenario_code for m in result.subagent.matches], [GUIDE])
        self.assertEqual(len(result.mcp_results), 1)
        self.assertEqual(len(current["subagent"]["matches"]), 2)

    def test_single_address_and_other_agents_keep_existing_action_path(self):
        current = state()
        current["subagent"]["matches"] = [match(ADDRESS)]
        current["interrupt"]["context"]["match_index"] = 0
        self.assertEqual(_rp_answer_before_address_index(current), 0)
        self.assertEqual(MasterIntentGraph._to_result("thread", current).status, "INPUT_REQUIRED")
        current = state()
        current["subagent"]["agent_code"] = "PERFORMANCE_FEE"
        self.assertEqual(_rp_answer_before_address_index(current), 0)


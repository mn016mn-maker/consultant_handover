"""원본 질문 전달 계약 검증. LLM 주소 추출 품질 평가는 별도다."""

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.graph import MasterIntentGraph
from app.subagents.prompt_loader import SubagentPromptLoader
from app.subagents.router import ManifestSubagentRouter, ScenarioSubagent, _create_output_model


def make_agent(directory, detail_code, parameters):
    bundle = SubagentPromptLoader().load_one(directory=directory)
    agent = ScenarioSubagent.__new__(ScenarioSubagent)
    agent._bundle = bundle
    agent._output_model = _create_output_model(bundle)
    agent._detail_by_code = {
        detail["code"]: (scenario, detail)
        for scenario in bundle.manifest["scenarios"] for detail in scenario["details"]
    }
    scenario, _ = agent._detail_by_code[detail_code]
    agent._chain = SimpleNamespace(ainvoke=AsyncMock(return_value=SimpleNamespace(matches=[
        SimpleNamespace(
            scenario_code=scenario["code"], detail_scenario_code=detail_code,
            parameters=SimpleNamespace(model_dump=lambda: parameters),
        )
    ])))
    return agent


class RpOriginalQueryTests(unittest.IsolatedAsyncioTestCase):
    async def test_graph_routes_original_separately_without_extra_llm_call(self):
        original = "  세종대로21길 069 아파트 101동 조회  "
        refined = "세종대로 21길 69 아파트 조회"
        agent = make_agent("rp", "APARTMENT_RP_LIST", {
            "address": "세종대로21길 069", "address_kind": "ADDRESS",
        })
        graph = object.__new__(MasterIntentGraph)
        graph._subagent_router = ManifestSubagentRouter({"RP": agent})
        result = await graph._run_subagent({
            "message": original,
            "classification": {
                "classification_type": "AGENT", "agent_code": "RP", "refined_query": refined,
            },
        })
        agent._chain.ainvoke.assert_awaited_once()
        payload = agent._chain.ainvoke.call_args.args[0]
        self.assertEqual(payload["original_query"], original)
        self.assertEqual(payload["query"], refined)
        self.assertEqual(result["subagent"]["parameters"]["address"], "세종대로21길 069")

    async def test_explicit_empty_original_is_not_replaced_with_refinement(self):
        agent = make_agent("rp", "APARTMENT_RP_LIST", {"address": None, "address_kind": "NONE"})
        await agent.classify("보정에서 추가된 주소", original_query="")
        self.assertEqual(agent._chain.ainvoke.call_args.args[0]["original_query"], "")

    async def test_direct_legacy_caller_uses_its_query_when_original_not_provided(self):
        agent = make_agent("rp", "APARTMENT_RP_LIST", {"address": None, "address_kind": "NONE"})
        await ManifestSubagentRouter({"RP": agent}).classify(agent_code="RP", query="아파트 조회")
        self.assertEqual(agent._chain.ainvoke.call_args.args[0]["original_query"], "아파트 조회")

    async def test_rp_document_request_keeps_refined_query(self):
        refined = "전기요금 타카드 자동이체 전환 가능해?"
        agent = make_agent("rp", "ELECTRICITY_TV_FEE_AUTOPAY_GUIDE", {
            "rag_query": refined, "keywords": ["전기요금", "타카드"],
        })
        result = await ManifestSubagentRouter({"RP": agent}).classify(
            agent_code="RP", query=refined, original_query="타카드는?",
        )
        self.assertEqual(agent._chain.ainvoke.call_args.args[0]["query"], refined)
        self.assertEqual(result.parameters["rag_query"], refined)

    async def test_other_agents_keep_existing_call_contract(self):
        agent = SimpleNamespace(classify=AsyncMock(return_value=None))
        graph = object.__new__(MasterIntentGraph)
        graph._subagent_router = ManifestSubagentRouter({"PERFORMANCE_FEE": agent})
        await graph._run_subagent({
            "message": "원본",
            "classification": {
                "classification_type": "AGENT", "agent_code": "PERFORMANCE_FEE",
                "refined_query": "실적 알려줘",
            },
        })
        agent.classify.assert_awaited_once_with("실적 알려줘")

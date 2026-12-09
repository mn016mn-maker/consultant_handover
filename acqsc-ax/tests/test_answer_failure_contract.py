"""MCP 오류·무데이터·RAG 무문서 최종 답변 계약 테스트."""

import unittest
from dataclasses import replace
from types import SimpleNamespace

from app.answers import (
    AnswerPromptBundle,
    DefaultAnswerService,
    _result_chat_history,
)
from app.domain import ClassificationType, IntentClassification
from app.graph import MasterResult
from app.mcp.models import (
    MCP_SAFE_ERROR_MESSAGE,
    McpExecutionResult,
)
from app.subagents.models import SubagentResult
from app.subagents.fixed_responses import get_subagent_no_data_response


class _NoDataChain:
    def __init__(self, owner) -> None:
        self.owner = owner

    async def ainvoke(self, messages):
        self.owner.calls += 1
        self.owner.messages = messages
        human_prompt = messages[-1].content
        if "FEE_PAYMENT_DATE_GUIDANCE" in human_prompt:
            return {
                "answer_type": "FIXED_GUIDANCE",
                "answer": "수수료는 매월 16일에 지급됩니다.",
            }
        return {
            "answer_type": "NO_DATA",
            "answer": "조회된 실적이 없습니다.",
        }


class _NoDataLlm:
    def __init__(self) -> None:
        self.calls = 0
        self.messages = []

    def with_structured_output(self, model, **kwargs):
        return _NoDataChain(self)


class AnswerFailureContractTests(unittest.IsolatedAsyncioTestCase):
    def test_legacy_master_result_without_chat_history_uses_empty_history(self) -> None:
        legacy_result = SimpleNamespace()

        self.assertEqual(_result_chat_history(legacy_result), [])

    def _service(self, *, include_details: bool) -> DefaultAnswerService:
        # 아래 테스트는 prepare의 고정답변 조립까지만 실행하므로 외부 LLM이나
        # 외부 서비스를 만들지 않고 필요한 설정만 직접 주입한다.
        service = object.__new__(DefaultAnswerService)
        service._include_error_details = include_details
        service._llm = _NoDataLlm()
        service._endpoint = "test"
        service._model = "test"
        service._max_retries = 0
        service._prompt = AnswerPromptBundle(
            version="test",
            rag_system_prompt="test",
            temperature=0,
            agent_response_modes={},
            default_response_mode="fixed_data",
            exception_answers={},
        )
        return service

    async def _text(self, prepared) -> str:
        return "".join([chunk async for chunk in prepared.tokens])

    def _result(
        self,
        *,
        agent_code: str,
        detail_codes: list[str],
        mcp_results: list[McpExecutionResult],
    ) -> MasterResult:
        matches = [
            {
                "scenario_code": "TEST_SCENARIO",
                "scenario_name": "테스트 시나리오",
                "detail_scenario_code": detail_code,
                "detail_scenario_name": detail_code,
                "parameters": {
                    "rag_query": "세부 시나리오 테스트 질문",
                    "keywords": ["테스트", "질문"],
                },
            }
            for detail_code in detail_codes
        ]
        subagent = SubagentResult.model_validate(
            {
                "agent_code": agent_code,
                "prompt_version": "test",
                **matches[0],
                "matches": matches,
            }
        )
        return MasterResult(
            status="PASS",
            thread_id="thread-test",
            classification=IntentClassification(
                refined_query="테스트 질문",
                classification_type=ClassificationType.AGENT,
                agent_code=agent_code,
            ),
            subagent=subagent,
            mcp_results=mcp_results,
        )

    def _mcp(
        self,
        *,
        outcome: str,
        succeeded: bool,
        result=None,
        error=None,
        business_code=None,
    ) -> McpExecutionResult:
        return McpExecutionResult(
            backend="http",
            tool_name="test_tool",
            request_id="mcp-test",
            arguments={},
            succeeded=succeeded,
            outcome=outcome,
            business_code=business_code,
            result=result,
            error=error,
        )

    async def test_any_mcp_error_removes_all_tables_and_returns_one_error(self) -> None:
        success = self._mcp(
            outcome="SUCCESS",
            succeeded=True,
            result={"data": []},
        )
        failure = self._mcp(
            outcome="ERROR",
            succeeded=False,
            error="upstream failed",
            business_code="E500",
        )
        result = self._result(
            agent_code="PERFORMANCE_FEE",
            detail_codes=["PERFORMANCE_SUMMARY_TOTAL", "FEE_ITEM_DETAILS"],
            mcp_results=[success, failure],
        )

        service = self._service(include_details=True)
        prepared = await service.prepare(result)
        text = await self._text(prepared)

        self.assertEqual(prepared.mode, "error")
        self.assertEqual(prepared.renderables, [])
        self.assertEqual(prepared.source_documents, [])
        self.assertEqual(text, MCP_SAFE_ERROR_MESSAGE)
        self.assertNotIn("E500", text)
        self.assertNotIn("upstream failed", text)

    async def test_production_error_answer_hides_internal_detail(self) -> None:
        failure = self._mcp(
            outcome="ERROR",
            succeeded=False,
            error="secret upstream detail",
        )
        result = self._result(
            agent_code="PERFORMANCE_FEE",
            detail_codes=["PERFORMANCE_SUMMARY_TOTAL"],
            mcp_results=[failure],
        )

        prepared = await self._service(include_details=False).prepare(result)

        self.assertEqual(await self._text(prepared), MCP_SAFE_ERROR_MESSAGE)
        self.assertEqual(prepared.renderables, [])

    async def test_performance_fee_1001_returns_fixed_answer_without_llm(self) -> None:
        no_data = self._mcp(
            outcome="NO_DATA",
            succeeded=True,
            result={"data": []},
            business_code="1001",
        )
        result = self._result(
            agent_code="PERFORMANCE_FEE",
            detail_codes=["PERFORMANCE_SUMMARY_TOTAL"],
            mcp_results=[no_data],
        )

        service = self._service(include_details=True)
        prepared = await service.prepare(result)

        expected = get_subagent_no_data_response(
            "PERFORMANCE_FEE",
            "PERFORMANCE_SUMMARY_TOTAL",
        ).message_for(None)
        self.assertEqual(await self._text(prepared), expected)
        self.assertEqual(prepared.renderables, [])
        self.assertEqual(service._llm.calls, 0)

    async def test_output_counts_all_1001_batches_even_if_outcome_is_success(self) -> None:
        # 집계 계층의 outcome이 실수로 SUCCESS로 전달된 상황도 output에서
        # 개별 batch를 직접 세어 무데이터 고정답변으로 방어한다.
        aggregate = self._mcp(
            outcome="SUCCESS",
            succeeded=True,
            result={
                "data": [],
                "fanout": {"callCount": 2, "noDataCount": 2},
                "batches": [
                    {"outcome": "NO_DATA", "businessCode": "1001"},
                    {"outcome": "NO_DATA", "businessCode": "1001"},
                ],
            },
        )
        result = self._result(
            agent_code="PERFORMANCE_FEE",
            detail_codes=["PERFORMANCE_SUMMARY_TOTAL"],
            mcp_results=[aggregate],
        )

        service = self._service(include_details=True)
        prepared = await service.prepare(result)

        expected = get_subagent_no_data_response(
            "PERFORMANCE_FEE",
            "PERFORMANCE_SUMMARY_TOTAL",
        ).message_for(None)
        self.assertEqual(await self._text(prepared), expected)
        self.assertEqual(prepared.renderables, [])

    async def test_unregistered_no_data_uses_detail_specific_fixed_answer(self) -> None:
        no_data = self._mcp(
            outcome="NO_DATA",
            succeeded=True,
            result={"data": []},
            business_code="1001",
        )
        result = self._result(
            agent_code="PERFORMANCE_FEE",
            detail_codes=["UNREGISTERED_MEMBER_SUMMARY"],
            mcp_results=[no_data],
        )

        prepared = await self._service(include_details=True).prepare(result)

        self.assertEqual(await self._text(prepared), "조회된 실적이 없습니다.")
        self.assertEqual(prepared.renderables, [])

    async def test_withholding_details_finish_with_fixed_answer_without_tools(self) -> None:
        from app.graph import MasterIntentGraph
        from app.mcp.scenarios.registry import get_scenario_handler_spec

        cases = {
            "WITHHOLDING_TAX": "원천징수 내역 조회는 지점을 통해 확인해 주세요.",
            "WITHHOLDING_TAX_FAX_SEND": "원천징수 내역 팩스 전송은 지점을 통해 확인해 주세요.",
        }
        for codes in ([code] for code in cases):
            with self.subTest(codes=codes):
                result = self._result(agent_code="PERFORMANCE_FEE", detail_codes=codes, mcp_results=[])
                # 분류 직후 MCP/action 경로로 진입하지 않는다.
                self.assertNotEqual(
                    MasterIntentGraph._after_subagent({"subagent": result.subagent.model_dump(mode="json")}),
                    "call_mcp",
                )
                service = self._service(include_details=True)
                prepared = await service.prepare(result)
                self.assertEqual(await self._text(prepared), cases[codes[0]])
                self.assertEqual(service._llm.calls, 0)
                self.assertEqual(prepared.renderables, [])
                # 고정 안내로 우회하더라도 원래 실행 함수 등록은 유지한다.
                self.assertIsNotNone(get_scenario_handler_spec("PERFORMANCE_FEE", codes[0]))

    async def test_fee_payment_date_finishes_without_mcp_result(self) -> None:
        result = self._result(
            agent_code="PERFORMANCE_FEE",
            detail_codes=["FEE_PAYMENT_DATE_GUIDANCE"],
            mcp_results=[],
        )

        service = self._service(include_details=True)
        prepared = await service.prepare(result)
        text = await self._text(prepared)

        self.assertIn("매월 16일", text)
        self.assertEqual(prepared.renderables, [])
        self.assertEqual(service._llm.calls, 0)

    async def test_empty_rag_documents_return_policy_fixed_answer(self) -> None:
        empty_documents = self._mcp(
            outcome="SUCCESS",
            succeeded=True,
            result={"data": []},
        )
        result = self._result(
            agent_code="RP",
            detail_codes=["APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE"],
            mcp_results=[empty_documents],
        )

        prepared = await self._service(include_details=True).prepare(result)
        text = await self._text(prepared)

        self.assertEqual(prepared.mode, "rag")
        self.assertTrue(text)
        self.assertEqual(prepared.source_documents, [])
        self.assertEqual(prepared.renderables, [])

    async def test_rag_answer_receives_refined_query_keywords_history_and_documents(self) -> None:
        class Answerable:
            async def is_answerable(self, *, query, documents):
                return True

        class CapturingLlm:
            def __init__(self):
                self.messages = None

            async def astream(self, messages):
                self.messages = messages
                yield SimpleNamespace(content="문서 기반 답변")

        mcp = self._mcp(
            outcome="SUCCESS",
            succeeded=True,
            result={
                "data": [
                    {
                        "document_id": "doc-1",
                        "title": "RP 연결 기준",
                        "content": "RP 연결 제한 기준 문서",
                        "score": 0.99,
                    }
                ]
            },
        ).model_copy(
            update={
                "tool_name": "databricks_hybrid_search",
                "workflow_step_code": "RP_DOCUMENT_SEARCH_SECOND",
                "arguments": {
                    "query": "RP 연결 기준을 알려줘",
                    "keywords": ["RP", "연결 기준"],
                },
            }
        )
        result = self._result(
            agent_code="RP",
            detail_codes=["APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE"],
            mcp_results=[mcp],
        )
        result = replace(
            result,
            chat_history=[
                {"role": "user", "content": "RP 신청 방법을 알려줘"},
                {"role": "assistant", "content": "이전 답변"},
            ],
        )
        llm = CapturingLlm()
        service = self._service(include_details=True)
        service._answerability = Answerable()
        service._llm = llm
        service._endpoint = "test-endpoint"
        service._model = "test-model"
        service._max_retries = 0

        prepared = await service.prepare(result)
        text = await self._text(prepared)

        self.assertEqual(text, "문서 기반 답변")
        self.assertEqual(
            prepared.stream_guardrail_policy,
            "guard_each_chunk",
        )
        human_prompt = llm.messages[1].content
        self.assertIn("마스터 보정 사용자 질문", human_prompt)
        self.assertIn("현재 RP 문서 검색 질문과 키워드", human_prompt)
        self.assertIn('"테스트"', human_prompt)
        self.assertIn("RP 신청 방법을 알려줘", human_prompt)
        self.assertIn("RP 연결 제한 기준 문서", human_prompt)

    async def test_qualification_uses_its_specialized_rag_output_handler(self) -> None:
        class Answerable:
            async def is_answerable(self, *, query, documents):
                return True

        class CapturingLlm:
            def __init__(self):
                self.messages = None

            async def astream(self, messages):
                self.messages = messages
                yield SimpleNamespace(content="자격기준 전용 답변")

        mcp = self._mcp(
            outcome="SUCCESS",
            succeeded=True,
            result={
                "data": [
                    {
                        "document_id": "qualification-1",
                        "title": "신규회원 입회 기준",
                        "content": "신규회원 자격기준 문서 본문",
                        "score": 0.99,
                    }
                ]
            },
        ).model_copy(
            update={
                "tool_name": "databricks_hybrid_search",
                "arguments": {"document_number": 128174},
            }
        )
        result = self._result(
            agent_code="QUALIFICATION",
            detail_codes=["NEW_MEMBER_QUALIFICATION"],
            mcp_results=[mcp],
        )
        llm = CapturingLlm()
        service = self._service(include_details=True)
        service._answerability = Answerable()
        service._llm = llm
        service._endpoint = "test-endpoint"
        service._model = "test-model"
        service._max_retries = 0

        prepared = await service.prepare(result)
        text = await self._text(prepared)

        self.assertEqual(text, "자격기준 전용 답변")
        self.assertEqual(prepared.mode, "rag")
        self.assertEqual(
            prepared.stream_guardrail_policy,
            "guard_each_chunk",
        )
        self.assertEqual(
            prepared.source_documents[0]["document_id"],
            "qualification-1",
        )
        self.assertIn(
            "현재 자격기준 세부 시나리오 검색 질문",
            llm.messages[1].content,
        )

    async def test_multiple_qualification_details_create_one_llm_answer(self) -> None:
        class CapturingAnswerability:
            def __init__(self):
                self.call_count = 0
                self.documents = None

            async def is_answerable(self, *, query, documents):
                self.call_count += 1
                self.documents = documents
                return True

        class CapturingLlm:
            def __init__(self):
                self.call_count = 0
                self.messages = None

            async def astream(self, messages):
                self.call_count += 1
                self.messages = messages
                yield SimpleNamespace(content="통합 자격기준 답변")

        first = self._mcp(
            outcome="SUCCESS",
            succeeded=True,
            result={
                "data": [
                    {
                        "document_id": "foreigner-1",
                        "title": "외국인 기준",
                        "content": "외국인 자격기준 문서",
                        "score": 0.99,
                    }
                ]
            },
        ).model_copy(
            update={
                "request_id": "qualification-foreigner",
                "tool_name": "databricks_hybrid_search",
                "workflow_step_code": "QUALIFICATION_DOCUMENT_SEARCH",
            }
        )
        second = self._mcp(
            outcome="SUCCESS",
            succeeded=True,
            result={
                "data": [
                    {
                        "document_id": "minor-1",
                        "title": "미성년자 기준",
                        "content": "미성년자 자격기준 문서",
                        "score": 0.99,
                    }
                ]
            },
        ).model_copy(
            update={
                "request_id": "qualification-minor",
                "tool_name": "databricks_hybrid_search",
                "workflow_step_code": "QUALIFICATION_DOCUMENT_SEARCH",
            }
        )
        result = self._result(
            agent_code="QUALIFICATION",
            detail_codes=[
                "FOREIGNER_QUALIFICATION",
                "MINOR_QUALIFICATION",
            ],
            mcp_results=[first, second],
        )
        answerability = CapturingAnswerability()
        llm = CapturingLlm()
        service = self._service(include_details=True)
        service._answerability = answerability
        service._llm = llm
        service._endpoint = "test-endpoint"
        service._model = "test-model"
        service._max_retries = 0

        prepared = await service.prepare(result)
        text = await self._text(prepared)

        self.assertEqual(text, "통합 자격기준 답변")
        self.assertEqual(answerability.call_count, 1)
        self.assertEqual(llm.call_count, 1)
        self.assertEqual(len(answerability.documents), 2)
        human_prompt = llm.messages[1].content
        self.assertIn("FOREIGNER_QUALIFICATION", human_prompt)
        self.assertIn("MINOR_QUALIFICATION", human_prompt)
        self.assertIn("외국인 자격기준 문서", human_prompt)
        self.assertIn("미성년자 자격기준 문서", human_prompt)


if __name__ == "__main__":
    unittest.main()

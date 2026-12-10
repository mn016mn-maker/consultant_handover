"""TABLET 세부 시나리오의 MCP 입력·고정답변·RAG output 계약."""

import unittest
from typing import Any

from app.mcp.models import McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios import tablet
from app.mcp.scenarios.contracts import (
    ScenarioRagOutputContext,
    ScenarioRagOutputItem,
)
from app.mcp.scenarios.registry import get_scenario_handler_spec
from app.mcp.scenarios.tablet import (
    TABLET_DOCUMENT_SEARCH_STEP_CODE,
    TABLET_FAQ_DOCUMENT_ID,
    TABLET_SEARCH_COLUMNS,
    TABLET_SEARCH_DENSE_WEIGHT,
    TABLET_SEARCH_NAME,
    TABLET_SEARCH_OUTPUT_TYPE,
    TABLET_SEARCH_TOP_K,
    tablet_document_rag_output,
    tablet_document_search,
)
from app.subagents.fixed_responses import (
    get_rag_fixed_response,
    get_subagent_fixed_response,
    get_subagent_no_data_response,
)
from app.subagents.models import SubagentResult
from app.subagents.prompt_loader import SubagentPromptLoader


FAQ_BODY = "실명인증 오류가 나면 신분증을 다시 촬영하고 재시도한다."

# 고정 안내로 끝나는 세부 시나리오다. MCP를 호출하지 않는다.
FIXED_DETAIL_CODES = (
    "GREETING_MESSAGE_CONFIRMATION",
    "PASSWORD_CHANGE",
    "PASSWORD_RESET",
)


def _document(*, cnk_id: str, content: str) -> dict[str, Any]:
    """운영 검색 응답과 같은 형태의 문서 한 건.

    columns에는 cnk_cn을 요청하지만 실제 응답은 본문을 content로 돌려주고
    rank/score를 덧붙인다.
    """

    return {
        "rank": 1,
        "score": 0.93,
        "cnk_id": cnk_id,
        "content": content,
        "doc_id": TABLET_FAQ_DOCUMENT_ID,
        "orn_nm": "태블릿유치 FAQ_260826_모집인.xlsx",
        "tit_nm": "태블릿유치 FAQ",
    }


def _payload(rows: list[dict[str, Any]]) -> dict[str, Any]:
    return {"data": rows}


class RecordingExecutor:
    """MCP 호출을 기록하고 FAQ 문서 한 건을 돌려준다."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def execute(self, **kwargs: Any) -> McpExecutionResult:
        arguments = dict(kwargs["arguments"])
        step_code = str(kwargs.get("step_code") or "FINAL")
        self.calls.append({"step_code": step_code, "arguments": arguments})
        return McpExecutionResult(
            backend="fake",
            tool_name=kwargs["tool_name"],
            request_id=f"req-{len(self.calls)}",
            arguments=arguments,
            succeeded=True,
            outcome="SUCCESS",
            result=_payload([_document(cnk_id="faq-1", content=FAQ_BODY)]),
            workflow_step_code=step_code,
        )

    def arguments_for(self, step_code: str) -> dict[str, Any]:
        for call in self.calls:
            if call["step_code"] == step_code:
                return call["arguments"]
        raise AssertionError(f"호출되지 않은 step입니다: {step_code}")


def _subagent(
    *,
    detail_scenario_code: str = "TABLET_ISSUE",
    parameters: dict[str, Any] | None = None,
) -> SubagentResult:
    return SubagentResult.model_validate(
        {
            "agent_code": "TABLET",
            "prompt_version": "test",
            "scenario_code": "TABLET_SUPPORT_DOCUMENTS",
            "scenario_name": "태블릿 오류 및 접수 조작 안내",
            "detail_scenario_code": detail_scenario_code,
            "detail_scenario_name": "태블릿 오류 및 접수 조작 안내",
            "parameters": parameters
            if parameters is not None
            else {
                "rag_query": "태블릿 실명인증 오류 해결 방법",
                "keywords": ["실명인증", "오류"],
            },
        }
    )


def _context(
    *,
    executor: Any,
    detail_scenario_code: str = "TABLET_ISSUE",
    parameters: dict[str, Any] | None = None,
) -> ScenarioMcpHandlerContext:
    return ScenarioMcpHandlerContext(
        handler_code="tablet.tablet_issue.v1",
        executor=executor,
        subagent=_subagent(
            detail_scenario_code=detail_scenario_code,
            parameters=parameters,
        ),
        employee_id="S100001",
        session_id="session-1",
        thread_id="thread-1",
        request_context={"access_token": "access-token"},
        refined_query="태블릿에서 실명인증 오류가 나요",
    )


class SearchArgumentContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_arguments_match_internal_contract(self) -> None:
        executor = RecordingExecutor()
        await tablet_document_search(_context(executor=executor))
        arguments = executor.arguments_for(TABLET_DOCUMENT_SEARCH_STEP_CODE)

        self.assertEqual(
            sorted(arguments),
            [
                "columns",
                "dense_weight",
                "filter",
                "name",
                "output_type",
                "query",
                "top_k",
            ],
        )
        self.assertEqual(arguments["name"], TABLET_SEARCH_NAME)
        self.assertEqual(arguments["columns"], TABLET_SEARCH_COLUMNS)
        self.assertEqual(arguments["dense_weight"], TABLET_SEARCH_DENSE_WEIGHT)
        self.assertEqual(arguments["output_type"], TABLET_SEARCH_OUTPUT_TYPE)
        self.assertEqual(TABLET_SEARCH_OUTPUT_TYPE, "doc")
        self.assertEqual(tablet.TABLET_SEARCH_TOOL_NAME, "databricks_search_vdb")
        # doc 단위 검색이라 문서 한 건으로 고정이고 값은 문자열이다.
        self.assertEqual(TABLET_SEARCH_TOP_K, 1)
        self.assertEqual(arguments["top_k"], "1")
        self.assertIsInstance(arguments["top_k"], str)

    async def test_filter_uses_doc_id_with_faq_document(self) -> None:
        executor = RecordingExecutor()
        await tablet_document_search(_context(executor=executor))
        arguments = executor.arguments_for(TABLET_DOCUMENT_SEARCH_STEP_CODE)
        self.assertEqual(
            arguments["filter"],
            f'{{"doc_id":["{TABLET_FAQ_DOCUMENT_ID}"]}}',
        )
        self.assertNotIn("blsm_doc_id", arguments["filter"])
        self.assertEqual(TABLET_FAQ_DOCUMENT_ID, "ULD_20260002000000000001_00")

    async def test_rag_query_is_used_and_falls_back_to_refined_query(self) -> None:
        executor = RecordingExecutor()
        await tablet_document_search(_context(executor=executor))
        self.assertEqual(
            executor.arguments_for(TABLET_DOCUMENT_SEARCH_STEP_CODE)["query"],
            "태블릿 실명인증 오류 해결 방법",
        )

        fallback_executor = RecordingExecutor()
        await tablet_document_search(
            _context(
                executor=fallback_executor,
                parameters={"rag_query": "", "keywords": []},
            )
        )
        self.assertEqual(
            fallback_executor.arguments_for(TABLET_DOCUMENT_SEARCH_STEP_CODE)[
                "query"
            ],
            "태블릿에서 실명인증 오류가 나요",
        )

    async def test_unknown_detail_code_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            await tablet_document_search(
                _context(
                    executor=RecordingExecutor(),
                    detail_scenario_code="PASSWORD_RESET",
                    parameters={},
                )
            )


class _Answerability:
    def __init__(self, answerable: bool = True) -> None:
        self.answerable = answerable

    async def is_answerable(self, *, query: str, documents: Any) -> bool:
        return self.answerable


def _rag_context(
    *,
    rows: list[dict[str, Any]],
    answerability: Any = None,
    detail_scenario_code: str = "TABLET_ISSUE",
) -> ScenarioRagOutputContext:
    execution = McpExecutionResult(
        backend="fake",
        tool_name=tablet.TABLET_SEARCH_TOOL_NAME,
        request_id="faq-1",
        arguments={},
        succeeded=True,
        outcome="SUCCESS",
        result=_payload(rows),
        workflow_step_code=TABLET_DOCUMENT_SEARCH_STEP_CODE,
    )
    return ScenarioRagOutputContext(
        items=(
            ScenarioRagOutputItem(
                match_index=0,
                execution=execution,
                scenario_code="TABLET_SUPPORT_DOCUMENTS",
                detail_scenario_code=detail_scenario_code,
                query="태블릿 실명인증 오류 해결 방법",
                keywords=("실명인증",),
            ),
        ),
        agent_code="TABLET",
        master_query="태블릿에서 실명인증 오류가 나요",
        chat_history=(),
        request_user={"id": "S100001"},
        answerability=answerability or _Answerability(),
        llm=None,
        system_prompt="테스트 시스템 프롬프트",
        endpoint="test",
        model="test-model",
        max_retries=0,
    )


class RagOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_document_reaches_the_answer(self) -> None:
        output = await tablet_document_rag_output(
            _rag_context(rows=[_document(cnk_id="faq-1", content=FAQ_BODY)])
        )
        self.assertEqual(
            [item["document_id"] for item in output.source_documents],
            ["faq-1"],
        )
        self.assertEqual(output.metadata["documentCount"], 1)
        self.assertEqual(output.metadata["documentId"], TABLET_FAQ_DOCUMENT_ID)

    async def test_cnk_cn_body_is_still_read_as_fallback(self) -> None:
        output = await tablet_document_rag_output(
            _rag_context(
                rows=[
                    {
                        "cnk_id": "faq-legacy",
                        "doc_id": TABLET_FAQ_DOCUMENT_ID,
                        "tit_nm": "태블릿유치 FAQ",
                        "orn_nm": "태블릿유치 FAQ.xlsx",
                        "cnk_cn": FAQ_BODY,
                    }
                ]
            )
        )
        self.assertEqual(
            [item["document_id"] for item in output.source_documents],
            ["faq-legacy"],
        )

    async def test_empty_document_body_returns_fixed_answer(self) -> None:
        output = await tablet_document_rag_output(
            _rag_context(rows=[_document(cnk_id="faq-empty", content="")])
        )
        self.assertEqual(
            output.answer,
            get_rag_fixed_response("TABLET", "NO_DOCUMENTS"),
        )

    async def test_none_result_returns_fixed_answer(self) -> None:
        context = _rag_context(rows=[_document(cnk_id="faq-1", content=FAQ_BODY)])
        context.items[0].execution.result = None
        output = await tablet_document_rag_output(context)
        self.assertEqual(
            output.answer,
            get_rag_fixed_response("TABLET", "NO_DOCUMENTS"),
        )

    async def test_not_answerable_returns_fixed_answer(self) -> None:
        output = await tablet_document_rag_output(
            _rag_context(
                rows=[_document(cnk_id="faq-1", content=FAQ_BODY)],
                answerability=_Answerability(False),
            )
        )
        self.assertEqual(
            output.answer,
            get_rag_fixed_response("TABLET", "NOT_ANSWERABLE"),
        )

    async def test_unknown_detail_code_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            await tablet_document_rag_output(
                _rag_context(
                    rows=[_document(cnk_id="faq-1", content=FAQ_BODY)],
                    detail_scenario_code="PASSWORD_CHANGE",
                )
            )


class FixedResponseTests(unittest.TestCase):
    def test_three_details_answer_without_mcp(self) -> None:
        for detail_code in FIXED_DETAIL_CODES:
            with self.subTest(detail_code=detail_code):
                response = get_subagent_fixed_response("TABLET", detail_code)
                self.assertIsNotNone(response)
                assert response is not None
                self.assertTrue(response.default_message.strip())
                # 고정답변 detail은 MCP handler를 등록하지 않는다.
                self.assertIsNone(
                    get_scenario_handler_spec("TABLET", detail_code)
                )

    def test_password_reset_branches_only_for_composite(self) -> None:
        response = get_subagent_fixed_response("TABLET", "PASSWORD_RESET")
        assert response is not None
        self.assertEqual(
            response.message_for("13"),
            "로그인 화면에서 '비밀번호 초기화'버튼을 눌러서 진행해주세요",
        )
        for code in ("10", "11", "12", "", None):
            with self.subTest(code=code):
                self.assertEqual(
                    response.message_for(code),
                    "비밀번호 초기화는 지점으로 문의 부탁드립니다.",
                )

    def test_no_data_answer_is_registered(self) -> None:
        response = get_subagent_no_data_response("TABLET", "TABLET_ISSUE")
        self.assertEqual(
            response.default_message,
            get_rag_fixed_response("TABLET", "NO_DOCUMENTS"),
        )


class RegistrationTests(unittest.TestCase):
    def test_registry_binds_tablet_rag_handlers(self) -> None:
        spec = get_scenario_handler_spec("TABLET", "TABLET_ISSUE")
        self.assertIsNotNone(spec)
        assert spec is not None
        self.assertIs(spec.handler, tablet.tablet_document_search)
        self.assertIs(
            spec.rag_output_handler,
            tablet.tablet_document_rag_output,
        )
        self.assertIsNone(spec.output_handler)

    def test_tablet_subagent_is_enabled_with_main_scenario_files(self) -> None:
        bundle = SubagentPromptLoader().load_all().get("TABLET")
        self.assertIsNotNone(bundle)
        assert bundle is not None
        self.assertEqual(
            list(bundle.manifest["prompt_files"]),
            [
                "scenarios/01_tablet_issue.md",
                "scenarios/02_greeting_message_confirmation.md",
                "scenarios/03_password_management.md",
                "system.md",
            ],
        )
        detail_codes = {
            str(detail["code"])
            for scenario in bundle.manifest["scenarios"]
            for detail in scenario["details"]
        }
        self.assertEqual(
            detail_codes,
            {"TABLET_ISSUE", *FIXED_DETAIL_CODES},
        )

    def test_only_tablet_issue_uses_parameters(self) -> None:
        bundle = SubagentPromptLoader().load_one(directory="tablet")
        parameters_by_detail = {
            str(detail["code"]): list(detail.get("parameters", []))
            for scenario in bundle.manifest["scenarios"]
            for detail in scenario["details"]
        }
        self.assertEqual(
            parameters_by_detail["TABLET_ISSUE"],
            ["rag_query", "keywords"],
        )
        for detail_code in FIXED_DETAIL_CODES:
            with self.subTest(detail_code=detail_code):
                self.assertEqual(parameters_by_detail[detail_code], [])


if __name__ == "__main__":
    unittest.main()

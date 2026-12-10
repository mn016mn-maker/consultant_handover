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
    TABLET_DOCUMENT_CHARACTER_THRESHOLD,
    TABLET_FIRST_SEARCH_NUM_RESULTS,
    TABLET_FIRST_SEARCH_OUTPUT_TYPE,
    TABLET_SECOND_SEARCH_NUM_RESULTS,
    TABLET_SECOND_SEARCH_OUTPUT_TYPE,
    tablet_document_search,
    tablet_rag_output,
    tablet_second_search_decision,
)
from app.subagents.fixed_responses import (
    get_rag_fixed_response,
    get_subagent_fixed_response,
    get_subagent_no_data_response,
)
from app.subagents.models import SubagentResult
from app.subagents.prompt_loader import SubagentPromptLoader


FAQ_BODY = "실명인증 오류가 나면 신분증을 다시 촬영하고 재시도한다."
FAQ_DOCUMENT_ID = "ULD_20260002000000000001_00"
FIRST_STEP = "TABLET_DOCUMENT_SEARCH"
SECOND_STEP = "TABLET_DOCUMENT_SEARCH_SECOND"

# 고정 안내로 끝나는 세부 시나리오다. MCP를 호출하지 않는다.
FIXED_DETAIL_CODES = (
    "GREETING_MESSAGE_CONFIRMATION",
    "PASSWORD_CHANGE",
    "PASSWORD_RESET",
)


def _document(
    *, cnk_id: str, content: str, score: float = 0.93
) -> dict[str, Any]:
    """운영 검색 응답과 같은 형태의 문서 한 건."""

    return {
        "rank": 1,
        "score": score,
        "cnk_id": cnk_id,
        "content": content,
        "doc_id": FAQ_DOCUMENT_ID,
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
    rag_search_pass: str = "FIRST",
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
        rag_search_pass=rag_search_pass,
    )


class SearchArgumentContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_first_search_arguments_match_internal_contract(self) -> None:
        executor = RecordingExecutor()
        await tablet_document_search(_context(executor=executor))
        arguments = executor.arguments_for(FIRST_STEP)

        self.assertEqual(
            arguments,
            {
                "name": "msl001_search_hybrid",
                "query": "태블릿 실명인증 오류 해결 방법",
                "columns": "cnk_id, doc_id, tit_nm, orn_nm, cnk_cn",
                "top_k": TABLET_FIRST_SEARCH_NUM_RESULTS,
                "dense_weight": 0.5,
                "filter": f'{{"doc_id":["{FAQ_DOCUMENT_ID}"]}}',
                "output_type": TABLET_FIRST_SEARCH_OUTPUT_TYPE,
            },
        )
        self.assertIsInstance(arguments["top_k"], int)
        self.assertIsInstance(arguments["dense_weight"], float)

    async def test_second_search_uses_second_step_and_payload(self) -> None:
        executor = RecordingExecutor()
        execution = await tablet_document_search(
            _context(executor=executor, rag_search_pass="SECOND")
        )
        arguments = executor.arguments_for(SECOND_STEP)
        self.assertEqual(execution.workflow_step_code, SECOND_STEP)
        self.assertEqual(arguments["top_k"], TABLET_SECOND_SEARCH_NUM_RESULTS)
        self.assertEqual(
            arguments["output_type"], TABLET_SECOND_SEARCH_OUTPUT_TYPE
        )

    async def test_rag_query_is_used_and_falls_back_to_refined_query(self) -> None:
        fallback_executor = RecordingExecutor()
        await tablet_document_search(
            _context(
                executor=fallback_executor,
                parameters={"rag_query": "", "keywords": []},
            )
        )
        self.assertEqual(
            fallback_executor.arguments_for(FIRST_STEP)["query"],
            "태블릿에서 실명인증 오류가 나요",
        )

    async def test_unknown_detail_code_uses_default_document(self) -> None:
        executor = RecordingExecutor()
        await tablet_document_search(
            _context(
                executor=executor,
                detail_scenario_code="PASSWORD_RESET",
                parameters={},
            )
        )
        self.assertEqual(
            executor.arguments_for(FIRST_STEP)["filter"],
            f'{{"doc_id":["{FAQ_DOCUMENT_ID}"]}}',
        )


def _execution(
    rows: list[dict[str, Any]] | None,
    *,
    step_code: str = FIRST_STEP,
    succeeded: bool = True,
) -> McpExecutionResult:
    return McpExecutionResult(
        backend="fake",
        tool_name="databricks_search_vdb",
        request_id="req-1",
        arguments={},
        succeeded=succeeded,
        outcome="SUCCESS" if succeeded else "ERROR",
        result=_payload(rows) if rows is not None else None,
        workflow_step_code=step_code,
    )


class SecondSearchDecisionTests(unittest.TestCase):
    def test_long_first_result_requests_second_search(self) -> None:
        long_body = "가" * (TABLET_DOCUMENT_CHARACTER_THRESHOLD + 1)
        decision = tablet_second_search_decision(
            [("TABLET_ISSUE", _execution([_document(cnk_id="a", content=long_body)]))]
        )
        self.assertTrue(decision["should_search_again"])
        self.assertEqual(
            decision["total_character_count"],
            TABLET_DOCUMENT_CHARACTER_THRESHOLD + 1,
        )

    def test_short_or_second_or_failed_result_stops(self) -> None:
        long_body = "가" * (TABLET_DOCUMENT_CHARACTER_THRESHOLD + 1)
        cases = {
            "short": _execution([_document(cnk_id="a", content=FAQ_BODY)]),
            "second": _execution(
                [_document(cnk_id="a", content=long_body)], step_code=SECOND_STEP
            ),
            "failed": _execution(
                [_document(cnk_id="a", content=long_body)], succeeded=False
            ),
            "none": _execution(None),
        }
        for name, execution in cases.items():
            with self.subTest(name=name):
                decision = tablet_second_search_decision(
                    [("TABLET_ISSUE", execution)]
                )
                self.assertFalse(decision["should_search_again"])


class _Answerability:
    def __init__(self, answerable: bool = True) -> None:
        self.answerable = answerable
        self.called = False

    async def is_answerable(self, *, query: str, documents: Any) -> bool:
        self.called = True
        return self.answerable


class _FakeChunk:
    def __init__(self, content: str) -> None:
        self.content = content


class _FakeLlm:
    def __init__(self) -> None:
        self.messages: Any = None

    async def astream(self, messages: Any):
        self.messages = messages
        for piece in ("실명인증 ", "재시도"):
            yield _FakeChunk(piece)


def _rag_context(
    *,
    rows: list[dict[str, Any]],
    answerability: Any = None,
    detail_scenario_code: str = "TABLET_ISSUE",
    llm: Any = None,
) -> ScenarioRagOutputContext:
    return ScenarioRagOutputContext(
        items=(
            ScenarioRagOutputItem(
                match_index=0,
                execution=_execution(rows),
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
        llm=llm,
        system_prompt="테스트 시스템 프롬프트",
        endpoint="test",
        model="test-model",
        max_retries=0,
    )


class RagOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_document_reaches_the_answer(self) -> None:
        llm = _FakeLlm()
        output = await tablet_rag_output(
            _rag_context(
                rows=[_document(cnk_id="faq-1", content=FAQ_BODY)], llm=llm
            )
        )
        self.assertEqual(
            [item["document_id"] for item in output.source_documents],
            [FAQ_DOCUMENT_ID],
        )
        self.assertEqual(output.metadata["documentCount"], 1)
        self.assertEqual(output.metadata["searchPass"], "FIRST")
        answer = "".join([chunk async for chunk in output.answer])
        self.assertEqual(answer, "실명인증 재시도")
        self.assertIn(FAQ_BODY, llm.messages[1].content)
        self.assertEqual(llm.messages[0].content, "테스트 시스템 프롬프트")

    async def test_cnk_cn_body_and_html_are_read(self) -> None:
        output = await tablet_rag_output(
            _rag_context(
                rows=[
                    {
                        "score": 0.9,
                        "doc_id": FAQ_DOCUMENT_ID,
                        "tit_nm": "태블릿유치 FAQ",
                        "cnk_cn": "<p>실명인증<br>오류</p>",
                    }
                ]
            )
        )
        self.assertEqual(output.source_documents[0]["content"], "실명인증\n오류")

    async def test_low_score_or_empty_body_returns_fixed_answer(self) -> None:
        for rows in (
            [_document(cnk_id="faq-low", content=FAQ_BODY, score=0.5)],
            [_document(cnk_id="faq-empty", content="")],
        ):
            with self.subTest(rows=rows):
                output = await tablet_rag_output(_rag_context(rows=rows))
                self.assertEqual(output.answer, tablet._NO_DOCUMENTS_ANSWER)
                self.assertEqual(
                    output.metadata, {"reason": "no_retrieval_documents"}
                )

    async def test_answerability_check_follows_switch(self) -> None:
        answerability = _Answerability(False)
        original = tablet.TABLET_ANSWERABILITY_CHECK_ENABLED
        try:
            tablet.TABLET_ANSWERABILITY_CHECK_ENABLED = True
            output = await tablet_rag_output(
                _rag_context(
                    rows=[_document(cnk_id="faq-1", content=FAQ_BODY)],
                    answerability=answerability,
                )
            )
            self.assertEqual(output.answer, tablet._NOT_ANSWERABLE_ANSWER)

            tablet.TABLET_ANSWERABILITY_CHECK_ENABLED = False
            answerability.called = False
            output = await tablet_rag_output(
                _rag_context(
                    rows=[_document(cnk_id="faq-1", content=FAQ_BODY)],
                    answerability=answerability,
                )
            )
            self.assertFalse(answerability.called)
            self.assertNotEqual(output.answer, tablet._NOT_ANSWERABLE_ANSWER)
        finally:
            tablet.TABLET_ANSWERABILITY_CHECK_ENABLED = original

    async def test_unknown_detail_code_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            await tablet_rag_output(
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
            tablet.tablet_rag_output,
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

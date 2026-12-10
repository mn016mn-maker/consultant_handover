"""PRODUCT_GUIDE 카드상품 조회의 MCP 입력·RAG output 계약과 고객 QA 시나리오.

``tests/fixtures/product_guide_qa.csv``는 고객 QA 시트 38행을 서브에이전트가 고를
detail·추출 파라미터와 기대 도구 인자로 옮긴 것이다. 같은 저장소에
``MCP_server``가 있으면 실제 ``search_card_product``(합성 카탈로그)까지 돌려 답변 근거가
답변 LLM 입력에 들어가는지 끝까지 확인한다.
"""

import asyncio
import csv
import json
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

from app.mcp.models import MCP_SAFE_ERROR_MESSAGE, McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios import product_guide
from app.mcp.scenarios.contracts import (
    ScenarioRagOutputContext,
    ScenarioRagOutputItem,
)
from app.mcp.scenarios.product_guide import (
    PRODUCT_GUIDE_ANSWER_TYPES,
    PRODUCT_SEARCH_RETRY_STEP_CODE,
    PRODUCT_SEARCH_STEP_CODE,
    PRODUCT_SEARCH_TOOL_NAME,
    build_search_arguments,
    product_guide_card_search,
    product_guide_rag_output,
)
from app.mcp.scenarios.registry import get_scenario_handler_spec
from app.subagents.fixed_responses import get_rag_fixed_response
from app.subagents.models import SubagentResult
from app.subagents.prompt_loader import SubagentPromptLoader

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "product_guide_qa.csv"
MCP_SERVER_ROOT = Path(__file__).resolve().parents[2] / "MCP_server"

OK_PAYLOAD = {
    "조회성공": True,
    "조회상태": "정상",
    "조회조건": {"카드명": ["달달할인카드"]},
    "카드총건수": 1,
    "카드": [
        {
            "번호": 1,
            "카드명": "삼성카드 달달할인",
            "연회비": {"본인 해외겸용": "20,000원 (비자(VISA))"},
            "발급가능브랜드": ["비자(VISA)", "국내용(LOCAL)"],
            "가족카드발급": "발급 가능",
            "연결혜택": ["관리비 할인"],
        }
    ],
    "혜택": [
        {
            "혜택명": "관리비 할인",
            "본문": "아파트 관리비 10% 할인. 전월실적 30만원 이상 시 제공.",
            "연결카드": ["삼성카드 달달할인"],
        }
    ],
}


def _qa_rows() -> list[dict[str, str]]:
    with open(FIXTURE, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _execution(result: Any, *, arguments: dict[str, Any] | None = None) -> McpExecutionResult:
    return McpExecutionResult(
        backend="fake",
        tool_name=PRODUCT_SEARCH_TOOL_NAME,
        request_id="req-1",
        arguments=arguments or {},
        succeeded=True,
        outcome="SUCCESS",
        result=result,
        workflow_step_code=PRODUCT_SEARCH_STEP_CODE,
    )


class RecordingExecutor:
    def __init__(self, result: Any = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.result = result if result is not None else OK_PAYLOAD

    async def execute(self, **kwargs: Any) -> McpExecutionResult:
        arguments = dict(kwargs["arguments"])
        self.calls.append(
            {
                "tool_name": kwargs["tool_name"],
                "step_code": kwargs.get("step_code"),
                "arguments": arguments,
            }
        )
        return _execution(json.loads(json.dumps(self.result)), arguments=arguments)


def _subagent(detail: str, parameters: dict[str, Any]) -> SubagentResult:
    return SubagentResult.model_validate(
        {
            "agent_code": "PRODUCT_GUIDE",
            "prompt_version": "test",
            "scenario_code": "PRODUCT_GUIDE_DOCUMENTS",
            "scenario_name": "카드 상품 안내 문서 조회",
            "detail_scenario_code": detail,
            "detail_scenario_name": PRODUCT_GUIDE_ANSWER_TYPES[detail],
            "parameters": parameters,
        }
    )


def _handler_context(executor: Any, detail: str, parameters: dict[str, Any]):
    return ScenarioMcpHandlerContext(
        handler_code=f"product_guide.{detail.lower()}.v1",
        executor=executor,
        subagent=_subagent(detail, parameters),
        employee_id="S100001",
        session_id="session-1",
        thread_id="thread-1",
        request_context={},
        refined_query="보정된 질문",
    )


def _item(
    result: Any,
    *,
    detail: str = "CARD_ANNUAL_FEE",
    parameters: dict[str, Any] | None = None,
    index: int = 0,
) -> ScenarioRagOutputItem:
    return ScenarioRagOutputItem(
        match_index=index,
        execution=_execution(result, arguments={"query": "q"}),
        scenario_code="PRODUCT_GUIDE_DOCUMENTS",
        detail_scenario_code=detail,
        query="세부 질문",
        keywords=("달달할인",),
        parameters=parameters or {},
    )


class FakeLlm:
    def __init__(self) -> None:
        self.messages: list[Any] = []

    async def astream(self, messages: list[Any]):
        self.messages = messages
        for chunk in ("삼성카드 달달할인 ", "연회비는 20,000원입니다."):
            yield type("Chunk", (), {"content": chunk})()


def _rag_context(items: list[ScenarioRagOutputItem], llm: Any = None):
    return ScenarioRagOutputContext(
        items=tuple(items),
        agent_code="PRODUCT_GUIDE",
        master_query="달달할인카드 연회비 얼마야?",
        chat_history=(),
        request_user={},
        answerability=None,
        llm=llm,
        system_prompt="공통 RAG 규칙",
        endpoint="",
        model="",
        max_retries=0,
    )


async def _collect(answer: Any) -> str:
    if isinstance(answer, str):
        return answer
    return "".join([chunk async for chunk in answer])


class ManifestAndRegistryTests(unittest.TestCase):
    def test_every_detail_has_the_shared_rag_handler(self) -> None:
        bundle = SubagentPromptLoader().load_all()["PRODUCT_GUIDE"]
        details = {
            detail["code"]
            for scenario in bundle.manifest["scenarios"]
            for detail in scenario["details"]
        }
        self.assertEqual(details, set(PRODUCT_GUIDE_ANSWER_TYPES))
        for detail in details:
            spec = get_scenario_handler_spec("PRODUCT_GUIDE", detail)
            self.assertIsNotNone(spec, detail)
            self.assertIs(spec.handler, product_guide_card_search)
            self.assertIs(spec.rag_output_handler, product_guide_rag_output)

    def test_answer_prompt_has_every_qa_answer_type(self) -> None:
        prompts = product_guide.load_product_guide_detail_prompts()
        self.assertEqual(set(prompts), set(PRODUCT_GUIDE_ANSWER_TYPES))
        for detail, body in prompts.items():
            self.assertTrue(body.startswith(f"# {detail} 답변 작성"), detail)
            self.assertIn("카드명후보", body)
        prompt = product_guide.product_guide_answer_prompt(list(PRODUCT_GUIDE_ANSWER_TYPES))
        self.assertIn("카드명후보", prompt)


class SearchArgumentTests(unittest.IsolatedAsyncioTestCase):
    def test_qa_fixture_covers_the_customer_sheet(self) -> None:
        rows = _qa_rows()
        self.assertEqual(len(rows), 38)
        self.assertEqual(
            {row["detail_scenario_code"] for row in rows},
            set(PRODUCT_GUIDE_ANSWER_TYPES) - {"CARD_PRODUCT_GUIDE_SEARCH"},
        )

    def test_qa_rows_map_to_the_expected_tool_arguments(self) -> None:
        for row in _qa_rows():
            with self.subTest(row=row["번호"]):
                arguments = build_search_arguments(
                    row["detail_scenario_code"],
                    json.loads(row["서브에이전트파라미터"]),
                    fallback_query="",
                )
                expected = json.loads(row["도구인자"])
                self.assertEqual(arguments["query"], row["질문"])
                self.assertEqual(arguments["card_names"], expected.get("card_names", []))
                self.assertEqual(
                    arguments["benefit_keywords"],
                    expected.get("benefit_keywords", []),
                )
                self.assertEqual(
                    arguments["all_benefits"],
                    expected.get("all_benefits", False),
                )

    def test_scope_is_fixed_by_detail_not_by_llm_flags(self) -> None:
        # 연회비 질문에 혜택어가 섞여 와도 혜택 검색을 하지 않는다.
        fee = build_search_arguments(
            "CARD_ANNUAL_FEE",
            {"card_names": ["A"], "benefit_keywords": ["주유"], "fee_max": "0"},
            fallback_query="q",
        )
        self.assertEqual(fee["benefit_keywords"], [])
        self.assertNotIn("fee_max", fee)
        # 대상카드는 카드명을 쓰지 않고 연회비 조건을 Filter 로 건다.
        target = build_search_arguments(
            "BENEFIT_TARGET_CARDS",
            {
                "card_names": ["A"],
                "benefit_keywords": ["커피", "주유"],
                "benefit_match": "ANY",
                "fee_max": "20000",
                "fee_holder": "FAMILY",
                "fee_market": "DOMESTIC",
            },
            fallback_query="q",
        )
        self.assertEqual(target["card_names"], [])
        self.assertEqual(target["benefit_match"], "하나라도")
        self.assertEqual(target["fee_max"], 20000)
        self.assertEqual((target["fee_holder"], target["fee_market"]), ("가족", "국내전용"))

    def test_comparison_and_fee_sort_arguments(self) -> None:
        compare = build_search_arguments(
            "CARD_PRODUCT_GUIDE_SEARCH",
            {"card_names": ["A", "B"]},
            fallback_query="A와 B 비교",
        )
        self.assertTrue(compare["all_benefits"])
        self.assertEqual(compare["query"], "A와 B 비교")
        cheapest = build_search_arguments(
            "CARD_PRODUCT_GUIDE_SEARCH",
            {"fee_order": "ASC", "extreme_only": "YES", "fee_min": "abc"},
            fallback_query="제일 싼 카드",
        )
        self.assertEqual(cheapest["fee_order"], "낮은순")
        self.assertTrue(cheapest["extreme_only"])
        self.assertNotIn("fee_min", cheapest)
        self.assertFalse(cheapest["all_benefits"])

    def test_unknown_detail_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            build_search_arguments("UNKNOWN", {}, fallback_query="q")

    async def test_handler_calls_the_product_tool_once(self) -> None:
        executor = RecordingExecutor()
        await product_guide_card_search(
            _handler_context(executor, "CARD_BENEFIT_GUIDE", {"card_names": ["A"]})
        )
        self.assertEqual(len(executor.calls), 1)
        call = executor.calls[0]
        self.assertEqual(call["tool_name"], "search_card_product")
        self.assertEqual(call["step_code"], PRODUCT_SEARCH_STEP_CODE)
        self.assertEqual(call["arguments"]["query"], "보정된 질문")
        self.assertTrue(call["arguments"]["all_benefits"])


class RagOutputTests(unittest.IsolatedAsyncioTestCase):
    async def test_card_name_clarification_lists_candidates_without_llm(self) -> None:
        llm = FakeLlm()
        payload = {
            "조회성공": True,
            "조회상태": "확인필요",
            "카드": [],
            "카드명후보": ["대한항공 스카이패스 카드", "삼성 iD ON 카드"],
        }
        output = await product_guide_rag_output(_rag_context([_item(payload)], llm))
        answer = await _collect(output.answer)
        self.assertTrue(
            answer.startswith(get_rag_fixed_response("PRODUCT_GUIDE", "CARD_NAME_CLARIFICATION"))
        )
        self.assertIn("1. 대한항공 스카이패스 카드", answer)
        self.assertIn("2. 삼성 iD ON 카드", answer)
        self.assertEqual(llm.messages, [])
        self.assertEqual(output.source_documents, [])

    async def test_no_results_relays_the_notice(self) -> None:
        payload = {"조회성공": True, "조회상태": "결과없음", "안내": "조건에 맞는 카드가 없습니다.", "카드": []}
        output = await product_guide_rag_output(_rag_context([_item(payload)], FakeLlm()))
        self.assertEqual(output.answer, "조건에 맞는 카드가 없습니다.")

    async def test_tool_error_becomes_the_safe_error_answer(self) -> None:
        payload = {"error": {"error_code": "PRODUCT_SEARCH_SEARCH_FAILED", "msg": "x", "retryable": True}}
        output = await product_guide_rag_output(_rag_context([_item(payload)], FakeLlm()))
        self.assertEqual(output.answer, MCP_SAFE_ERROR_MESSAGE)

    async def test_llm_answer_gets_product_rules_type_and_hints(self) -> None:
        llm = FakeLlm()
        output = await product_guide_rag_output(
            _rag_context(
                [
                    _item(
                        OK_PAYLOAD,
                        detail="CARD_BRAND_AVAILABILITY",
                        parameters={"card_names": ["달달할인카드"], "benefit_method": "DISCOUNT"},
                    )
                ],
                llm,
            )
        )
        answer = await _collect(output.answer)
        self.assertEqual(answer, "삼성카드 달달할인 연회비는 20,000원입니다.")
        system, human = llm.messages[0].content, llm.messages[1].content
        self.assertTrue(system.startswith("공통 RAG 규칙"))
        self.assertIn("# CARD_BRAND_AVAILABILITY 답변 작성", system)
        self.assertNotIn("# CARD_ANNUAL_FEE 답변 작성", system)
        self.assertIn('"답변유형": "로고 문의"', human)
        self.assertIn('"benefit_method": "DISCOUNT"', human)
        self.assertIn("비자(VISA)", human)
        titles = [document["title"] for document in output.source_documents]
        self.assertEqual(titles, ["삼성카드 달달할인", "관리비 할인"])

    async def test_scenario_prompt_is_not_appended_twice(self) -> None:
        llm = FakeLlm()
        loaded = product_guide.product_guide_answer_prompt(["CARD_ANNUAL_FEE"])
        context = _rag_context([_item(OK_PAYLOAD)], llm)
        context = type(context)(**{**context.__dict__, "system_prompt": f"공통 규칙\n\n{loaded}"})
        await _collect((await product_guide_rag_output(context)).answer)
        self.assertEqual(llm.messages[0].content.count("# CARD_ANNUAL_FEE 답변 작성"), 1)

    async def test_partial_clarification_still_answers_with_llm(self) -> None:
        llm = FakeLlm()
        clarification = {"조회성공": True, "조회상태": "확인필요", "카드": [], "카드명후보": ["X"]}
        output = await product_guide_rag_output(
            _rag_context(
                [_item(OK_PAYLOAD), _item(clarification, detail="FAMILY_CARD_AVAILABILITY", index=1)],
                llm,
            )
        )
        await _collect(output.answer)
        self.assertEqual(len(llm.messages), 2)


_MCP_RUNNER = """
import asyncio, json, sys
import config
config.LOCAL_MODE = True
from service import mcp
calls = json.load(sys.stdin)
results = [asyncio.run(mcp.call_tool("search_card_product", args)) for args in calls]
json.dump(results, sys.stdout, ensure_ascii=False)
"""


def _run_mcp_tool(calls: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """저장소의 MCP_server 도구를 LOCAL_MODE(합성 카탈로그)로 별도 프로세스에서 부른다.

    Agent 와 MCP_server 는 둘 다 최상위 ``app`` 패키지를 쓰는 별도 배포 단위라 같은
    프로세스에서 import 하지 않는다.
    """

    if not (MCP_SERVER_ROOT / "service.py").exists():
        return None
    completed = subprocess.run(
        [sys.executable, "-c", _MCP_RUNNER],
        cwd=MCP_SERVER_ROOT,
        input=json.dumps(calls, ensure_ascii=False),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    if completed.returncode != 0:
        if "ModuleNotFoundError" in completed.stderr:
            return None
        raise AssertionError(completed.stderr)
    return json.loads(completed.stdout)


NEEDS_CLARIFICATION_PAYLOAD = {
    "조회성공": True,
    "조회상태": "확인필요",
    "안내": "아래 후보 중 어느 카드인지 알려 주세요.",
    "카드총건수": 0,
    "카드": [],
    "카드명후보": ["THE 1(스카이패스)", "THE 1 SFC(스카이패스)", "THE iD. TITANIUM"],
}


class SequenceExecutor:
    """호출 순서대로 정해 둔 결과를 돌려주는 가짜 MCP 실행기."""

    def __init__(self, *results: Any) -> None:
        self.results = list(results)
        self.calls: list[dict[str, Any]] = []

    async def execute(self, **kwargs: Any) -> McpExecutionResult:
        arguments = dict(kwargs["arguments"])
        self.calls.append({"step_code": kwargs.get("step_code"), "arguments": arguments})
        result = self.results[min(len(self.calls), len(self.results)) - 1]
        return _execution(json.loads(json.dumps(result)), arguments=arguments)


class FakeSelector:
    def __init__(self, title: str | None) -> None:
        self.title = title
        self.calls: list[dict[str, Any]] = []

    async def select(self, **kwargs: Any) -> str | None:
        self.calls.append(kwargs)
        return self.title


class CardNameRetryTests(unittest.IsolatedAsyncioTestCase):
    """GENOS product_search/1.10 — 확인필요면 같은 카드를 다르게 적은 후보 제목으로 한 번 재조회."""

    def tearDown(self) -> None:
        product_guide.configure_card_name_candidate_selector(None)

    async def _run(self, selector: Any, *results: Any, card_names=("더 원", "THE 1")):
        product_guide.configure_card_name_candidate_selector(selector)
        executor = SequenceExecutor(*results)
        context = _handler_context(
            executor, "CARD_ANNUAL_FEE", {"card_names": list(card_names)}
        )
        terminal = await product_guide_card_search(context)
        return executor, terminal

    async def test_a_single_matching_candidate_is_re_queried_verbatim_once(self) -> None:
        selector = FakeSelector("THE 1(스카이패스)")
        executor, terminal = await self._run(selector, NEEDS_CLARIFICATION_PAYLOAD, OK_PAYLOAD)
        self.assertEqual(len(executor.calls), 2)
        first, second = executor.calls
        self.assertEqual(first["arguments"]["card_names"], ["더 원", "THE 1"])
        self.assertEqual(second["step_code"], PRODUCT_SEARCH_RETRY_STEP_CODE)
        self.assertEqual(second["arguments"]["card_names"], ["THE 1(스카이패스)"])
        self.assertEqual(
            {k: v for k, v in second["arguments"].items() if k != "card_names"},
            {k: v for k, v in first["arguments"].items() if k != "card_names"},
        )
        self.assertEqual(terminal.workflow_step_code, PRODUCT_SEARCH_RETRY_STEP_CODE)
        self.assertEqual(terminal.result["조회상태"], "정상")
        self.assertEqual(
            selector.calls[0]["candidates"], NEEDS_CLARIFICATION_PAYLOAD["카드명후보"]
        )
        self.assertEqual(selector.calls[0]["card_names"], ["더 원", "THE 1"])

    async def test_still_unclear_after_the_retry_does_not_call_again(self) -> None:
        executor, terminal = await self._run(
            FakeSelector("THE 1(스카이패스)"),
            NEEDS_CLARIFICATION_PAYLOAD,
            NEEDS_CLARIFICATION_PAYLOAD,
        )
        self.assertEqual(len(executor.calls), 2)
        self.assertEqual(terminal.result["조회상태"], "확인필요")

    async def test_no_single_candidate_asks_back_without_retry(self) -> None:
        executor, terminal = await self._run(FakeSelector(None), NEEDS_CLARIFICATION_PAYLOAD)
        self.assertEqual(len(executor.calls), 1)
        self.assertEqual(terminal.workflow_step_code, PRODUCT_SEARCH_STEP_CODE)

    async def test_a_title_outside_the_candidates_is_never_queried(self) -> None:
        executor, _ = await self._run(FakeSelector("THE ONE"), NEEDS_CLARIFICATION_PAYLOAD)
        self.assertEqual(len(executor.calls), 1)

    async def test_without_a_selector_it_asks_back_as_before(self) -> None:
        executor, _ = await self._run(None, NEEDS_CLARIFICATION_PAYLOAD)
        self.assertEqual(len(executor.calls), 1)

    async def test_a_confirmed_card_never_asks_the_selector(self) -> None:
        selector = FakeSelector("THE 1(스카이패스)")
        executor, _ = await self._run(selector, OK_PAYLOAD)
        self.assertEqual(len(executor.calls), 1)
        self.assertEqual(selector.calls, [])

    async def test_a_failed_retry_falls_back_to_the_candidate_question(self) -> None:
        error = {"error": {"error_code": "PRODUCT_SEARCH_SEARCH_FAILED", "message": "x"}}
        executor, terminal = await self._run(
            FakeSelector("THE 1(스카이패스)"), NEEDS_CLARIFICATION_PAYLOAD, error
        )
        self.assertEqual(len(executor.calls), 2)
        self.assertEqual(terminal.workflow_step_code, PRODUCT_SEARCH_STEP_CODE)
        self.assertEqual(terminal.result["조회상태"], "확인필요")

    async def test_the_answer_request_says_which_title_was_re_queried(self) -> None:
        execution = _execution(
            OK_PAYLOAD, arguments={"query": "q", "card_names": ["THE 1(스카이패스)"]}
        ).model_copy(update={"workflow_step_code": PRODUCT_SEARCH_RETRY_STEP_CODE})
        item = ScenarioRagOutputItem(
            match_index=0,
            execution=execution,
            scenario_code="PRODUCT_GUIDE_DOCUMENTS",
            detail_scenario_code="CARD_ANNUAL_FEE",
            query="더 원 연회비",
            keywords=("더 원",),
            parameters={"card_names": ["더 원", "THE 1"]},
        )
        llm = FakeLlm()
        output = await product_guide_rag_output(_rag_context([item], llm))
        await _collect(output.answer)
        human = llm.messages[1].content
        self.assertIn('"카드명재조회"', human)
        self.assertIn('"재조회카드명": ["THE 1(스카이패스)"]', human)
        self.assertIn('"질문카드명": ["더 원", "THE 1"]', human)
        self.assertIn("카드명재조회", llm.messages[0].content)

    def test_selector_is_not_created_without_a_genos_token(self) -> None:
        settings = type("S", (), {"genos_bearer_token": None})()
        self.assertIsNone(product_guide.create_card_name_candidate_selector(settings))


PARTIAL_PAYLOAD = {
    **OK_PAYLOAD,
    "조회상태": "일부확인",
    "안내": "일부 카드명은 정확히 일치하는 상품을 찾지 못했습니다.",
    "카드명후보": ["삼성카드 달달할인", "삼성 iD ON 카드"],
    "확인필요카드명": ["Samsung Fire & Marine Samsung card"],
}


class SearchOnlyCardNameTests(unittest.IsolatedAsyncioTestCase):
    """서브가 붙인 영문 표기만 못 찾은 일부확인은 사용자에게 보이지 않는다."""

    def test_a_search_only_spelling_is_hidden_and_the_result_is_ok(self) -> None:
        cleaned = product_guide.hide_search_only_card_names(
            PARTIAL_PAYLOAD, question_texts=("삼성화재 삼성카드 연회비 얼마야?",)
        )
        self.assertEqual(cleaned["조회상태"], "정상")
        for key in ("확인필요카드명", "카드명후보", "안내"):
            self.assertNotIn(key, cleaned)
        self.assertEqual(cleaned["카드"], OK_PAYLOAD["카드"])

    def test_a_name_the_user_typed_is_still_asked_back(self) -> None:
        payload = {
            **PARTIAL_PAYLOAD,
            "확인필요카드명": ["스카이 플래티넘", "Sky Platinum"],
        }
        cleaned = product_guide.hide_search_only_card_names(
            payload, question_texts=("달달할인이랑 스카이플래티넘 연회비",)
        )
        self.assertEqual(cleaned["조회상태"], "일부확인")
        self.assertEqual(cleaned["확인필요카드명"], ["스카이 플래티넘"])
        self.assertIn("카드명후보", cleaned)

    def test_an_english_name_the_user_typed_is_kept(self) -> None:
        cleaned = product_guide.hide_search_only_card_names(
            PARTIAL_PAYLOAD,
            question_texts=("Samsung Fire & Marine Samsung card 연회비",),
        )
        self.assertIs(cleaned, PARTIAL_PAYLOAD)

    def test_unclear_results_are_left_for_the_candidate_question(self) -> None:
        payload = {**NEEDS_CLARIFICATION_PAYLOAD, "확인필요카드명": ["Samsung card"]}
        self.assertIs(
            product_guide.hide_search_only_card_names(payload, question_texts=("q",)),
            payload,
        )

    async def test_the_answer_llm_never_sees_the_search_only_name(self) -> None:
        llm = FakeLlm()
        item = _item(
            PARTIAL_PAYLOAD,
            parameters={"card_names": ["삼성화재 삼성카드", "Samsung Fire & Marine Samsung card"]},
        )
        context = _rag_context([item], llm)
        context = type(context)(**{**context.__dict__, "master_query": "삼성화재 삼성카드 연회비 얼마야?"})
        output = await product_guide_rag_output(context)
        await _collect(output.answer)
        result_json = llm.messages[1].content.split("카드상품 조회 결과:", 1)[1]
        self.assertIn('"조회상태": "정상"', result_json)
        self.assertNotIn("확인필요카드명", result_json)


    async def test_legacy_notices_never_reach_the_answer_llm(self) -> None:
        """예전 MCP 의 ``확인사항`` 메모는 답변 LLM 입력에서 통째로 빠진다."""
        llm = FakeLlm()
        payload = {**OK_PAYLOAD, "확인사항": ["'달달할인' 과(와) 이름이 맞는 카드가 여러 개라 모두 보여 드립니다."]}
        output = await product_guide_rag_output(_rag_context([_item(payload)], llm))
        await _collect(output.answer)
        result_json = llm.messages[1].content.split("카드상품 조회 결과:", 1)[1]
        self.assertNotIn("확인사항", result_json)
        self.assertNotIn("모두 보여 드립니다", result_json)


class GenosRuleSyncTests(unittest.TestCase):
    """GENOS 상품검색 서브 규칙이 프롬프트에 함께 들어 있는지."""

    def test_extraction_prompt_asks_for_both_spellings_and_the_full_name(self) -> None:
        bundle = SubagentPromptLoader().load_all()["PRODUCT_GUIDE"]
        prompt = bundle.system_prompt
        self.assertIn('"Samsung card taptap O"', prompt)
        self.assertIn('["삼성생명 삼성카드", "Samsung Life Samsung card"]', prompt)
        self.assertIn("원 → 1", prompt)
        self.assertIn("회비", prompt)
        self.assertIn("제외 실적", prompt)
        card_names = bundle.manifest["parameter_definitions"]["card_names"]
        self.assertIn("Samsung card taptap O", card_names["description"])
        self.assertGreaterEqual(card_names["max_items"], 10)

    def test_retry_prompt_has_the_genos_examples(self) -> None:
        prompt = product_guide.load_card_name_retry_prompt()
        self.assertIn("정확히 하나", prompt)
        for title in ("THE 1(스카이패스)", "삼성 id GLOBAL 카드", "신세계이마트 삼성카드 SFC 4(포인트)"):
            self.assertIn(title, prompt)

    def test_every_answer_rule_explains_re_query_and_namesake_cards(self) -> None:
        prompts = product_guide.load_product_guide_detail_prompts()
        for code, prompt in prompts.items():
            with self.subTest(detail=code):
                self.assertIn("카드명재조회", prompt)
                self.assertIn("**모두** 답한다", prompt)
                self.assertNotIn("확인사항", prompt)


class SearchOptionTests(unittest.TestCase):
    """검색 조정값(hybrid_limit·hybrid_alpha·benefit_min_score)은 Agent 가 도구 인자로 넘긴다."""

    def setUp(self) -> None:
        self._options = dict(product_guide.PRODUCT_SEARCH_OPTIONS)
        self._by_detail = dict(product_guide.PRODUCT_SEARCH_OPTIONS_BY_DETAIL)

    def tearDown(self) -> None:
        product_guide.PRODUCT_SEARCH_OPTIONS.clear()
        product_guide.PRODUCT_SEARCH_OPTIONS.update(self._options)
        product_guide.PRODUCT_SEARCH_OPTIONS_BY_DETAIL.clear()
        product_guide.PRODUCT_SEARCH_OPTIONS_BY_DETAIL.update(self._by_detail)

    def test_every_call_carries_the_agent_search_options(self) -> None:
        arguments = build_search_arguments(
            "CARD_ANNUAL_FEE", {"card_names": ["A"]}, fallback_query="q"
        )
        self.assertEqual(arguments["hybrid_limit"], 80)
        self.assertEqual(arguments["hybrid_alpha"], 0.5)
        self.assertEqual(arguments["benefit_min_score"], 0.1)

    def test_detail_overrides_and_none_falls_back_to_the_server_default(self) -> None:
        product_guide.PRODUCT_SEARCH_OPTIONS["hybrid_alpha"] = None
        product_guide.PRODUCT_SEARCH_OPTIONS_BY_DETAIL["BENEFIT_TARGET_CARDS"] = {
            "benefit_min_score": 0.5,
            "hybrid_limit": 40,
        }
        target = build_search_arguments(
            "BENEFIT_TARGET_CARDS", {"benefit_keywords": ["OTT"]}, fallback_query="q"
        )
        self.assertNotIn("hybrid_alpha", target)
        self.assertEqual((target["hybrid_limit"], target["benefit_min_score"]), (40, 0.5))
        fee = build_search_arguments("CARD_ANNUAL_FEE", {"card_names": ["A"]}, fallback_query="q")
        self.assertEqual((fee["hybrid_limit"], fee["benefit_min_score"]), (80, 0.1))


OTT_TARGET_PAYLOAD = {
    "조회성공": True,
    "조회상태": "정상",
    "조회조건": {"혜택": ["넷플릭스"]},
    "카드총건수": 3,
    "카드": [
        {"번호": 1, "카드명": "넷플카드", "연결혜택": ["OTT 할인"],
         "검색혜택": {"넷플릭스": ["OTT 할인"]}},
        {"번호": 2, "카드명": "티빙카드", "연결혜택": ["디지털 구독"],
         "검색혜택": {"넷플릭스": ["디지털 구독"]}},
        {"번호": 3, "카드명": "생활카드", "연결혜택": ["생활 할인"],
         "검색혜택": {"넷플릭스": ["생활 할인"]}},
    ],
    "혜택": [
        {"혜택명": "OTT 할인", "본문": "넷플릭스·유튜브 프리미엄 20% 할인", "연결카드": ["넷플카드"]},
        {"혜택명": "디지털 구독", "본문": "티빙·웨이브 월 3천원 할인", "연결카드": ["티빙카드"]},
        {"혜택명": "생활 할인", "본문": "편의점 5% 할인. ※ 넷플릭스 이용금액은 실적 제외",
         "연결카드": ["생활카드"]},
    ],
    "확인사항": ["혜택은 검색어와 관련된 후보입니다. 할인 조건·한도·전월실적은 혜택 본문에서 "
             "확인한 내용으로만 답하세요."],
}


def _decision(
    benefits: list[dict[str, Any]],
    *,
    matched: set[int],
    methods: dict[int, str] | None = None,
) -> product_guide.BenefitRelevanceDecision:
    """입력 혜택마다 분류를 하나씩 만든다. ``matched`` 번호만 대상 일치(근거는 본문 그대로)."""

    return product_guide.BenefitRelevanceDecision(
        benefits=[
            product_guide.BenefitClassification(
                number=benefit["번호"],
                target_match=benefit["번호"] in matched,
                evidence=benefit["본문"] if benefit["번호"] in matched else "",
                method=(methods or {}).get(benefit["번호"], "할인"),
            )
            for benefit in benefits
        ],
    )


class FakeJudge:
    """``numbers`` 번호만 대상 일치(방식은 모두 할인, 질문 방식 무관). None 이면 판정 실패."""

    def __init__(self, numbers: list[int] | None) -> None:
        self.numbers = numbers
        self.calls: list[dict[str, Any]] = []

    async def judge(self, **kwargs: Any):
        self.calls.append(kwargs)
        if self.numbers is None:
            return None
        return _decision(kwargs["benefits"], matched=set(self.numbers))


def _benefit_item(payload: Any, *, detail: str = "BENEFIT_TARGET_CARDS",
                  arguments: dict[str, Any] | None = None) -> ScenarioRagOutputItem:
    return ScenarioRagOutputItem(
        match_index=0,
        execution=_execution(
            payload,
            arguments=arguments or {"query": "넷플릭스 할인되는 카드 알려줘",
                                    "card_names": [], "benefit_keywords": ["넷플릭스"]},
        ),
        scenario_code="PRODUCT_GUIDE_DOCUMENTS",
        detail_scenario_code=detail,
        query="넷플릭스 할인되는 카드 알려줘",
        keywords=("넷플릭스",),
        parameters={"benefit_keywords": ["넷플릭스"]},
    )


class BenefitRelevanceTests(unittest.IsolatedAsyncioTestCase):
    """혜택어로 찾은 혜택 중 질문한 혜택을 실제로 주는 것만 답변 근거로 쓴다."""

    def tearDown(self) -> None:
        product_guide.configure_benefit_relevance_judge(None)

    async def _answer_input(self, judge: Any, item: ScenarioRagOutputItem):
        product_guide.configure_benefit_relevance_judge(judge)
        llm = FakeLlm()
        output = await product_guide_rag_output(_rag_context([item], llm))
        answer = await _collect(output.answer)
        human = llm.messages[1].content if llm.messages else ""
        return output, answer, human

    async def test_cards_without_a_matching_benefit_never_reach_the_answer(self) -> None:
        judge = FakeJudge([1])
        output, _, human = await self._answer_input(judge, _benefit_item(OTT_TARGET_PAYLOAD))
        self.assertIn("넷플카드", human)
        self.assertNotIn("티빙카드", human)
        self.assertNotIn("생활카드", human)
        self.assertNotIn("디지털 구독", human)
        self.assertNotIn("검색어와 관련된 후보", human)
        self.assertIn('"카드총건수": 1', human)
        titles = [document["title"] for document in output.source_documents]
        self.assertEqual(titles, ["넷플카드", "OTT 할인"])
        call = judge.calls[0]
        self.assertEqual(call["benefit_keywords"], ["넷플릭스"])
        self.assertEqual([benefit["번호"] for benefit in call["benefits"]], [1, 2, 3])

    async def test_no_matching_benefit_answers_not_found_without_llm(self) -> None:
        _, answer, human = await self._answer_input(
            FakeJudge([]), _benefit_item(OTT_TARGET_PAYLOAD)
        )
        self.assertEqual(answer, "질문하신 혜택(넷플릭스)이 확인되는 카드를 찾지 못했습니다.")
        self.assertEqual(human, "")

    async def test_a_named_card_stays_and_says_the_benefit_is_not_found(self) -> None:
        payload = {**OTT_TARGET_PAYLOAD, "카드총건수": 1, "카드": [OTT_TARGET_PAYLOAD["카드"][1]],
                   "혜택": [OTT_TARGET_PAYLOAD["혜택"][1]]}
        item = _benefit_item(
            payload,
            detail="CARD_BENEFIT_GUIDE",
            arguments={"query": "티빙카드 넷플릭스 할인 돼?", "card_names": ["티빙카드"],
                       "benefit_keywords": ["넷플릭스"]},
        )
        _, _, human = await self._answer_input(FakeJudge([]), item)
        self.assertIn("티빙카드", human)
        self.assertIn('"넷플릭스": ["찾은 혜택 없음"]', human)
        self.assertNotIn("티빙·웨이브", human)

    async def test_a_failed_judgement_keeps_the_result_but_drops_search_notes(self) -> None:
        _, _, human = await self._answer_input(FakeJudge(None), _benefit_item(OTT_TARGET_PAYLOAD))
        for title in ("넷플카드", "티빙카드", "생활카드"):
            self.assertIn(title, human)
        self.assertNotIn("검색어와 관련된 후보", human)

    async def test_card_only_questions_are_not_judged(self) -> None:
        judge = FakeJudge([])
        _, _, human = await self._answer_input(judge, _item(OK_PAYLOAD))
        self.assertEqual(judge.calls, [])
        self.assertIn("관리비 할인", human)

    def test_relevance_prompt_is_registered_with_the_netflix_examples(self) -> None:
        prompt = product_guide.load_benefit_relevance_prompt()
        self.assertIn("제외 매출", prompt)
        self.assertIn("티빙·웨이브", prompt)

    def test_relevance_prompt_classifies_every_benefit_by_method(self) -> None:
        prompt = product_guide.load_benefit_relevance_prompt()
        for phrase in ("evidence", "target_match", "하나도 빠짐없이",
                       "| 관리비 | 배달앱 할인 · 배달앱 10% 결제일 할인 | false | | 할인 |",
                       "혜택 방식이 같다는 이유만으로"):
            self.assertIn(phrase, prompt)

    def test_judge_is_not_created_without_a_genos_token(self) -> None:
        settings = type("S", (), {"genos_bearer_token": None})()
        self.assertIsNone(product_guide.create_benefit_relevance_judge(settings))


def _many_cards_payload(count: int, *, body: str = "주유 리터당 60원 할인") -> dict[str, Any]:
    """카드 i 마다 혜택 i 가 하나씩 연결된 혜택어 결과(관련도 순)."""

    return {
        "조회성공": True,
        "조회상태": "정상",
        "조회조건": {"혜택": ["주유"]},
        "카드총건수": count,
        "카드": [
            {"번호": i, "카드명": f"카드{i}", "연회비": {"본인 해외겸용": "10,000원"},
             "연회비안내": "연회비 안내 원문", "발급가능브랜드": ["비자(VISA)"],
             "가족카드발급": "발급 가능", "카드설명": "카드 설명 원문",
             "연결혜택": [f"혜택{i}"], "검색혜택": {"주유": [f"혜택{i}"]}}
            for i in range(1, count + 1)
        ],
        "혜택": [
            {"혜택명": f"혜택{i}", "본문": body, "연결카드": [f"카드{i}"]}
            for i in range(1, count + 1)
        ],
    }


class TitleJudge:
    """혜택명으로 고른다. 묶음마다 번호를 1부터 다시 매겨 받는지 확인한다."""

    def __init__(self, relevant: set[str], *, fail_containing: str | None = None) -> None:
        self.relevant = relevant
        self.fail_containing = fail_containing
        self.calls: list[list[dict[str, Any]]] = []

    async def judge(self, **kwargs: Any):
        benefits = kwargs["benefits"]
        self.calls.append(benefits)
        titles = [benefit["혜택명"] for benefit in benefits]
        if self.fail_containing and self.fail_containing in titles:
            return None
        return _decision(benefits, matched={
            benefit["번호"] for benefit in benefits if benefit["혜택명"] in self.relevant})


def _fuel_item(
    payload: Any,
    *,
    arguments: dict[str, Any] | None = None,
    benefit_method: str | None = "DISCOUNT",
) -> ScenarioRagOutputItem:
    return ScenarioRagOutputItem(
        match_index=0,
        execution=_execution(
            payload,
            arguments=arguments or {"query": "주유 할인되는 카드 알려줘",
                                    "card_names": [], "benefit_keywords": ["주유"]},
        ),
        scenario_code="PRODUCT_GUIDE_DOCUMENTS",
        detail_scenario_code="BENEFIT_TARGET_CARDS",
        query="주유 할인되는 카드 알려줘",
        keywords=("주유",),
        parameters={"benefit_keywords": ["주유"], "benefit_method": benefit_method},
    )


def _answer_cards(human: str) -> list[dict[str, Any]] | None:
    """답변 LLM 사람 메시지에서 첫 요청의 답변카드목록을 꺼낸다."""

    requests_text = human.split("카드상품 조회 결과:\n", 1)[1].split("\n\n같은 에이전트", 1)[0]
    return json.loads(requests_text)[0].get("답변카드목록")


class AllTargetCardsTests(unittest.IsolatedAsyncioTestCase):
    """대상카드 전체를 판정 묶음 → 답변카드목록 → LLM 답변으로 안내한다."""

    def setUp(self) -> None:
        self._chunk = product_guide.BENEFIT_RELEVANCE_CHUNK_SIZE
        self._max_chars = product_guide.ANSWER_BENEFIT_TEXT_MAX_CHARS

    def tearDown(self) -> None:
        product_guide.configure_benefit_relevance_judge(None)
        product_guide.BENEFIT_RELEVANCE_CHUNK_SIZE = self._chunk
        product_guide.ANSWER_BENEFIT_TEXT_MAX_CHARS = self._max_chars

    async def _run(self, judge: Any, item: ScenarioRagOutputItem):
        product_guide.configure_benefit_relevance_judge(judge)
        llm = FakeLlm()
        output = await product_guide_rag_output(_rag_context([item], llm))
        answer = await _collect(output.answer)
        human = llm.messages[1].content if llm.messages else ""
        return output, answer, human

    async def test_benefits_are_judged_in_chunks_and_numbers_are_restored(self) -> None:
        product_guide.BENEFIT_RELEVANCE_CHUNK_SIZE = 12
        relevant = {f"혜택{i}" for i in range(1, 29) if i % 2}
        judge = TitleJudge(relevant)
        _, _, human = await self._run(judge, _fuel_item(_many_cards_payload(28)))
        self.assertEqual([len(call) for call in judge.calls], [12, 12, 4])
        self.assertTrue(all(call[0]["번호"] == 1 for call in judge.calls))
        cards = _answer_cards(human)
        self.assertEqual(len(cards), 14)
        self.assertEqual(cards[-1], {"카드명": "카드27", "혜택명": ["혜택27"]})

    async def test_a_failed_chunk_drops_only_its_benefits(self) -> None:
        product_guide.BENEFIT_RELEVANCE_CHUNK_SIZE = 12
        judge = TitleJudge({f"혜택{i}" for i in range(1, 29)}, fail_containing="혜택13")
        _, _, human = await self._run(judge, _fuel_item(_many_cards_payload(28)))
        names = [card["카드명"] for card in _answer_cards(human)]
        self.assertEqual(len(names), 16)
        self.assertNotIn("카드13", names)
        self.assertNotIn('"카드명": "카드20"', human)

    async def test_all_chunks_failing_caps_cards_and_sends_no_card_list(self) -> None:
        class FailingJudge:
            async def judge(self, **kwargs: Any) -> None:
                return None

        _, _, human = await self._run(FailingJudge(), _fuel_item(_many_cards_payload(28)))
        cap = product_guide.BENEFIT_RELEVANCE_FALLBACK_MAX_CARDS
        self.assertIn(f'"카드명": "카드{cap}"', human)
        self.assertNotIn(f'"카드명": "카드{cap + 1}"', human)
        self.assertIsNone(_answer_cards(human))

    async def test_the_llm_writes_the_whole_answer_from_the_card_list(self) -> None:
        judge = TitleJudge({"혜택1", "혜택2", "혜택3"})
        output, answer, human = await self._run(judge, _fuel_item(_many_cards_payload(3)))
        self.assertEqual(answer, "삼성카드 달달할인 연회비는 20,000원입니다.")
        self.assertEqual(_answer_cards(human), [
            {"카드명": f"카드{i}", "혜택명": [f"혜택{i}"]} for i in (1, 2, 3)
        ])
        self.assertEqual(output.metadata["answerCardCounts"], [3])

    async def test_benefit_answers_do_not_carry_fee_fields(self) -> None:
        judge = TitleJudge({"혜택1", "혜택2"})
        output, _, human = await self._run(judge, _fuel_item(_many_cards_payload(2)))
        for field in ("연회비안내 원문", "카드 설명 원문", "10,000원", "비자(VISA)", "가족카드발급"):
            self.assertNotIn(field, human)
        # 출처 문서에는 그대로 남는다.
        self.assertTrue(any("10,000원" in json.dumps(document, ensure_ascii=False)
                            for document in output.source_documents))

    async def test_a_fee_condition_keeps_the_fee(self) -> None:
        payload = _many_cards_payload(2)
        payload["조회조건"] = {"혜택": ["주유"], "연회비구분": "본인 해외겸용",
                           "연회비상한": "20,000원 이하"}
        item = _fuel_item(payload, arguments={
            "query": "연회비 2만원 이하 주유 카드", "card_names": [],
            "benefit_keywords": ["주유"], "fee_max": "20000"})
        _, _, human = await self._run(TitleJudge({"혜택1", "혜택2"}), item)
        self.assertIn("10,000원", human)
        self.assertEqual(len(_answer_cards(human)), 2)

    async def test_benefit_text_over_the_limit_drops_low_ranked_bodies_not_cards(self) -> None:
        product_guide.ANSWER_BENEFIT_TEXT_MAX_CHARS = 30
        payload = _many_cards_payload(3, body="주유 리터당 60원 할인")   # 13자 x 3
        _, _, human = await self._run(TitleJudge({"혜택1", "혜택2", "혜택3"}),
                                      _fuel_item(payload))
        self.assertEqual(len(_answer_cards(human)), 3)
        self.assertIn('"생략된혜택": ["혜택3"]', human)
        self.assertEqual(human.count("리터당 60원"), 2)

    def test_non_benefit_details_keep_fee_fields(self) -> None:
        payload = _many_cards_payload(1)
        kept = product_guide.strip_fee_fields_for_benefit_answer(
            payload, detail_code="CARD_ANNUAL_FEE", arguments={})
        self.assertIs(kept, payload)

    def test_answer_rule_lists_every_card_with_its_benefit_name(self) -> None:
        prompt = product_guide.load_product_guide_detail_prompts()["BENEFIT_TARGET_CARDS"]
        self.assertIn("혜택명 : S-OIL 리터당 40원 할인", prompt)
        self.assertIn("하나도 빠뜨리지 않고", prompt)
        self.assertNotIn("안내된카드목록", prompt)
        self.assertIn('"카드이용TIP"', prompt)


class MethodJudge:
    """혜택명 → (대상 일치, 방식)으로 분류한다. 근거는 본문 그대로(``evidence`` 로 바꿀 수 있다)."""

    def __init__(self, labels: dict[str, tuple[bool, str]],
                 evidence: dict[str, str] | None = None) -> None:
        self.labels = labels
        self.evidence = evidence or {}
        self.calls: list[dict[str, Any]] = []

    async def judge(self, **kwargs: Any):
        self.calls.append(kwargs)
        return product_guide.BenefitRelevanceDecision(
            benefits=[
                product_guide.BenefitClassification(
                    number=benefit["번호"],
                    target_match=self.labels[benefit["혜택명"]][0],
                    evidence=self.evidence.get(
                        benefit["혜택명"],
                        benefit["본문"] if self.labels[benefit["혜택명"]][0] else ""),
                    method=self.labels[benefit["혜택명"]][1],
                )
                for benefit in kwargs["benefits"]
            ],
        )


_FUEL_TITLES = ("주유 할인", "주유 적립", "주유 선택", "보험 할인")
_FUEL_BODIES = ("S-OIL 리터당 40원 결제일 할인", "전 주유소 리터당 100P 적립",
                "리터당 60원 할인 또는 100P 적립 중 선택", "다이렉트 자동차 보험료 5% 할인")


def _fuel_method_payload() -> dict[str, Any]:
    payload = _many_cards_payload(4)
    for benefit, title, body in zip(payload["혜택"], _FUEL_TITLES, _FUEL_BODIES):
        benefit["혜택명"] = title
        benefit["본문"] = body
    for card, title in zip(payload["카드"], _FUEL_TITLES):
        card["연결혜택"] = [title]
        card["검색혜택"] = {"주유": [title]}
    return payload


_FUEL_LABELS = {
    "주유 할인": (True, "할인"),
    "주유 적립": (True, "적립"),
    "주유 선택": (True, "혼합"),
    "보험 할인": (False, "할인"),
}


class BenefitClassificationTests(unittest.IsolatedAsyncioTestCase):
    """판정기는 분류만, 남길지는 코드가 서브에이전트의 질문 방식·근거 구절로 정한다."""

    def setUp(self) -> None:
        self._chunk = product_guide.BENEFIT_RELEVANCE_CHUNK_SIZE

    def tearDown(self) -> None:
        product_guide.configure_benefit_relevance_judge(None)
        product_guide.BENEFIT_RELEVANCE_CHUNK_SIZE = self._chunk

    async def _cards(self, judge: Any, benefit_method: str | None = "DISCOUNT") -> list[str]:
        product_guide.configure_benefit_relevance_judge(judge)
        llm = FakeLlm()
        item = _fuel_item(_fuel_method_payload(), benefit_method=benefit_method)
        output = await product_guide_rag_output(_rag_context([item], llm))
        await _collect(output.answer)
        human = llm.messages[1].content if llm.messages else ""
        return [card["카드명"] for card in _answer_cards(human) or []]

    async def test_a_discount_question_drops_accrual_only_benefits(self) -> None:
        cards = await self._cards(MethodJudge(_FUEL_LABELS), "DISCOUNT")
        self.assertEqual(cards, ["카드1", "카드3"])

    async def test_an_accrual_question_keeps_accrual_and_choice_benefits(self) -> None:
        cards = await self._cards(MethodJudge(_FUEL_LABELS), "ACCRUAL")
        self.assertEqual(cards, ["카드2", "카드3"])

    async def test_both_keeps_discount_accrual_and_choice(self) -> None:
        cards = await self._cards(MethodJudge(_FUEL_LABELS), "BOTH")
        self.assertEqual(cards, ["카드1", "카드2", "카드3"])

    async def test_no_method_from_the_subagent_keeps_every_matching_target(self) -> None:
        cards = await self._cards(MethodJudge(_FUEL_LABELS), None)
        self.assertEqual(cards, ["카드1", "카드2", "카드3"])

    async def test_every_chunk_uses_the_same_subagent_method(self) -> None:
        product_guide.BENEFIT_RELEVANCE_CHUNK_SIZE = 1
        judge = MethodJudge(_FUEL_LABELS)
        cards = await self._cards(judge, "DISCOUNT")
        self.assertEqual(len(judge.calls), 4)
        self.assertEqual(cards, ["카드1", "카드3"])

    async def test_a_benefit_the_judge_did_not_classify_is_dropped(self) -> None:
        class SkippingJudge(MethodJudge):
            async def judge(self, **kwargs: Any):
                decision = await super().judge(**kwargs)
                decision.benefits = [item for item in decision.benefits if item.number != 1]
                return decision

        cards = await self._cards(SkippingJudge(_FUEL_LABELS))
        self.assertEqual(cards, ["카드3"])

    async def test_evidence_not_in_the_body_drops_the_benefit(self) -> None:
        judge = MethodJudge(_FUEL_LABELS, evidence={"주유 할인": "GS칼텍스 리터당 100원 할인"})
        cards = await self._cards(judge)
        self.assertEqual(cards, ["카드3"])

    async def test_empty_evidence_drops_a_target_match(self) -> None:
        judge = MethodJudge(_FUEL_LABELS, evidence={"주유 선택": ""})
        cards = await self._cards(judge)
        self.assertEqual(cards, ["카드1"])

    async def test_evidence_with_spacing_and_punctuation_differences_is_accepted(self) -> None:
        judge = MethodJudge(_FUEL_LABELS, evidence={"주유 할인": "S-OIL  리터당 40원 결제일할인."})
        cards = await self._cards(judge)
        self.assertEqual(cards, ["카드1", "카드3"])

    def test_evidence_check(self) -> None:
        check = product_guide.evidence_in_body
        body = "아파트 관리비 10% 결제일 할인(월 1만원 한도)"
        self.assertTrue(check("아파트 관리비 10% 결제일 할인", body))
        self.assertFalse(check("배달앱 10% 결제일 할인", body))
        self.assertFalse(check("", body))
        self.assertFalse(check("관리비 … 한도", body))

    def test_subagent_method_codes_map_to_question_methods(self) -> None:
        method = product_guide.question_method_of
        self.assertEqual(method({"benefit_method": "DISCOUNT"}), "할인")
        self.assertEqual(method({"benefit_method": "accrual"}), "적립")
        self.assertEqual(method({"benefit_method": "BOTH"}), "둘다")
        self.assertEqual(method({"benefit_method": None}), "무관")
        self.assertEqual(method({}), "무관")

    def test_extraction_rules_ask_for_the_benefit_method(self) -> None:
        bundle = SubagentPromptLoader().load_all()["PRODUCT_GUIDE"]
        definition = bundle.manifest["parameter_definitions"]["benefit_method"]
        self.assertEqual(definition["allowed_values"], ["DISCOUNT", "ACCRUAL", "BOTH"])
        self.assertIn("| 주유 할인되는 카드 알려줘 / 관리비 청구할인 카드 / 커피 캐시백 되는 카드 "
                      "| `DISCOUNT` |", bundle.system_prompt)


class BenefitKeywordAndAnswerRuleTests(unittest.TestCase):
    def test_extraction_prompt_keeps_service_names_as_written(self) -> None:
        bundle = SubagentPromptLoader().load_all()["PRODUCT_GUIDE"]
        self.assertIn('| 넷플릭스 할인되는 카드 알려줘 | `["넷플릭스"]` (`["OTT"]` 아님) |',
                      bundle.system_prompt)
        description = bundle.manifest["parameter_definitions"]["benefit_keywords"]["description"]
        self.assertIn("넷플릭스를 OTT로", description)

    def test_answer_rules_forbid_side_notes_and_unmatched_benefits(self) -> None:
        prompts = product_guide.load_product_guide_detail_prompts()
        for code, prompt in prompts.items():
            with self.subTest(detail=code):
                self.assertIn('"참고로"', prompt)
                self.assertNotIn("검색어와 관련된 후보이므로", prompt)


class QaEndToEndTests(unittest.IsolatedAsyncioTestCase):
    """서브 추출값 → handler 인자 → 실제 MCP 도구(LOCAL_MODE) → 답변 LLM 입력."""

    async def test_qa_evidence_reaches_the_answer_llm(self) -> None:
        rows = _qa_rows()
        calls = [
            build_search_arguments(
                row["detail_scenario_code"],
                json.loads(row["서브에이전트파라미터"]),
                fallback_query="",
            )
            for row in rows
        ]
        results = _run_mcp_tool(calls)
        if results is None:
            self.skipTest("MCP_server 를 실행할 수 없는 환경")
        for row, result in zip(rows, results):
            with self.subTest(row=row["번호"]):
                self.assertEqual(result["조회상태"], "정상", result)
                detail = row["detail_scenario_code"]
                parameters = json.loads(row["서브에이전트파라미터"])
                llm = FakeLlm()
                output = await product_guide_rag_output(
                    _rag_context([_item(result, detail=detail, parameters=parameters)], llm)
                )
                await _collect(output.answer)
                human = llm.messages[1].content
                for evidence in row["결과근거"].split(" | "):
                    self.assertIn(evidence, human)


if __name__ == "__main__":
    asyncio.run(unittest.main())

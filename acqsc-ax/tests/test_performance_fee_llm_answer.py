"""PERFORMANCE_FEE 데이터 기반 LLM 답변과 표 노출 계약 테스트."""

import unittest

from app.answers import AnswerPromptLoader
from app.mcp.models import McpExecutionResult
from app.mcp.scenarios.contracts import ScenarioRagOutputContext, ScenarioRagOutputItem
from app.mcp.scenarios.performance_fee import (
    PERFORMANCE_FEE_NO_DATA_ANSWER,
    PERFORMANCE_FEE_TABLE_ONLY_ANSWER,
    performance_summary_total_answer,
)
from app.mcp.scenarios.registry import get_scenario_handler_spec


class _Answerability:
    def __init__(self, answerable: bool) -> None:
        self.answerable = answerable

    async def is_answerable(self, *, query, documents) -> bool:
        return self.answerable


class _StructuredChain:
    def __init__(self, owner) -> None:
        self.owner = owner

    async def ainvoke(self, messages):
        self.owner.calls += 1
        return self.owner.value


class _StructuredLlm:
    def __init__(self, value) -> None:
        self.value = value
        self.calls = 0

    def with_structured_output(self, model, **kwargs):
        return _StructuredChain(self)


def _context(*, value, answerable: bool, llm=None) -> ScenarioRagOutputContext:
    execution = McpExecutionResult(
        backend="test",
        tool_name="performance_tool",
        request_id="request-1",
        arguments={"param1": "202609"},
        succeeded=True,
        outcome="SUCCESS",
        result={"data": []},
        result_format="query.v1",
        formatted_result={
            "data": {
                "llm_markdown": (
                    "| 항목 | 값 |\n|---|---|\n"
                    f"| totalScore | {value} |"
                )
            },
            "parameters": {"closing_year_month": "202609"},
            "renderables": [{
                "code": "PERFORMANCE_FEE:PERFORMANCE_SUMMARY_TOTAL:result-table",
                "type": "table",
                "format": "markdown",
                "title": "실적 종합 조회 결과",
                "content": "| 항목 | 값 |",
                "data": {"columns": ["항목", "값"], "rows": [["총점", value]]},
                "metadata": {},
            }],
        },
    )
    return ScenarioRagOutputContext(
        items=(ScenarioRagOutputItem(
            match_index=0,
            execution=execution,
            scenario_code="PERFORMANCE_SUMMARY",
            detail_scenario_code="PERFORMANCE_SUMMARY_TOTAL",
            query="2026년 9월 실적 몇 점이에요?",
            keywords=(),
        ),),
        agent_code="PERFORMANCE_FEE",
        master_query="2026년 9월 실적 몇 점이에요?",
        chat_history=(),
        request_user={"id": "123456", "name": "김삼성"},
        answerability=_Answerability(answerable),
        llm=llm,
        system_prompt="test",
        endpoint="test",
        model="test",
        max_retries=0,
    )


class PerformanceFeeLlmAnswerTests(unittest.IsolatedAsyncioTestCase):
    async def test_normal_data_answer_keeps_detail_table(self) -> None:
        output = await performance_summary_total_answer(
            _context(
                value=40.5,
                answerable=True,
                llm=_StructuredLlm({
                    "answer_type": "DATA_GROUNDED",
                    "answer": "2026년 9월 환산점수는 총 40.5점입니다.",
                }),
            )
        )

        self.assertEqual(len(output.renderables), 1)
        self.assertEqual(output.renderables[0]["type"], "table")
        self.assertFalse(output.source_documents)
        self.assertEqual(
            output.answer,
            "김삼성(123456)님의 2026년 9월 환산점수는 총 40.5점입니다.",
        )
        self.assertEqual(
            output.metadata["answerTypes"][0]["answerType"],
            "DATA_GROUNDED",
        )

    async def test_llm_judges_all_zero_data_as_no_data_without_table(self) -> None:
        llm = _StructuredLlm({
            "answer_type": "NO_DATA",
            "answer": "조회된 실적이 없습니다.",
        })
        output = await performance_summary_total_answer(
            _context(value=0, answerable=True, llm=llm)
        )

        self.assertEqual(output.answer, PERFORMANCE_FEE_NO_DATA_ANSWER)
        self.assertEqual(output.renderables, [])
        self.assertEqual(llm.calls, 1)

    async def test_zero_value_with_unit_is_also_no_data(self) -> None:
        output = await performance_summary_total_answer(
            _context(
                value="0점",
                answerable=True,
                llm=_StructuredLlm({
                    "answer_type": "NO_DATA",
                    "answer": "조회된 실적이 없습니다.",
                }),
            )
        )

        self.assertEqual(output.answer, PERFORMANCE_FEE_NO_DATA_ANSWER)
        self.assertEqual(output.renderables, [])

    async def test_label_and_zero_value_are_no_data(self) -> None:
        context = _context(
            value="0건",
            answerable=True,
            llm=_StructuredLlm({
                "answer_type": "NO_DATA",
                "answer": "조회된 실적이 없습니다.",
            }),
        )
        context.items[0].execution.formatted_result["data"]["llm_markdown"] = (
            "| 항목 | 값 |\n|---|---|\n| itemName | 아파트 RP |\n"
            "| totalScore | 0건 |"
        )

        output = await performance_summary_total_answer(context)

        self.assertEqual(output.answer, PERFORMANCE_FEE_NO_DATA_ANSWER)
        self.assertEqual(output.renderables, [])

    def test_data_answer_schema_rejects_removed_answer_types(self) -> None:
        from pydantic import ValidationError
        from app.mcp.scenarios.performance_fee import PerformanceFeeAnswerOutput

        for answer_type in ("NOT_ANSWERABLE", "FIXED_GUIDANCE"):
            with self.subTest(answer_type=answer_type), self.assertRaises(ValidationError):
                PerformanceFeeAnswerOutput(answer_type=answer_type, answer="안내")

    async def test_empty_data_answer_with_table_uses_table_guidance(self) -> None:
        # 빈 답변이어도 실제 데이터 표가 있으면 요청을 실패시키지 않고
        # 수치를 지어내지 않는 표 안내 문장으로 대체한다.
        output = await performance_summary_total_answer(_context(
            value=40.5, answerable=True,
            llm=_StructuredLlm({"answer_type": "DATA_GROUNDED", "answer": " "}),
        ))
        self.assertEqual(
            output.answer,
            f"김삼성(123456)님의 {PERFORMANCE_FEE_TABLE_ONLY_ANSWER}",
        )
        self.assertEqual(len(output.renderables), 1)

    async def test_empty_data_answer_without_table_is_generation_failure(self) -> None:
        context = _context(
            value=40.5, answerable=True,
            llm=_StructuredLlm({"answer_type": "DATA_GROUNDED", "answer": " "}),
        )
        context.items[0].execution.formatted_result["renderables"] = []
        with self.assertRaises(ValueError):
            await performance_summary_total_answer(context)

    def test_data_answer_schema_rejects_fixed_guidance(self) -> None:
        from pydantic import ValidationError
        from app.mcp.scenarios.performance_fee import PerformanceFeeAnswerOutput

        with self.assertRaises(ValidationError):
            PerformanceFeeAnswerOutput(answer_type="FIXED_GUIDANCE", answer="안내")

    def test_lookup_prompts_exclude_fixed_knowledge_and_scope_each_match(self) -> None:
        from pathlib import Path

        for path in Path("prompts/answer-generation/v1/rag/performance_fee").glob("*.md"):
            prompt = path.read_text(encoding="utf-8")
            with self.subTest(path=path.name):
                self.assertNotIn("FIXED_GUIDANCE", prompt)
                self.assertNotIn("업무 참고 지식:", prompt)
                self.assertNotIn("매월 16일", prompt)
                self.assertIn("현재 세부시나리오의 조회 요청만 답한다", prompt)
                self.assertNotIn("NOT_ANSWERABLE", prompt)

    async def test_llm_data_grounded_keeps_custom_table(self) -> None:
        output = await performance_summary_total_answer(
            _context(
                value=40.5,
                answerable=True,
                llm=_StructuredLlm({
                    "answer_type": "DATA_GROUNDED",
                    "answer": "김삼성(123456)님의 환산점수는 총 40.5점입니다.",
                }),
            )
        )

        self.assertEqual(len(output.renderables), 1)
        self.assertEqual(
            output.metadata["answerTypes"][0]["answerType"],
            "DATA_GROUNDED",
        )

    async def test_llm_generated_fake_employee_id_is_replaced_from_request(self) -> None:
        context = _context(
            value=40.5,
            answerable=True,
            llm=_StructuredLlm({
                "answer_type": "DATA_GROUNDED",
                "answer": "임의이름(999999)님의 2026년 9월 환산점수는 40.5점입니다.",
            }),
        )
        context.request_user["id"] = "K3003980"
        context.request_user["name"] = "홍길동"

        output = await performance_summary_total_answer(context)

        self.assertEqual(
            output.answer,
            "홍길동(K3003980)님의 2026년 9월 환산점수는 40.5점입니다.",
        )
        self.assertNotIn("999999", output.answer)

    def test_registry_has_distinct_performance_fee_answer_handlers(self) -> None:
        detail_codes = (
            "PERFORMANCE_SUMMARY_TOTAL",
            "COMPOSITE_CONVERSION_SCORE",
            "COMPOSITE_CONVERSION_EXCLUDED",
            "UNREGISTERED_MEMBER_SUMMARY",
            "DISPOSAL_FEE_SUMMARY",
            "FEE_ITEM_DETAILS",
            "WITHHOLDING_TAX",
        )
        handlers = []
        for detail_code in detail_codes:
            spec = get_scenario_handler_spec("PERFORMANCE_FEE", detail_code)
            self.assertIsNotNone(spec)
            self.assertIsNotNone(spec.output_handler)
            self.assertIsNotNone(spec.answer_handler)
            self.assertIsNone(spec.rag_output_handler)
            handlers.append(spec.answer_handler)

        self.assertEqual(len(set(handlers)), len(detail_codes))

    def test_performance_fee_answer_prompt_is_registered(self) -> None:
        prompt = AnswerPromptLoader().load().system_for(
            "PERFORMANCE_FEE", ["PERFORMANCE_SUMMARY_TOTAL"]
        )

        self.assertIn("상세 내역은 답변", prompt)
        self.assertIn("아래 표", prompt)
        self.assertNotIn("NOT_ANSWERABLE", prompt)
        self.assertIn("`총 환산점수`", prompt)
        self.assertIn("`신규 환산`, `신규 건수`", prompt)
        self.assertIn("`무실적 환산`, `무실적 건수`", prompt)
        self.assertIn("어떤 값도 더하거나 빼거나", prompt)
        self.assertIn("`2026년 7월`", prompt)
        self.assertIn("`2026년 7 월`", prompt)
        self.assertIn("사용자 식별 정보를 절대", prompt)
        self.assertNotIn("김삼성(123456)", prompt)
        self.assertIn("`무실적`과 `재유치`는 같은 의미", prompt)
        self.assertIn("`재유치`를 `무실적`으로 매핑", prompt)
        self.assertIn("`총 환산점수`만 답한다", prompt)
        self.assertIn("질문하지\n  않은 다른 컬럼의 값", prompt)
        self.assertIn("이유만으로\n`NO_DATA`를 선택하지 않는다", prompt)

    def test_composite_conversion_uses_dedicated_answer_prompt(self) -> None:
        prompt = AnswerPromptLoader().load().system_for(
            "PERFORMANCE_FEE", ["COMPOSITE_CONVERSION_SCORE"]
        )

        for column in (
            "`통신 RP`",
            "`아파트 RP`",
            "`전기 RP`",
            "`가스비 RP`",
            "`리볼빙환산`",
            "`4대보험`",
            "`쇼핑케어`",
            "`하이패스카드당집계`",
            "`모니모환산`",
            "`간편결제`",
            "`RP총 환산`",
        ):
            self.assertIn(column, prompt)
        self.assertIn("`건수`와 `환산 점수`", prompt)
        self.assertNotIn("환산(수수료)", prompt)
        self.assertIn("여러 행 또는 셀을 조합", prompt)
        self.assertNotIn("`총 환산점수`", prompt)
        self.assertIn("`아파트 뜰 거`", prompt)
        self.assertIn("`아파트 RP`", prompt)
        self.assertIn("`전기요금 환산`", prompt)
        self.assertIn("→ `전기 RP`", prompt)
        self.assertIn("Markdown 테이블 전체나 여러 항목의", prompt)
        self.assertIn("`RP총 환산` 항목에 직접 제공된 전체 건수와 전체 환산 점수", prompt)
        self.assertIn("실제 값을 말하지 않는 안내 문장만 반환하지 않는다", prompt)
        self.assertIn("RP 전체 실적은 총 3건이며, 환산 점수는 5.5점", prompt)
        self.assertIn("이유만으로 `NO_DATA`를 선택하지 않는다", prompt)
        self.assertIn("`7월 복합 뜰 거 있나요?`", prompt)
        self.assertIn("`RP 몇 점이에요?`", prompt)
        self.assertIn("`RP 환산 확인`", prompt)
        self.assertIn("`아파트관리비`, `관리비`", prompt)
        self.assertIn("`전기료`, `전기요금`, `한전`", prompt)
        self.assertIn("`전화요금`, `핸드폰`, `휴대폰`, `SKT`, `KT`, `LG`", prompt)
        self.assertIn("`도시가스`, `가스요금`, `가스`", prompt)
        self.assertIn("`지역의보`, `의료보험`, `의보`, `연금`", prompt)
        self.assertIn("숫자나 결과값을 추론하는 것이 아니다", prompt)

    def test_unregistered_member_uses_dedicated_answer_prompt(self) -> None:
        prompt = AnswerPromptLoader().load().system_for(
            "PERFORMANCE_FEE", ["UNREGISTERED_MEMBER_SUMMARY"]
        )

        for column in (
            "`미등록 총 건수`",
            "`카드발급완료`",
            "`배송업체전달`",
            "`타인수령`",
            "`카드반송`",
        ):
            self.assertIn(column, prompt)
        self.assertIn("무조건 `미등록 총 건수`", prompt)
        self.assertIn("하나만 답한다", prompt)
        self.assertIn("세부 항목을 합산하지 말고", prompt)
        self.assertIn("미등록은 총 {미등록 총 건수}건입니다", prompt)
        self.assertIn("Markdown 테이블 전체나 질문하지", prompt)
        self.assertIn("반드시 `건`을 사용한다", prompt)
        self.assertIn("`등록을 하지 않은 분은`, `이 중`", prompt)
        self.assertIn("두 번째 문장을 이어서 작성하지 않는다", prompt)
        self.assertNotIn("`총 환산점수`", prompt)

    def test_composite_excluded_uses_dedicated_answer_prompt(self) -> None:
        prompt = AnswerPromptLoader().load().system_for(
            "PERFORMANCE_FEE", ["COMPOSITE_CONVERSION_EXCLUDED"]
        )

        for column in (
            "`환산미반영 총 건수`",
            "`자동이체 미연결`",
            "`자동차 매출`",
            "`삼성전자 매출`",
            "`탈회`",
        ):
            self.assertIn(column, prompt)
        self.assertIn("다음 다섯 항목의\n`건수`뿐", prompt)
        self.assertIn("개별 항목의 건수를 더해", prompt)
        self.assertIn("전체 질문에는\n  테이블에 직접 제공된 `환산미반영 총 건수`", prompt)
        self.assertIn("실제 건수를 반드시 포함", prompt)
        self.assertNotIn("`환산 점수`뿐", prompt)
        self.assertIn("특정 항목을 가리키는 표현이 없으면 무조건", prompt)
        self.assertIn("`환산미반영 총 건수` 하나만 답한다", prompt)
        self.assertIn("상세 항목을 전부 ANSWER에 나열하지 않는다", prompt)
        self.assertIn("7월 환산 미반영은 총 4건", prompt)
        self.assertIn("`환산 미반영은 총 {환산미반영 총 건수}건입니다.`", prompt)
        self.assertIn("`발급되어 점수가 빠진 내역은`", prompt)
        self.assertIn("원인, 추측, 항목 설명 또는 추가 안내를 붙이지 않는다", prompt)


if __name__ == "__main__":
    unittest.main()

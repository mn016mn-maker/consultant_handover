"""FEE_POLICY 판매가능 상품·수수료기준 조회 범위와 카드 행 선택 계약."""

import unittest
from typing import Any

from app.mcp.models import McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios import fee_policy
from app.mcp.scenarios.contracts import (
    ScenarioRagOutputContext,
    ScenarioRagOutputItem,
)
from app.mcp.scenarios.fee_policy import (
    AFFILIATE_ORG_TYPE_CODE,
    COMPOSITE_ORG_TYPE_CODE,
    DEFAULT_FEE_DOCUMENT_ID,
    DOCUMENT_TYPE_FEE,
    DOCUMENT_TYPE_PRODUCT,
    DOCUMENT_TYPE_SELECTED_PRODUCT,
    DOCUMENT_TYPE_UNCONFIRMED_CARD,
    FEE_DOCUMENT_ID_BY_ORG_TYPE_CODE,
    FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE,
    FEE_POLICY_DOCUMENT_TYPE_KEY,
    FEE_POLICY_LOOKUP_KEY,
    FEE_POLICY_MAX_SELECTED_ROWS_PER_CARD,
    FEE_POLICY_PRODUCT_SEARCH_STEP_CODE,
    FEE_POLICY_SEARCH_COLUMNS,
    FEE_POLICY_SEARCH_DENSE_WEIGHT,
    FEE_POLICY_SEARCH_NAME,
    FEE_POLICY_SEARCH_OUTPUT_TYPE,
    FEE_POLICY_SEARCH_TOP_K,
    GENERAL_ORG_TYPE_CODE,
    PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE,
    SPECIALIZED_FEE_DOCUMENT_ID,
    SPECIALIZED_PRODUCT_DOCUMENT_ID,
    CardRowSelection,
    card_selection_system_prompt,
    collect_product_rows,
    fee_policy_document_rag_output,
    fee_policy_document_search,
    numbered_product_table,
    parse_markdown_tables,
    requested_card_names,
    resolve_lookup_scope,
    resolve_lookup_switches,
    validate_card_selection,
)
from app.mcp.scenarios.registry import get_scenario_handler_spec
from app.subagents.fixed_responses import (
    get_rag_fixed_response,
    get_subagent_no_data_response,
)
from app.subagents.models import SubagentResult
from app.subagents.prompt_loader import SubagentPromptLoader


# 실제 판매가능 상품 문서 형태(100행 이하 마크다운 표)를 흉내 낸 예시다.
# 카드명은 삼성카드가 실제 판매하는 상품명 표기를 사용한다.
PRODUCT_LINES = (
    "| P001 | 삼성카드 THE 1 | 프리미엄 | N | |",
    "| P002 | 삼성카드 taptap O | 일반 | N | |",
    "| P003 | 삼성 iD SIMPLE 카드 | 일반 | N | |",
    "| P004 | 신세계 이마트 삼성카드 | 제휴 | Y | |",
    "| P005 | 삼성카드 & MILEAGE PLATINUM (스카이패스) | 제휴 | Y | |",
    "| P006 | 삼성카드 & MILEAGE PLATINUM (아시아나) | 제휴 | Y | |",
)
PRODUCT_HEADER = "| 상품코드 | 상품명 | 상품군 | 수수료 50% 상품 | 비고 |"
GENERAL_PRODUCT_TABLE = "\n".join(
    (
        "# 일반SC 판매가능 상품",
        "",
        PRODUCT_HEADER,
        "| --- | --- | --- | --- | --- |",
        *PRODUCT_LINES,
    )
)
GENERAL_PRODUCT_DOCUMENT_ID = PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE[
    GENERAL_ORG_TYPE_CODE
]
FEE_DOCUMENT_BODY = (
    "| 상품군 | 신규 환산점수 |\n| --- | --- |\n| 프리미엄 | 3점 |\n| 일반 | 1점 |"
)


def _recruiter_payload(specialized: bool) -> dict[str, Any]:
    return {
        "data": [
            {"objId": "arOgDvC", "objVal": "10" if specialized else "20"},
            {"objId": "arQlfEyn", "objVal": "Y" if specialized else "N"},
            {"objId": "agtDvC", "objVal": "T" if specialized else "S"},
        ]
    }


def _document(*, cnk_id: str, doc_id: str, content: str) -> dict[str, Any]:
    """운영 검색 응답과 같은 형태의 문서 한 건(본문은 content 키)."""

    return {
        "rank": 1,
        "score": 0.91,
        "cnk_id": cnk_id,
        "content": content,
        "doc_id": doc_id,
        "orn_nm": "테스트원문.xlsx",
        "tit_nm": "테스트 문서",
    }


class RecordingExecutor:
    """MCP 호출을 기록하고 step별로 알맞은 문서 본문을 돌려준다."""

    def __init__(self, *, specialized: bool = False) -> None:
        self.specialized = specialized
        self.calls: list[dict[str, Any]] = []

    async def execute(self, **kwargs: Any) -> McpExecutionResult:
        arguments = dict(kwargs["arguments"])
        step_code = str(kwargs.get("step_code") or "FINAL")
        self.calls.append({"step_code": step_code, "arguments": arguments})

        if kwargs["tool_name"] == fee_policy.RECRUITER_INFO_TOOL_NAME:
            result = _recruiter_payload(self.specialized)
        elif step_code == FEE_POLICY_PRODUCT_SEARCH_STEP_CODE:
            result = {
                "data": [
                    _document(
                        cnk_id="product-1",
                        doc_id=GENERAL_PRODUCT_DOCUMENT_ID,
                        content=GENERAL_PRODUCT_TABLE,
                    )
                ]
            }
        else:
            result = {
                "data": [
                    _document(
                        cnk_id="fee-1",
                        doc_id=DEFAULT_FEE_DOCUMENT_ID,
                        content=FEE_DOCUMENT_BODY,
                    )
                ]
            }
        return McpExecutionResult(
            backend="fake",
            tool_name=kwargs["tool_name"],
            request_id=f"req-{len(self.calls)}",
            arguments=arguments,
            succeeded=True,
            outcome="SUCCESS",
            result=result,
            workflow_step_code=step_code,
        )

    def arguments_for(self, step_code: str) -> dict[str, Any]:
        for call in self.calls:
            if call["step_code"] == step_code:
                return call["arguments"]
        raise AssertionError(f"호출되지 않은 step입니다: {step_code}")

    def search_steps(self) -> list[str]:
        return [
            call["step_code"]
            for call in self.calls
            if call["step_code"] != fee_policy.RECRUITER_INFO_STEP_CODE
        ]


def _subagent(parameters: dict[str, Any]) -> SubagentResult:
    return SubagentResult.model_validate(
        {
            "agent_code": "FEE_POLICY",
            "prompt_version": "test",
            "scenario_code": "FEE_POLICY_DOCUMENTS",
            "scenario_name": "수수료·환산점수 기준 문서 조회",
            "detail_scenario_code": "FEE_CONVERSION_CRITERIA",
            "detail_scenario_name": "수수료·환산점수 기준 조회",
            "parameters": parameters,
        }
    )


def _parameters(
    *,
    scope: str = "FEE_CRITERIA",
    card_names: list[str] | None = None,
    rag_query: str = "더원카드 몇 점이야?",
) -> dict[str, Any]:
    return {
        "rag_query": rag_query,
        "keywords": ["환산점수"],
        "card_names": card_names or [],
        "lookup_scope": scope,
    }


def _context(
    *,
    executor: Any,
    parameters: dict[str, Any],
    recruitment_org_type_code: str = GENERAL_ORG_TYPE_CODE,
) -> ScenarioMcpHandlerContext:
    return ScenarioMcpHandlerContext(
        handler_code="fee_policy.fee_conversion_criteria.v1",
        executor=executor,
        subagent=_subagent(parameters),
        employee_id="S100001",
        session_id="session-1",
        thread_id="thread-1",
        request_context={
            "access_token": "access-token",
            "recruitment_org_type_code": recruitment_org_type_code,
        },
        refined_query=parameters["rag_query"],
    )


async def _terminal(
    *,
    scope: str,
    card_names: list[str] | None = None,
    rag_query: str = "더원카드 몇 점이야?",
) -> McpExecutionResult:
    return await fee_policy_document_search(
        _context(
            executor=RecordingExecutor(),
            parameters=_parameters(
                scope=scope, card_names=card_names, rag_query=rag_query
            ),
        )
    )


def _product_rows() -> list[Any]:
    return collect_product_rows(
        [
            _document(
                cnk_id="product-1",
                doc_id=GENERAL_PRODUCT_DOCUMENT_ID,
                content=GENERAL_PRODUCT_TABLE,
            )
        ]
    )


class _Chunk:
    def __init__(self, content: str) -> None:
        self.content = content


class FakeLlm:
    """카드명별 선택 결과를 돌려주고 답변 스트리밍 입력을 기록한다."""

    def __init__(self, selections: dict[str, Any]) -> None:
        self.selections = selections
        self.selection_prompts: list[str] = []
        self.answer_prompts: list[str] = []
        self.structured_options: dict[str, Any] = {}

    def with_structured_output(self, schema: Any, **options: Any) -> "FakeLlm":
        self.structured_options = {"schema": schema, **options}
        return self

    async def ainvoke(self, messages: Any) -> CardRowSelection:
        human = messages[-1].content
        self.selection_prompts.append(human)
        card_name = human.split("찾을 카드명:\n", 1)[1].split("\n", 1)[0]
        selection = self.selections[card_name]
        if isinstance(selection, Exception):
            raise selection
        return selection

    async def astream(self, messages: Any):
        self.answer_prompts.append(messages[-1].content)
        yield _Chunk("테스트 답변")


class _Answerability:
    def __init__(self, answerable: bool = True) -> None:
        self.answerable = answerable

    async def is_answerable(self, *, query: str, documents: Any) -> bool:
        return self.answerable


def _rag_context(
    *,
    execution: McpExecutionResult,
    llm: Any = None,
    answerability: Any = None,
    detail_scenario_code: str = "FEE_CONVERSION_CRITERIA",
    master_query: str = "더원카드 몇 점이야?",
) -> ScenarioRagOutputContext:
    return ScenarioRagOutputContext(
        items=(
            ScenarioRagOutputItem(
                match_index=0,
                execution=execution,
                scenario_code="FEE_POLICY_DOCUMENTS",
                detail_scenario_code=detail_scenario_code,
                query=master_query,
                keywords=("환산점수",),
            ),
        ),
        agent_code="FEE_POLICY",
        master_query=master_query,
        chat_history=(),
        request_user={"id": "S100001", "name": "홍길동"},
        answerability=answerability or _Answerability(),
        llm=llm,
        system_prompt="테스트 시스템 프롬프트",
        endpoint="test",
        model="test-model",
        max_retries=0,
    )


def _found(*numbers: int) -> CardRowSelection:
    return CardRowSelection(status="FOUND", row_numbers=list(numbers))


async def _drain(answer: Any) -> str:
    if isinstance(answer, str):
        return answer
    return "".join([chunk async for chunk in answer])


class ProductTableTests(unittest.TestCase):
    def test_rows_keep_original_lines_and_numbers(self) -> None:
        rows = _product_rows()
        self.assertEqual([row.number for row in rows], [1, 2, 3, 4, 5, 6])
        self.assertEqual([row.line for row in rows], list(PRODUCT_LINES))
        self.assertEqual(rows[0].card_name, "삼성카드 THE 1")
        self.assertEqual(rows[0].header_line, PRODUCT_HEADER)

    def test_title_and_separator_are_not_rows(self) -> None:
        tables = parse_markdown_tables(GENERAL_PRODUCT_TABLE)
        self.assertEqual(len(tables), 1)
        self.assertEqual(len(tables[0].rows), 6)

    def test_numbered_table_for_selection_llm(self) -> None:
        table = numbered_product_table(_product_rows())
        lines = table.splitlines()
        self.assertEqual(lines[0], f"| 번호 {PRODUCT_HEADER}")
        self.assertEqual(lines[1].count("---"), 6)
        self.assertEqual(lines[2], f"| 1 {PRODUCT_LINES[0]}")

    def test_table_without_name_column_yields_no_rows(self) -> None:
        rows = collect_product_rows(
            [_document(cnk_id="x", doc_id="d", content="| 코드 | 값 |\n|---|---|\n| a | b |")]
        )
        self.assertEqual(rows, [])


class SelectionValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.rows = _product_rows()

    def _validate(self, status: str, numbers: list[int]) -> Any:
        return validate_card_selection(
            requested_name="카드",
            selection=CardRowSelection(status=status, row_numbers=numbers),
            rows=self.rows,
        )

    def test_unknown_numbers_are_dropped(self) -> None:
        result = self._validate("FOUND", [1, 99, 1])
        self.assertEqual(result.status, "FOUND")
        self.assertEqual([row.number for row in result.rows], [1])

    def test_found_without_valid_rows_is_not_found(self) -> None:
        self.assertEqual(self._validate("FOUND", [99]).status, "NOT_FOUND")

    def test_not_found_ignores_numbers(self) -> None:
        result = self._validate("NOT_FOUND", [1])
        self.assertEqual((result.status, result.rows), ("NOT_FOUND", ()))

    def test_ambiguous_without_rows_stays_ambiguous(self) -> None:
        result = self._validate("AMBIGUOUS", [])
        self.assertEqual((result.status, result.rows), ("AMBIGUOUS", ()))

    def test_ambiguous_with_single_row_is_found(self) -> None:
        self.assertEqual(self._validate("AMBIGUOUS", [5]).status, "FOUND")

    def test_too_many_rows_become_ambiguous(self) -> None:
        many = [
            fee_policy.ProductTableRow(
                number=index,
                card_name=f"카드{index}",
                header_line=PRODUCT_HEADER,
                line=f"| P{index} | 카드{index} | 일반 | N | |",
                origin_name="",
            )
            for index in range(1, FEE_POLICY_MAX_SELECTED_ROWS_PER_CARD + 2)
        ]
        result = validate_card_selection(
            requested_name="카드",
            selection=_found(*(row.number for row in many)),
            rows=many,
        )
        self.assertEqual(result.status, "AMBIGUOUS")


class LookupScopeTests(unittest.TestCase):
    def test_scope_maps_to_documents(self) -> None:
        self.assertEqual(
            resolve_lookup_switches({"lookup_scope": "CARD_SALES"}), (True, False)
        )
        self.assertEqual(
            resolve_lookup_switches({"lookup_scope": "CARD_FEE"}), (True, True)
        )
        self.assertEqual(
            resolve_lookup_switches({"lookup_scope": "FEE_CRITERIA"}), (False, True)
        )

    def test_missing_or_unknown_scope_falls_back_to_fee_criteria(self) -> None:
        self.assertEqual(resolve_lookup_scope({}), "FEE_CRITERIA")
        self.assertEqual(resolve_lookup_scope({"lookup_scope": "X"}), "FEE_CRITERIA")

    def test_card_names_accept_list_or_string(self) -> None:
        self.assertEqual(
            requested_card_names({"card_names": ["더원", " 더원 ", "탭탭오"]}),
            ["더원", "탭탭오"],
        )
        self.assertEqual(
            requested_card_names({"card_names": "더원, 탭탭오"}), ["더원", "탭탭오"]
        )
        self.assertEqual(requested_card_names({"card_names": None}), [])


class DocumentSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_employee_number_selects_org_documents(self) -> None:
        for code in (
            GENERAL_ORG_TYPE_CODE,
            AFFILIATE_ORG_TYPE_CODE,
            COMPOSITE_ORG_TYPE_CODE,
        ):
            with self.subTest(code=code):
                executor = RecordingExecutor()
                await fee_policy_document_search(
                    _context(
                        executor=executor,
                        parameters=_parameters(scope="CARD_FEE", card_names=["더원"]),
                        recruitment_org_type_code=code,
                    )
                )
                self.assertIn(
                    PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE[code],
                    executor.arguments_for(FEE_POLICY_PRODUCT_SEARCH_STEP_CODE)[
                        "filter"
                    ],
                )
                self.assertIn(
                    FEE_DOCUMENT_ID_BY_ORG_TYPE_CODE[code],
                    executor.arguments_for(FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE)[
                        "filter"
                    ],
                )

    async def test_specialized_recruiter_uses_specialized_fee_and_general_product(
        self,
    ) -> None:
        executor = RecordingExecutor(specialized=True)
        await fee_policy_document_search(
            _context(
                executor=executor,
                parameters=_parameters(scope="CARD_FEE", card_names=["더원"]),
            )
        )
        self.assertIn(
            SPECIALIZED_PRODUCT_DOCUMENT_ID,
            executor.arguments_for(FEE_POLICY_PRODUCT_SEARCH_STEP_CODE)["filter"],
        )
        self.assertIn(
            SPECIALIZED_FEE_DOCUMENT_ID,
            executor.arguments_for(FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE)["filter"],
        )


class SearchArgumentContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_search_arguments_match_internal_contract(self) -> None:
        executor = RecordingExecutor()
        await fee_policy_document_search(
            _context(
                executor=executor,
                parameters=_parameters(scope="CARD_FEE", card_names=["더원"]),
            )
        )
        for step_code in (
            FEE_POLICY_PRODUCT_SEARCH_STEP_CODE,
            FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE,
        ):
            with self.subTest(step_code=step_code):
                arguments = executor.arguments_for(step_code)
                self.assertEqual(
                    sorted(arguments),
                    sorted(
                        (
                            "name",
                            "query",
                            "columns",
                            "top_k",
                            "dense_weight",
                            "filter",
                            "output_type",
                        )
                    ),
                )
                self.assertEqual(arguments["name"], FEE_POLICY_SEARCH_NAME)
                self.assertEqual(arguments["columns"], FEE_POLICY_SEARCH_COLUMNS)
                self.assertEqual(arguments["top_k"], str(FEE_POLICY_SEARCH_TOP_K))
                self.assertEqual(
                    arguments["dense_weight"], FEE_POLICY_SEARCH_DENSE_WEIGHT
                )
                self.assertEqual(
                    arguments["output_type"], FEE_POLICY_SEARCH_OUTPUT_TYPE
                )
                self.assertTrue(arguments["filter"].startswith('{"doc_id":["'))
        self.assertEqual(
            executor.arguments_for(FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE)["query"],
            "더원카드 몇 점이야?",
        )


class LookupScopeExecutionTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _types(result: McpExecutionResult) -> list[str]:
        return [row[FEE_POLICY_DOCUMENT_TYPE_KEY] for row in result.result["data"]]

    async def _run(self, **kwargs: Any) -> tuple[RecordingExecutor, McpExecutionResult]:
        executor = RecordingExecutor()
        result = await fee_policy_document_search(
            _context(executor=executor, parameters=_parameters(**kwargs))
        )
        return executor, result

    async def test_card_sales_reads_only_whole_product_document(self) -> None:
        executor, result = await self._run(
            scope="CARD_SALES", card_names=["탭탭오"], rag_query="탭탭오 팔 수 있어?"
        )
        self.assertEqual(executor.search_steps(), [FEE_POLICY_PRODUCT_SEARCH_STEP_CODE])
        self.assertEqual(self._types(result), [DOCUMENT_TYPE_PRODUCT])
        self.assertEqual(result.result["data"][0]["content"], GENERAL_PRODUCT_TABLE)
        self.assertEqual(
            result.result[FEE_POLICY_LOOKUP_KEY],
            {
                "lookup_scope": "CARD_SALES",
                "card_names": ["탭탭오"],
                "sales_org_label": "일반SC",
            },
        )

    async def test_card_fee_reads_product_then_fee_document(self) -> None:
        executor, result = await self._run(scope="CARD_FEE", card_names=["더원카드"])
        self.assertEqual(
            executor.search_steps(),
            [FEE_POLICY_PRODUCT_SEARCH_STEP_CODE, FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE],
        )
        self.assertEqual(
            self._types(result), [DOCUMENT_TYPE_PRODUCT, DOCUMENT_TYPE_FEE]
        )

    async def test_fee_criteria_reads_only_fee_document(self) -> None:
        executor, result = await self._run(
            scope="FEE_CRITERIA", rag_query="복합판매하면 수수료가 어떻게 돼?"
        )
        self.assertEqual(executor.search_steps(), [FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE])
        self.assertEqual(self._types(result), [DOCUMENT_TYPE_FEE])

    async def test_merge_is_idempotent_for_reused_checkpoint(self) -> None:
        executor = RecordingExecutor()
        context = _context(
            executor=executor,
            parameters=_parameters(scope="CARD_FEE", card_names=["더원"]),
        )
        first = await fee_policy_document_search(context)
        count = len(first.result["data"])
        second = await fee_policy_document_search(context)
        self.assertEqual(len(second.result["data"]), count)


class CardRowSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_semantic_match_passes_only_selected_original_rows(self) -> None:
        llm = FakeLlm({"플래티넘 스카이패스": _found(5)})
        execution = await _terminal(
            scope="CARD_FEE",
            card_names=["플래티넘 스카이패스"],
            rag_query="플래티넘 스카이패스 카드 몇 점이야?",
        )
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )

        self.assertEqual(llm.structured_options["schema"], CardRowSelection)
        self.assertEqual(llm.structured_options["method"], "json_schema")
        # 선택 LLM은 번호가 붙은 표 전체를 본다.
        self.assertIn(f"| 5 {PRODUCT_LINES[4]}", llm.selection_prompts[0])
        self.assertEqual(
            [item["metadata"]["document_type"] for item in output.source_documents],
            [DOCUMENT_TYPE_SELECTED_PRODUCT, DOCUMENT_TYPE_FEE],
        )
        selected = output.source_documents[0]["content"]
        self.assertIn(PRODUCT_HEADER, selected)
        self.assertIn(PRODUCT_LINES[4], selected)
        for other in (PRODUCT_LINES[0], PRODUCT_LINES[5]):
            self.assertNotIn(other, selected)
        self.assertEqual(await _drain(output.answer), "테스트 답변")
        # 답변 LLM에는 다른 카드 행이 들어가지 않는다.
        self.assertNotIn("아시아나", llm.answer_prompts[0])
        self.assertNotIn("taptap", llm.answer_prompts[0])
        self.assertEqual(
            output.metadata["cardSelection"],
            [
                {
                    "requestedName": "플래티넘 스카이패스",
                    "status": "FOUND",
                    "rowNumbers": [5],
                }
            ],
        )

    async def test_ambiguous_card_asks_back_without_answer_llm(self) -> None:
        llm = FakeLlm(
            {"플래티넘 카드": CardRowSelection(status="AMBIGUOUS", row_numbers=[5, 6])}
        )
        execution = await _terminal(scope="CARD_FEE", card_names=["플래티넘 카드"])
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        self.assertEqual(output.answer, "모집인 수수료 담당자에게 문의 바랍니다.")
        self.assertEqual(llm.answer_prompts, [])

    async def test_category_name_without_rows_asks_contact(self) -> None:
        llm = FakeLlm(
            {"프리미엄카드": CardRowSelection(status="AMBIGUOUS", row_numbers=[])}
        )
        execution = await _terminal(scope="CARD_SALES", card_names=["프리미엄카드"])
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        self.assertEqual(output.answer, "모집인 수수료 담당자에게 문의 바랍니다.")
        self.assertEqual(llm.answer_prompts, [])

    async def test_group_question_keeps_every_found_row(self) -> None:
        llm = FakeLlm({"플래티넘 카드": _found(5, 6)})
        execution = await _terminal(
            scope="CARD_SALES",
            card_names=["플래티넘 카드"],
            rag_query="플래티넘 카드들 다 팔 수 있어?",
        )
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        selected = output.source_documents[0]["content"]
        self.assertIn(PRODUCT_LINES[4], selected)
        self.assertIn(PRODUCT_LINES[5], selected)

    async def test_all_not_found_returns_fixed_answer(self) -> None:
        llm = FakeLlm(
            {"달달할인카드": CardRowSelection(status="NOT_FOUND", row_numbers=[])}
        )
        execution = await _terminal(scope="CARD_SALES", card_names=["달달할인카드"])
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        self.assertEqual(
            output.answer,
            "일반SC는 모집 불가한 상품입니다.",
        )
        self.assertEqual(llm.answer_prompts, [])

    async def test_mixed_found_and_not_found(self) -> None:
        llm = FakeLlm(
            {
                "더원": _found(1),
                "달달할인카드": CardRowSelection(status="NOT_FOUND", row_numbers=[]),
            }
        )
        execution = await _terminal(
            scope="CARD_FEE", card_names=["더원", "달달할인카드"]
        )
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        self.assertEqual(
            [item["metadata"]["document_type"] for item in output.source_documents],
            [
                DOCUMENT_TYPE_SELECTED_PRODUCT,
                DOCUMENT_TYPE_UNCONFIRMED_CARD,
                DOCUMENT_TYPE_FEE,
            ],
        )
        self.assertIn("'달달할인카드'", output.source_documents[1]["content"])
        self.assertIn(
            "일반SC는 모집 불가한 상품입니다.", output.source_documents[1]["content"]
        )

    async def test_list_question_skips_selection_and_passes_whole_table(self) -> None:
        llm = FakeLlm({})
        execution = await _terminal(
            scope="CARD_SALES", rag_query="일반SC가 팔 수 있는 카드 알려줘"
        )
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        self.assertEqual(llm.selection_prompts, [])
        self.assertEqual(
            output.source_documents[0]["metadata"]["document_type"],
            DOCUMENT_TYPE_PRODUCT,
        )
        self.assertEqual(output.source_documents[0]["content"], GENERAL_PRODUCT_TABLE)

    async def test_fee_criteria_skips_selection(self) -> None:
        llm = FakeLlm({})
        execution = await _terminal(scope="FEE_CRITERIA", card_names=["더원"])
        await fee_policy_document_rag_output(_rag_context(execution=execution, llm=llm))
        self.assertEqual(llm.selection_prompts, [])

    async def test_selection_failure_falls_back_to_whole_table(self) -> None:
        llm = FakeLlm({"더원": RuntimeError("structured output 미지원")})
        execution = await _terminal(scope="CARD_FEE", card_names=["더원"])
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        self.assertEqual(
            [item["metadata"]["document_type"] for item in output.source_documents],
            [DOCUMENT_TYPE_PRODUCT, DOCUMENT_TYPE_FEE],
        )

    async def test_selection_prompt_file_is_loaded(self) -> None:
        prompt = card_selection_system_prompt()
        self.assertIn("행 번호만", prompt)
        self.assertIn("`플래티넘`=`PLATINUM`", prompt)


class RagOutputTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _execution(rows: list[dict[str, Any]] | None) -> McpExecutionResult:
        return McpExecutionResult(
            backend="fake",
            tool_name=fee_policy.FEE_POLICY_SEARCH_TOOL_NAME,
            request_id="fee-1",
            arguments={},
            succeeded=True,
            outcome="SUCCESS",
            result=None if rows is None else {"data": rows},
            workflow_step_code=FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE,
        )

    async def test_cnk_cn_body_is_still_read_as_fallback(self) -> None:
        output = await fee_policy_document_rag_output(
            _rag_context(
                execution=self._execution(
                    [
                        {
                            "cnk_id": "fee-legacy",
                            "doc_id": DEFAULT_FEE_DOCUMENT_ID,
                            "tit_nm": "테스트 문서",
                            "orn_nm": "테스트원문.docx",
                            "cnk_cn": FEE_DOCUMENT_BODY,
                        }
                    ]
                )
            )
        )
        self.assertEqual(
            [item["document_id"] for item in output.source_documents],
            ["fee-legacy"],
        )
        self.assertEqual(output.source_documents[0]["title"], "[수수료기준] 테스트 문서")

    async def test_empty_and_none_results_return_fixed_answer(self) -> None:
        for rows in (None, [_document(cnk_id="x", doc_id="d", content="")]):
            with self.subTest(rows=rows):
                output = await fee_policy_document_rag_output(
                    _rag_context(execution=self._execution(rows))
                )
                self.assertEqual(
                    output.answer, get_rag_fixed_response("FEE_POLICY", "NO_DOCUMENTS")
                )

    async def test_not_answerable_returns_fixed_answer(self) -> None:
        output = await fee_policy_document_rag_output(
            _rag_context(
                execution=self._execution(
                    [_document(cnk_id="f", doc_id="d", content=FEE_DOCUMENT_BODY)]
                ),
                answerability=_Answerability(False),
            )
        )
        self.assertEqual(
            output.answer, get_rag_fixed_response("FEE_POLICY", "NOT_ANSWERABLE")
        )

    async def test_unknown_detail_code_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            await fee_policy_document_rag_output(
                _rag_context(
                    execution=self._execution(
                        [_document(cnk_id="f", doc_id="d", content="x")]
                    ),
                    detail_scenario_code="OTHER",
                )
            )


class RegistrationTests(unittest.TestCase):
    def test_registry_binds_fee_policy_rag_handlers(self) -> None:
        spec = get_scenario_handler_spec("FEE_POLICY", "FEE_CONVERSION_CRITERIA")
        self.assertIsNotNone(spec)
        self.assertIs(spec.handler, fee_policy_document_search)
        self.assertIs(spec.rag_output_handler, fee_policy_document_rag_output)

    def test_fee_policy_subagent_is_enabled_with_scope_parameters(self) -> None:
        bundle = SubagentPromptLoader().load_all()["FEE_POLICY"]
        definitions = bundle.manifest["parameter_definitions"]
        self.assertEqual(
            definitions["lookup_scope"]["allowed_values"],
            ["CARD_SALES", "CARD_FEE", "FEE_CRITERIA"],
        )
        self.assertEqual(definitions["card_names"]["value_type"], "string_list")
        detail = bundle.manifest["scenarios"][0]["details"][0]
        self.assertIn("card_names", detail["parameters"])
        self.assertEqual(detail["parameter_defaults"]["lookup_scope"], "FEE_CRITERIA")

    def test_no_data_answer_is_registered(self) -> None:
        self.assertEqual(
            get_subagent_no_data_response(
                "FEE_POLICY", "FEE_CONVERSION_CRITERIA"
            ).default_message,
            get_rag_fixed_response("FEE_POLICY", "NO_DOCUMENTS"),
        )


if __name__ == "__main__":
    unittest.main()


class SalesOrgLabelTests(unittest.IsolatedAsyncioTestCase):
    """답변의 `<유치조직>` 표기는 문서를 고른 유치조직 판정과 같다."""

    async def _terminal_for(
        self,
        *,
        code: str = GENERAL_ORG_TYPE_CODE,
        specialized: bool = False,
        card_names: list[str] | None = None,
    ) -> McpExecutionResult:
        return await fee_policy_document_search(
            _context(
                executor=RecordingExecutor(specialized=specialized),
                parameters=_parameters(scope="CARD_SALES", card_names=card_names),
                recruitment_org_type_code=code,
            )
        )

    async def test_label_follows_employee_number_org(self) -> None:
        for code, label in (
            (GENERAL_ORG_TYPE_CODE, "일반SC"),
            (AFFILIATE_ORG_TYPE_CODE, "제휴SC"),
            (COMPOSITE_ORG_TYPE_CODE, "복합모집인"),
            ("", "일반SC"),
        ):
            with self.subTest(code=code):
                result = await self._terminal_for(code=code)
                self.assertEqual(
                    result.result[FEE_POLICY_LOOKUP_KEY]["sales_org_label"], label
                )

    async def test_specialized_recruiter_is_labeled_specialized(self) -> None:
        result = await self._terminal_for(
            code=AFFILIATE_ORG_TYPE_CODE, specialized=True
        )
        self.assertEqual(
            result.result[FEE_POLICY_LOOKUP_KEY]["sales_org_label"], "특화SC"
        )

    async def test_not_found_fixed_answer_uses_label(self) -> None:
        llm = FakeLlm(
            {"달달할인카드": CardRowSelection(status="NOT_FOUND", row_numbers=[])}
        )
        execution = await self._terminal_for(
            specialized=True, card_names=["달달할인카드"]
        )
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        self.assertTrue(
            output.answer == "특화SC는 모집 불가한 상품입니다."
        )

    async def test_answer_llm_receives_label(self) -> None:
        llm = FakeLlm({"탭탭오": _found(2)})
        execution = await self._terminal_for(
            code=COMPOSITE_ORG_TYPE_CODE, card_names=["탭탭오"]
        )
        output = await fee_policy_document_rag_output(
            _rag_context(execution=execution, llm=llm)
        )
        await _drain(output.answer)
        self.assertIn("모집인 유치조직:\n복합모집인", llm.answer_prompts[0])

    def test_topic_particle(self) -> None:
        self.assertEqual(fee_policy.with_topic_particle("일반SC"), "일반SC는")
        self.assertEqual(fee_policy.with_topic_particle("복합모집인"), "복합모집인은")

    def test_not_found_answer_prefixes_names_only_for_many_cards(self) -> None:
        self.assertEqual(
            fee_policy.card_not_found_answer(["달달"], "복합모집인"),
            "복합모집인은 모집 불가한 상품입니다.",
        )
        self.assertEqual(
            fee_policy.card_not_found_answer(["달달", "보보"], "제휴SC"),
            "달달, 보보: 제휴SC는 모집 불가한 상품입니다.",
        )


class AnswerPromptTests(unittest.TestCase):
    """공통 RAG 시스템 프롬프트 뒤에 FEE_POLICY 세부 시나리오 지침이 붙는다."""

    def test_detail_prompt_is_appended_to_common_system_prompt(self) -> None:
        prompt = fee_policy.fee_policy_answer_system_prompt(
            "공통 시스템 프롬프트", ["FEE_CONVERSION_CRITERIA"]
        )
        self.assertTrue(prompt.startswith("공통 시스템 프롬프트"))
        self.assertIn("## FEE_POLICY/FEE_CONVERSION_CRITERIA 답변 지침", prompt)
        self.assertIn("FEE_CONVERSION_CRITERIA 답변 작성", prompt)

    def test_unknown_detail_keeps_only_common_prompt(self) -> None:
        self.assertEqual(
            fee_policy.fee_policy_answer_system_prompt("공통", ["UNKNOWN"]),
            "공통",
        )

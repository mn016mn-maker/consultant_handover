"""PERFORMANCE_FEE 세부 시나리오별 MCP 실행과 최종 답변 함수.

도구명, arguments, 호출 횟수, next-key 판정과 다음 도구 연결은 전부 이 파일의
각 함수에서 직접 수정한다. YAML에는 분류용 parameter와 추천질문만 남긴다.
"""

import json
import re
from collections.abc import Mapping
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, Field

from app.mcp.models import McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios.contracts import (
    ScenarioMcpOutput,
    ScenarioMcpOutputContext,
    ScenarioRagOutput,
    ScenarioRagOutputContext,
)
from app.mcp.scenarios.helpers import month_and_reference_date, month_value, text
from app.renderables import (
    ScenarioAnswer,
    create_table_renderable,
    extract_data_items,
)
from app.observability import capture_langfuse_error, log_failure_diagnostic, logger
from app.scenario_actions import (
    ScenarioActionDefinition,
    ScenarioActionInput,
    register_scenario_action,
)


# 복합환산 점수 개발용 조회 대상 override.
# 실제 첫 번째 test_tool 응답 대신 직접 대상을 주입해 테스트하려면 아래 tuple에
# {"code": "...", "code_name": "..."}를 넣는다. 비어 있으면 첫 MCP 결과를 사용한다.
COMPOSITE_SCORE_PARAMETER_OVERRIDE: tuple[Mapping[str, Any], ...] = ()

PERFORMANCE_FEE_NO_DATA_ANSWER = "조회된 실적이 없습니다."
PERFORMANCE_FEE_TABLE_ONLY_ANSWER = "조회 결과는 아래 표와 같습니다."


class PerformanceFeeAnswerOutput(BaseModel):
    """PERFORMANCE_FEE LLM 답변과 테이블 표시 판단을 함께 받는 계약."""

    model_config = ConfigDict(extra="forbid")

    answer_type: Literal[
        "DATA_GROUNDED",
        "NO_DATA",
    ] = Field(
        description=(
            "질문과 무관하게 현재 Markdown 전체 업무 수치 중 0이 아닌 값이 하나라도 "
            "있으면 반드시 DATA_GROUNDED. 모든 업무 수치가 0·빈 값이거나 데이터가 "
            "전혀 없을 때만 NO_DATA. 복수 질문·요청 항목 누락은 NO_DATA 사유가 아님."
        )
    )
    answer: str = Field(description=(
        "현재 세부시나리오의 조회값 또는 총계만 담은 간결한 한국어 답변. "
        "다른 요청의 데이터 누락·조회 불가·별도 조회 필요·담당 분리 안내는 쓰지 않는다. "
        "현재 데이터 요약 뒤에 전체 질문의 나머지 항목에 대한 부연을 붙이지 않는다."
    ))


# -------------------------------------------------------------------------
# 원천징수 팩스 action/MCP 정책
# -------------------------------------------------------------------------
# action code, 안내문, 필드와 검증은 YAML이 아니라 이 Python 함수에서 바꾼다.
# 같은 detail에서 action을 더 이어가려면 정의를 하나 더 등록하고
# withholding_tax_fax_send() 안에서 원하는 순서로 ``require()``를 호출한다.


def _withholding_tax_fax_number_action() -> ScenarioActionDefinition:
    return ScenarioActionDefinition(
        agent_code="PERFORMANCE_FEE",
        detail_scenario_code="WITHHOLDING_TAX_FAX_SEND",
        action_code="INPUT_FAX",
        message="팩스 번호를 입력해 주세요.",
        inputs=(
            ScenarioActionInput(
                parameter_name="fax_part_1",
                input_code="INPUT_FAX",
                order=1,
                label="지역번호",
                input_type="tel",
                pattern=r"^0\d{1,2}$",
                validation_message="팩스번호 지역번호를 확인해 주세요.",
                sensitive=True,
                guardrail_enabled=False,
            ),
            ScenarioActionInput(
                parameter_name="fax_part_2",
                input_code="INPUT_FAX",
                order=2,
                label="가운데 번호",
                input_type="tel",
                pattern=r"^\d{3,4}$",
                validation_message="팩스번호 가운데 자리를 확인해 주세요.",
                sensitive=True,
                guardrail_enabled=False,
            ),
            ScenarioActionInput(
                parameter_name="fax_part_3",
                input_code="INPUT_FAX",
                order=3,
                label="마지막 번호",
                input_type="tel",
                pattern=r"^\d{4}$",
                validation_message="팩스번호 마지막 자리를 확인해 주세요.",
                sensitive=True,
                guardrail_enabled=False,
            ),
        ),
    )


WITHHOLDING_TAX_FAX_NUMBER_ACTION = register_scenario_action(
    _withholding_tax_fax_number_action()
)

# 실제 MCP가 준비되면 아래 네 값과 handler arguments만 실제 계약에 맞춘다.
WITHHOLDING_TAX_FAX_TOOL_ENABLED = False
WITHHOLDING_TAX_FAX_TOOL_NAME = "withholding_tax_fax_send"
WITHHOLDING_TAX_FAX_UNAVAILABLE_MESSAGE = (
    "팩스 전송 도구가 아직 연결되지 않았습니다. 도구 연결 후 다시 시도해 주세요."
)
WITHHOLDING_TAX_FAX_SUCCESS_MESSAGE = (
    "원천징수 내역을 입력한 팩스번호로 전송했습니다."
)


def _successful(result: McpExecutionResult) -> bool:
    return (
        result.succeeded
        and result.outcome == "SUCCESS"
        and result.backend != "disabled"
    )


async def performance_summary_total(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """실적 종합 조회: 운영 도구 1회 호출."""

    closing_month, reference_date = month_and_reference_date(
        context.subagent.parameters,
        today=date.today(),
        default_month="CURRENT",
    )
    return await context.call(
        step_code="PERFORMANCE_SUMMARY",
        tool_name="performance_get_summary",
        arguments={
            "bearerToken": text(context.request_context.get("access_token")),
            "arOgDvC": text(
                context.request_context.get("recruitment_org_type_code")
            ),
            "clWkYm": closing_month,
            "bsdt": reference_date,
            "atrRgno": context.employee_id,
        },
    )


async def composite_conversion_score(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """조회 대상 code 목록을 얻은 뒤 code별로 모든 페이지를 조회한다."""

    closing_month, reference_date = month_and_reference_date(
        context.subagent.parameters,
        today=date.today(),
        default_month="CURRENT",
    )

    # 1단계: 향후 실제 목록 MCP로 tool_name/arguments만 교체할 수 있다.
    parameter_lookup = await context.call(
        step_code="COMPOSITE_SCORE_PARAMETERS",
        tool_name="test_tool",
        arguments={"param1": closing_month, "param2": reference_date},
    )
    if not _successful(parameter_lookup):
        return parameter_lookup

    parameter_rows = _composite_score_parameter_rows(parameter_lookup)
    if not parameter_rows:
        # 빈 override와 실제 MCP 결과 모두 대상이 없으면 첫 조회 결과를 terminal로 쓴다.
        return parameter_lookup

    detail_results: list[McpExecutionResult] = []
    for parameter_index, parameter_row in enumerate(parameter_rows):
        code = str(parameter_row["code"]).strip()
        detail_result = await context.paginate(
            # code 문자열 대신 index를 써서 특수문자·중복 code가 request ID를 깨지 않게 한다.
            step_code=f"COMPOSITE_SCORE_PAGES_{parameter_index:04d}",
            tool_name="test_tool",
            initial_arguments={
                "param1": closing_month,
                "param2": reference_date,
                # 실제 MCP 요청 필드명이 다르면 이 key만 변경한다.
                "code": code,
            },
            next_arguments=_all_next_key_arguments,
            max_pages=1000,
            # 한 코드가 1001이어도 나머지 코드 조회를 계속해야 전체 무데이터 여부를
            # 판정할 수 있다. 실제 ERROR는 아래에서 즉시 terminal로 반환한다.
            error_policy="continue",
        )
        if (
            not detail_result.succeeded
            or detail_result.outcome == "ERROR"
            or detail_result.backend == "disabled"
            or detail_result.error
        ):
            return detail_result
        detail_results.append(detail_result)

    # 마지막 detail_result만 반환하지 않는다. 코드별 terminal 결과를 다시 합쳐
    # 모두 1001이면 최종 business_code=1001/NO_DATA가 output으로 전달되게 한다.
    return context.combine_results(
        step_code="COMPOSITE_SCORE_DETAILS",
        tool_name="test_tool",
        results=detail_results,
        metadata={"parameterCount": len(parameter_rows)},
    )


def _composite_score_parameter_rows(
    lookup: McpExecutionResult,
) -> list[dict[str, Any]]:
    """첫 MCP 결과 또는 개발용 override를 ``code/code_name`` 목록으로 정규화한다.

    실제 결과가 ``data=[{"code": ...}]``이거나 objVal 내부에 같은 목록을 담는
    경우를 모두 찾는다. 출력 schema가 확정되면 이 함수만 해당 구조에 맞게 좁힌다.
    """

    source: Any = (
        list(COMPOSITE_SCORE_PARAMETER_OVERRIDE)
        if COMPOSITE_SCORE_PARAMETER_OVERRIDE
        else extract_data_items(lookup.result or {})
    )
    return _normalize_lookup_codes(source)


def parameters_from_lookup(lookup: McpExecutionResult) -> list[dict[str, Any]]:
    """실제 조회 결과의 코드와 코드명만 정제한다."""
    return _normalize_lookup_codes(extract_data_items(lookup.result or {}))


def _normalize_lookup_codes(source: Any) -> list[dict[str, Any]]:
    candidates: list[Mapping[str, Any]] = []

    def collect(value: Any) -> None:
        if isinstance(value, Mapping):
            if "code" in value:
                candidates.append(value)
            for child in value.values():
                if isinstance(child, (Mapping, list, tuple)):
                    collect(child)
            return
        if isinstance(value, (list, tuple)):
            for child in value:
                collect(child)

    collect(source)
    rows: list[dict[str, Any]] = []
    seen_codes: set[str] = set()
    for item in candidates:
        code = str(item.get("code", "")).strip()
        if not code or code in seen_codes:
            continue
        seen_codes.add(code)
        rows.append(
            {
                "code": code,
                "code_name": str(item.get("code_name", "")).strip(),
            }
        )
    return rows


def _all_next_key_arguments(
    page: McpExecutionResult,
    _page_number: int,
) -> Mapping[str, Any] | None:
    """nextkey 전체가 비었을 때만 종료하고 gridct를 다음 인자로 전달한다.

    ``gridct``는 이 MCP가 반환하는 다음 페이지 크기이며, MCP 요청 계약에 맞춰
    ``no1PgeSize``라는 이름으로 넘긴다. 이 종료 규칙은 이 도구 전용이므로 다른
    MCP는 해당 시나리오 파일에 별도 callback을 작성한다.
    """

    if not _successful(page) or page.result is None:
        return None
    data_items = extract_data_items(page.result)
    next_items = [
        item
        for item in data_items
        if "nextkey" in str(item.get("objId", "")).casefold()
    ]
    if not next_items:
        return None
    next_arguments: dict[str, Any] = {
        str(item.get("objId", "")).strip(): item.get("objVal")
        for item in next_items
        if str(item.get("objId", "")).strip()
    }
    if not next_arguments:
        return None

    # 하나라도 채워져 있으면 빈 값을 포함한 모든 nextkey를 다음 요청으로 보낸다.
    if all(
        value is None or not str(value).strip()
        for value in next_arguments.values()
    ):
        return None

    gridct_item = next(
        (
            item
            for item in data_items
            if str(item.get("objId", "")).strip().casefold() == "gridct"
        ),
        None,
    )
    if gridct_item is None:
        raise ValueError("다음 페이지 nextkey는 존재하지만 gridct 항목이 없습니다.")
    raw_gridct = gridct_item.get("objVal")
    if isinstance(raw_gridct, bool):
        raise ValueError("gridct는 bool이 아닌 정수여야 합니다.")
    try:
        gridct = int(str(raw_gridct).strip().replace(",", ""))
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"gridct를 정수로 변환할 수 없습니다: {raw_gridct!r}"
        ) from exc
    if gridct < 0:
        raise ValueError("gridct는 0 이상의 정수여야 합니다.")

    next_arguments["no1PgeSize"] = gridct
    return next_arguments


async def composite_conversion_excluded(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """환산 미반영 내역을 nextkey가 끝날 때까지 모두 조회한다."""

    return await context.paginate(
        step_code="EXCLUDED_PAGES",
        tool_name="test_tool",
        initial_arguments={
            "param1": month_value(
                context.subagent.parameters,
                today=date.today(),
                default_month="CURRENT",
            ),
            "param2": context.employee_id,
        },
        next_arguments=_all_next_key_arguments,
        max_pages=1000,
        error_policy="fail_fast",
    )


async def unregistered_member_summary(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    return await context.call(
        step_code="UNREGISTERED_SUMMARY",
        tool_name="test_tool",
        arguments={
            "param1": month_value(
                context.subagent.parameters,
                today=date.today(),
                default_month="CURRENT",
            ),
            "param2": "",
        },
    )


async def disposal_fee_summary(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    return await context.call(
        step_code="DISPOSAL_SUMMARY",
        tool_name="test_tool",
        arguments={
            "param1": month_value(
                context.subagent.parameters,
                today=date.today(),
                default_month="PREVIOUS",
            ),
            "param2": "",
        },
    )


async def fee_item_details(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    return await context.call(
        step_code="FEE_ITEMS",
        tool_name="test_tool",
        arguments={
            "param1": month_value(
                context.subagent.parameters,
                today=date.today(),
                default_month="PREVIOUS",
            ),
            "param2": "",
        },
    )


async def withholding_tax(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    reference_year = text(context.subagent.parameters.get("reference_year"))
    return await context.call(
        step_code="WITHHOLDING_TAX",
        tool_name="test_tool",
        arguments={
            "param1": reference_year or str(date.today().year - 1),
            "param2": "",
        },
    )


async def withholding_tax_fax_send(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """독립 팩스 detail: Python action 완료 후 실제 전송 도구를 호출한다."""

    action_values = WITHHOLDING_TAX_FAX_NUMBER_ACTION.require(
        context.subagent.parameters
    )
    # 프론트가 order 1~3으로 입력한 세 필드는 action 검증 단계에서 각각의
    # parameter로 복원된다. MCP에는 숫자를 순서대로 결합한 한 값만 전달한다.
    fax_number = "".join(
        (
            action_values["fax_part_1"],
            action_values["fax_part_2"],
            action_values["fax_part_3"],
        )
    )
    return await context.call(
        step_code="WITHHOLDING_TAX_FAX_SEND",
        tool_name=WITHHOLDING_TAX_FAX_TOOL_NAME,
        arguments={
            "bearerToken": text(context.request_context.get("access_token")),
            "employeeId": context.employee_id,
            "faxNumber": fax_number,
            "referenceYear": (
                text(context.subagent.parameters.get("reference_year"))
                or str(date.today().year - 1)
            ),
        },
        enabled=WITHHOLDING_TAX_FAX_TOOL_ENABLED,
        unavailable_message=WITHHOLDING_TAX_FAX_UNAVAILABLE_MESSAGE,
    )


# -------------------------------------------------------------------------
# 세부 시나리오별 MCP 결과 전처리·출력 함수
# -------------------------------------------------------------------------
# 아래 함수는 공통 columns 설정을 거치지 않는다. context.raw_result, data_items(),
# workflow, workflow_results를 원하는 방식으로 읽어 결과 구조와 화면 출력을 직접
# 결정한다. 도구 호출 함수와 같은 파일에 두어 입력·출력 계약을 함께 관리한다.


def _display(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list, tuple)):
        import json

        return json.dumps(value, ensure_ascii=False, default=str)
    return str(value)


def _first_value(items: list[dict[str, Any]], obj_id: str) -> Any:
    target = str(obj_id).strip()
    return next(
        (
            item.get("objVal")
            for item in items
            if str(item.get("objId", "")).strip() == target
        ),
        "",
    )


def _two_column_output(
    context: ScenarioMcpOutputContext,
    *,
    title: str,
    first_label: str,
    second_label: str,
    first_obj_id: str = "column1",
    second_obj_id: str = "column2",
) -> ScenarioMcpOutput:
    """단건 2개 컬럼 도구의 선택적 편의 함수.

    사용은 선택 사항이다. 목록·그리드·다단계 결과처럼 모양이 다른 시나리오는
    이 helper를 쓰지 않고 각 output 함수에서 context를 직접 파싱한다.
    """

    items = context.data_items()
    first_value = _first_value(items, first_obj_id)
    second_value = _first_value(items, second_obj_id)
    table = create_table_renderable(
        code="result-table",
        title=title,
        format="markdown",
        columns=("항목", "값"),
        rows=((first_label, first_value), (second_label, second_value)),
    )
    return ScenarioMcpOutput(
        data={"llm_markdown": table.content},
        renderables=[table],
    )


def performance_summary_total_output(
    context: ScenarioMcpOutputContext,
) -> ScenarioMcpOutput:
    items = context.data_items()
    rows = [(item.get("objId", ""), item.get("objVal", "")) for item in items]
    table = create_table_renderable(
        code="result-table",
        title="실적 종합 조회 결과",
        format="markdown",
        columns=("항목", "값"),
        rows=rows,
    )
    return ScenarioMcpOutput(
        data={"llm_markdown": table.content},
        renderables=[table],
    )


def composite_conversion_score_output(
    context: ScenarioMcpOutputContext,
) -> ScenarioMcpOutput:
    """code별 페이지 결과를 그룹화한다.

    최종 업무 컬럼·문장·표는 이 함수에서 하드코딩해 변경한다. 현재 기본 출력은
    code/code_name별 페이지 수와 no1Grid 행 수를 보여 주고, ``data.groups``에는
    각 페이지 원본과 평탄화된 grid 전체를 보존한다.
    """

    lookup = next(
        (
            result
            for result in context.workflow_results
            if result.workflow_step_code == "COMPOSITE_SCORE_PARAMETERS"
        ),
        None,
    )
    parameter_rows = (
        _composite_score_parameter_rows(lookup)
        if lookup is not None and _successful(lookup)
        else []
    )
    groups: list[dict[str, Any]] = []

    for result in context.workflow_results:
        step_code = str(result.workflow_step_code)
        if not (
            result.workflow_is_aggregate
            and step_code.startswith("COMPOSITE_SCORE_PAGES_")
            and isinstance(result.result, Mapping)
        ):
            continue
        try:
            parameter_index = int(step_code.rsplit("_", 1)[-1])
        except ValueError as exc:
            from app.error_mail import collect_error_mail
            collect_error_mail(category="에이전트 오류", subject="복합환산 항목 구분 실패",
                               exc=exc, stage="mcp.composite.group_parse")
            capture_langfuse_error(exc, stage="mcp.composite.parameter_index.parse")
            continue
        parameter_row = (
            parameter_rows[parameter_index]
            if parameter_index < len(parameter_rows)
            else {"code": "", "code_name": ""}
        )
        raw_pages: list[dict[str, Any]] = []
        grid_rows: list[dict[str, Any]] = []
        batches = result.result.get("batches", [])
        if not isinstance(batches, list):
            batches = []

        for page_index, batch in enumerate(batches):
            if not isinstance(batch, Mapping):
                continue
            raw_result = batch.get("result")
            raw_pages.append(
                {
                    "page": page_index + 1,
                    "arguments": dict(batch.get("arguments", {}))
                    if isinstance(batch.get("arguments"), Mapping)
                    else {},
                    "result": raw_result,
                }
            )
            try:
                page_items = extract_data_items(raw_result)
            except ValueError as exc:
                from app.error_mail import collect_error_mail
                collect_error_mail(category="에이전트 오류", subject="복합환산 페이지 해석 실패",
                                   exc=exc, stage="mcp.composite.page_parse")
                capture_langfuse_error(exc, stage="mcp.composite.page.parse")
                continue
            for item in page_items:
                if str(item.get("objId", "")).strip().casefold() != "no1grid":
                    continue
                for field_items in _flatten_grid_field_rows(item.get("objVal")):
                    row = {
                        str(field.get("objId", "")).strip(): field.get("objVal")
                        for field in field_items
                        if str(field.get("objId", "")).strip()
                    }
                    if row:
                        grid_rows.append({"_page": page_index + 1, **row})

        groups.append(
            {
                "code": parameter_row.get("code", ""),
                "code_name": parameter_row.get("code_name", ""),
                "pageCount": len(raw_pages),
                "gridRows": grid_rows,
                # Postman/tester에서 각 페이지 MCP 원본을 그대로 확인할 수 있다.
                "rawPages": raw_pages,
            }
        )

    summary_rows = [
        (
            group["code"],
            group["code_name"],
            group["pageCount"],
            len(group["gridRows"]),
        )
        for group in groups
    ]
    total_grid_rows = sum(len(group["gridRows"]) for group in groups)
    table = create_table_renderable(
        code="composite-score-summary-table",
        title="복합환산 코드별 조회 결과",
        format="markdown",
        columns=("코드", "코드명", "페이지 수", "상세 건수"),
        rows=summary_rows,
    )
    return ScenarioMcpOutput(
        data={
            "llm_markdown": table.content,
            # tester/debug용 정제 구조는 유지하되 LLM에는 llm_markdown만 전달한다.
            "parameterRows": parameter_rows,
            "groups": groups,
            "totalGridRowCount": total_grid_rows,
        },
        renderables=[table],
        metadata={
            "preprocessor": "performance_fee.composite_conversion_score_output",
            "parameterSource": (
                "hardcoded_override"
                if COMPOSITE_SCORE_PARAMETER_OVERRIDE
                else "COMPOSITE_SCORE_PARAMETERS"
            ),
        },
    )


def _flatten_grid_field_rows(value: Any) -> list[list[dict[str, Any]]]:
    """중첩 list인 no1Grid objVal을 ``[{objId, objVal}, ...]`` 행으로 푼다."""

    if not isinstance(value, list):
        return []
    if value and all(
        isinstance(item, Mapping) and "objId" in item
        for item in value
    ):
        return [[dict(item) for item in value]]
    rows: list[list[dict[str, Any]]] = []
    for child in value:
        rows.extend(_flatten_grid_field_rows(child))
    return rows


def composite_conversion_excluded_output(
    context: ScenarioMcpOutputContext,
) -> ScenarioMcpOutput:
    """모든 페이지의 no1Grid만 행 단위로 합치고 공통 항목은 1회만 보존한다."""
    parsed = extract_paged_grid_data(context)
    grid_rows = parsed["gridRows"]
    grid_columns = sorted({key for row in grid_rows for key in row if key != "_page"})
    table_rows = [
        (row.get("_page", ""), *(row.get(column, "") for column in grid_columns))
        for row in grid_rows
    ]
    table = create_table_renderable(
        code="excluded-grid-table",
        title="환산 미반영 내역 조회 결과",
        format="markdown",
        columns=("페이지", *grid_columns),
        rows=table_rows,
    )
    return ScenarioMcpOutput(
        data={"llm_markdown": table.content, **parsed},
        renderables=[table],
        metadata={
            "preprocessor": "performance_fee.composite_conversion_excluded_output",
            "commonItemSource": "first_page_only",
            "gridSource": "all_pages.no1Grid",
        },
    )


def extract_paged_grid_data(context: ScenarioMcpOutputContext) -> dict[str, Any]:
    """전 페이지의 그리드 행과 첫 페이지의 공통 항목을 분리한다."""
    common_items: list[dict[str, Any]] = []
    grid_rows: list[dict[str, Any]] = []
    control_ids = {"gridct"}

    for item in context.data_items():
        obj_id = str(item.get("objId", "")).strip()
        call = item.get("_function_call", {})
        page_index = int(call.get("index", 0)) if isinstance(call, Mapping) else 0

        # 페이지마다 바뀌는 내부 grid만 전체 페이지에서 합친다.
        if obj_id.casefold() == "no1grid":
            for field_items in _flatten_grid_field_rows(item.get("objVal")):
                row = {
                    str(field.get("objId", "")).strip(): field.get("objVal")
                    for field in field_items
                    if str(field.get("objId", "")).strip()
                }
                if row:
                    grid_rows.append({"_page": page_index + 1, **row})
            continue

        # nextkey/gridct와 2페이지 이후의 반복 공통 항목은 화면 데이터에서 제외한다.
        if (
            page_index == 0
            and "nextkey" not in obj_id.casefold()
            and obj_id.casefold() not in control_ids
        ):
            common_items.append(dict(item))

    aggregate_result = (
        context.execution.result
        if isinstance(context.execution.result, Mapping)
        else {}
    )
    execution_summary = aggregate_result.get("execution", {})
    page_count = (
        execution_summary.get("pageCount", 0)
        if isinstance(execution_summary, Mapping)
        else 0
    )
    return {"commonItems": common_items, "gridRows": grid_rows, "pageCount": page_count}


def unregistered_member_summary_output(context: ScenarioMcpOutputContext) -> ScenarioMcpOutput:
    return _two_column_output(context, title="미등록 회원 현황 조회 결과", first_label="유형", second_label="건수")


def disposal_fee_summary_output(context: ScenarioMcpOutputContext) -> ScenarioMcpOutput:
    lookup = next(
        (item for item in context.results_for("DISPOSAL_MASTER_CODES") if _successful(item)),
        None,
    )
    parsed = extract_paged_grid_data(context)
    grid_rows = parsed["gridRows"]
    if lookup is None and not grid_rows and not context.execution.workflow_is_aggregate:
        return _two_column_output(context, title="폐기 환산 및 회입 수수료 조회 결과", first_label="폐기환산정보", second_label="회입수수료")

    code_rows = parameters_from_lookup(lookup) if lookup is not None else []
    code_names = {row["code"]: row["code_name"] for row in code_rows if row["code_name"]}
    totals = {code: (0, Decimal(0), Decimal(0)) for code in code_names}
    for row in grid_rows:
        code = text(row.get("trnCausDvC"))
        if code not in totals:
            continue
        count, score, fee = totals[code]
        totals[code] = (
            count + 1,
            score + Decimal(text(row.get("dsuTrnCvtPc")).replace(",", "") or "0"),
            fee + Decimal(text(row.get("trnFe")).replace(",", "") or "0"),
        )
    table_rows = [
        (code_names[code], count, format(score, "f"), format(fee, "f"))
        for code, (count, score, fee) in totals.items()
        if count or score or fee
    ]
    table = create_table_renderable(
        code="disposal-fee-summary-table",
        title="폐기 환산실적",
        columns=("코드명", "건수", "점수", "수수료"),
        rows=table_rows,
    )
    return ScenarioMcpOutput(
        data={"llm_markdown": table.content if table_rows else PERFORMANCE_FEE_NO_DATA_ANSWER},
        renderables=[table] if table_rows else [],
    )


def fee_item_details_output(context: ScenarioMcpOutputContext) -> ScenarioMcpOutput:
    return _two_column_output(context, title="항목별 수수료 조회 결과", first_label="수수료항목", second_label="수수료금액")


def withholding_tax_output(context: ScenarioMcpOutputContext) -> ScenarioMcpOutput:
    return _two_column_output(context, title="원천징수 내역 조회 결과", first_label="원천징수항목", second_label="원천징수금액")


def withholding_tax_fax_send_output(
    context: ScenarioMcpOutputContext,
) -> ScenarioMcpOutput:
    if context.execution.backend == "disabled":
        message = (
            context.execution.user_message
            or WITHHOLDING_TAX_FAX_UNAVAILABLE_MESSAGE
        )
    elif context.execution.succeeded and context.execution.outcome == "SUCCESS":
        message = WITHHOLDING_TAX_FAX_SUCCESS_MESSAGE
    else:
        message = context.execution.user_message or "팩스 전송 요청을 완료하지 못했습니다."
    return ScenarioMcpOutput(
        data={"raw_result": context.raw_result},
        answer=ScenarioAnswer(text=message),
    )


async def _performance_fee_data_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    """세부 시나리오별 정제 output으로 각각 LLM 답변과 상세 표를 만든다.

    고정 안내 detail은 이 함수에 연결하지 않으므로 표 없이 기존 고정답변으로
    종료된다. 조회 결과가 없거나 질문에 답할 근거가 없을 때도 표를 노출하지 않는다.
    LLM 호출은 스트리밍하지 않고 짧은 최종 문자열을 받은 뒤 공통 token SSE
    계층에 넘긴다.
    """

    answers: list[str] = []
    selected_renderables: list[dict[str, Any]] = []
    answer_types: list[dict[str, str]] = []
    llm_call_count = 0
    for item in context.items:
        formatted = item.execution.formatted_result
        if not isinstance(formatted, Mapping):
            raise ValueError(
                "PERFORMANCE_FEE LLM 답변에 정제된 MCP 결과가 없습니다: "
                f"detail={item.detail_scenario_code}"
            )
        data = formatted.get("data")
        if not isinstance(data, Mapping):
            raise ValueError(
                "PERFORMANCE_FEE output data는 llm_markdown object여야 합니다: "
                f"detail={item.detail_scenario_code}"
            )
        llm_markdown = str(data.get("llm_markdown") or "").strip()
        if not llm_markdown:
            raise ValueError(
                "PERFORMANCE_FEE output의 llm_markdown이 비어 있습니다: "
                f"detail={item.detail_scenario_code}"
            )
        raw_renderables = formatted.get("renderables", [])
        detail_renderables = (
            [
                dict(value)
                for value in raw_renderables
                if isinstance(value, Mapping)
            ]
            if isinstance(raw_renderables, list)
            else []
        )

        llm_call_count += 1
        generated = await _generate_performance_fee_answer(
            context,
            detail_scenario_code=item.detail_scenario_code,
            query=item.query,
            parameters=formatted.get("parameters", {}),
            llm_markdown=llm_markdown,
        )
        answer_type = generated.answer_type
        if answer_type == "NO_DATA":
            answer = PERFORMANCE_FEE_NO_DATA_ANSWER
        else:
            answer = generated.answer.strip()
            if not answer and not detail_renderables:
                raise ValueError("PERFORMANCE_FEE LLM 답변이 비어 있습니다.")
            if not answer:
                # 스키마는 빈 문자열을 막지 못한다. DATA_GROUNDED이면 코드가 실제
                # 조회 데이터로 만든 표가 아래에 붙으므로, 수치를 지어내지 않는
                # 안내 문장으로 대체해 요청 전체를 실패시키지 않는다.
                logger.warning(
                    "FLOW PERFORMANCE_FEE 답변 정규화 | 세부시나리오=%s | "
                    "DATA_GROUNDED+빈답변 → 표 안내 문장",
                    item.detail_scenario_code,
                )
                answer = PERFORMANCE_FEE_TABLE_ONLY_ANSWER

        if answer_type == "DATA_GROUNDED":
            # 이름·사번은 LLM 생성값을 신뢰하지 않고 요청 문맥의 실제 값으로만
            # 구성한다. 모델이 예시 식별자를 실수로 붙여도 먼저 제거한다.
            answer = _strip_llm_user_prefix(answer)
            user_prefix = _performance_fee_user_prefix(context.request_user)
            if user_prefix:
                answer = f"{user_prefix} {answer}".strip()

        answers.append(answer)
        answer_types.append(
            {
                "detailScenarioCode": item.detail_scenario_code,
                "answerType": answer_type,
            }
        )
        if answer_type == "DATA_GROUNDED":
            selected_renderables.extend(detail_renderables)

    return ScenarioRagOutput(
        answer="\n\n".join(answers),
        # 조회 데이터는 검색 문서가 아니므로 내부 출처 문서로 기록하지 않는다.
        source_documents=[],
        # 각 세부 시나리오 LLM이 데이터 기반이라고 한 표만 선택적으로 붙인다.
        renderables=selected_renderables,
        metadata={
            "answerTypes": answer_types,
            "detailScenarioCodes": [
                item.detail_scenario_code for item in context.items
            ],
            "llmCallCount": llm_call_count,
        },
    )


async def _single_detail_answer(
    context: ScenarioRagOutputContext,
    expected_detail_code: str,
) -> ScenarioRagOutput:
    """registry의 시나리오별 answer handler가 공유하는 안전 경계."""

    if len(context.items) != 1:
        raise ValueError(
            "PERFORMANCE_FEE answer handler에는 detail 한 건만 전달해야 합니다."
        )
    actual = context.items[0].detail_scenario_code.strip().upper()
    if actual != expected_detail_code:
        raise ValueError(
            "PERFORMANCE_FEE answer handler detail이 일치하지 않습니다: "
            f"expected={expected_detail_code}, actual={actual}"
        )
    return await _performance_fee_data_answer(context)


async def performance_summary_total_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    return await _single_detail_answer(context, "PERFORMANCE_SUMMARY_TOTAL")


async def composite_conversion_score_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    return await _single_detail_answer(context, "COMPOSITE_CONVERSION_SCORE")


async def composite_conversion_excluded_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    return await _single_detail_answer(context, "COMPOSITE_CONVERSION_EXCLUDED")


async def unregistered_member_summary_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    return await _single_detail_answer(context, "UNREGISTERED_MEMBER_SUMMARY")


async def disposal_fee_summary_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    return await _single_detail_answer(context, "DISPOSAL_FEE_SUMMARY")


async def fee_item_details_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    return await _single_detail_answer(context, "FEE_ITEM_DETAILS")


async def withholding_tax_answer(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    return await _single_detail_answer(context, "WITHHOLDING_TAX")


def _performance_fee_user_prefix(request_user: Mapping[str, Any]) -> str:
    """신뢰 가능한 요청 문맥으로만 PERFORMANCE_FEE 사용자 접두어를 만든다."""

    name = str(request_user.get("name") or "").strip()
    employee_id = str(request_user.get("id") or "").strip()
    if name and employee_id:
        return f"{name}({employee_id})님의"
    if name:
        return f"{name}님의"
    if employee_id:
        return f"{employee_id}님의"
    return ""


def _strip_llm_user_prefix(answer: str) -> str:
    """LLM이 임의 생성한 이름·사번 접두어를 최종 답변에서 제거한다."""

    without_id = re.sub(
        r"^\s*[^\n()]{1,50}\([^\n()]{1,30}\)\s*님의\s*",
        "",
        answer,
        count=1,
    )
    return re.sub(
        r"^\s*[^\s\n]{1,30}님의\s*",
        "",
        without_id,
        count=1,
    ).strip()


async def _generate_performance_fee_answer(
    context: ScenarioRagOutputContext,
    *,
    detail_scenario_code: str,
    query: str,
    parameters: Any,
    llm_markdown: str,
) -> PerformanceFeeAnswerOutput:
    parameter_text = json.dumps(parameters, ensure_ascii=False, default=str)
    human_prompt = (
        "[최우선: 데이터 상태와 질문 해석을 분리]\n"
        "1. 사용자 질문·세부 질문을 기준으로 데이터를 걸러내지 말고, 아래 Markdown의 "
        "모든 표·모든 행의 실제 업무 수치를 먼저 확인하세요. "
        "0이 아닌 업무 수치가 하나라도 있으면 answer_type은 반드시 DATA_GROUNDED입니다. "
        "다른 항목이 0이거나 질문 항목이 없더라도 NO_DATA가 아닙니다. "
        "모든 업무 수치가 0·빈 값이거나 데이터가 전혀 없을 때만 NO_DATA입니다. "
        "조회월·사번·코드·페이지 번호는 업무 수치에서 제외합니다.\n"
        "2. 그 다음 현재 시나리오의 조회값만 간결하게 답하세요. "
        "질문한 항목 값이 없으면 제공된 전체 총계로 요약하세요. "
        "질문이 여러 개라는 이유, 질문 전체에 답하지 못한다는 이유, 다른 담당 항목이 "
        "없다는 이유로 이미 정한 DATA_GROUNDED를 NO_DATA로 바꾸지 마세요. "
        "다른 매칭의 항목 누락을 언급하지 말고 숫자를 만들거나 새로 계산하지 마세요.\n\n"
        "이번 답변은 현재 세부 시나리오의 조회 요청만 담당합니다. "
        "전체 질문의 다른 매칭 요청은 제외하고, 지급일 등 고정 안내를 생성하지 마세요.\n\n"
        f"전체 사용자 질문(문맥 전용, 전체를 이 호출에서 답하지 않음):\n{context.master_query}\n\n"
        f"세부 질문:\n{query}\n\n"
        f"세부 시나리오:\n{detail_scenario_code}\n\n"
        f"조회 파라미터:\n{parameter_text}\n\n"
        f"정제된 PERFORMANCE_FEE 조회 데이터(Markdown):\n{llm_markdown}\n\n"
        "[최종 answer 작성 규칙]\n"
        "현재 담당의 조회 숫자·총계를 한두 문장으로 답한 뒤 끝내세요. "
        "다른 요청에 답하지 않은 이유를 설명하지 마세요. "
        "예: 실적과 수수료를 함께 물어도 실적 담당 답변은 실적 총점·건수로 끝냅니다. "
        "'수수료 내역은 제공된 데이터에 없습니다', '수수료는 별도 조회가 필요합니다', "
        "'실적만 확인 가능합니다' 같은 덧붙임을 쓰지 마세요. "
        "수수료 담당은 자신의 실제 수수료 금액을 정상적으로 답하면 됩니다. "
        "이는 특정 단어를 금지하는 규칙이 아니라 다른 매칭 요청에 대한 부연을 "
        "생성하지 않는 범위 규칙입니다."
    )
    if context.llm is None:
        raise RuntimeError("PERFORMANCE_FEE 답변 생성에 LLM이 필요합니다.")
    try:
        structured_llm = context.llm.with_structured_output(
            PerformanceFeeAnswerOutput,
            method="json_schema",
            strict=True,
        )
        generated = await structured_llm.ainvoke(
            [
                SystemMessage(content=context.system_prompt),
                HumanMessage(content=human_prompt),
            ]
        )
        return PerformanceFeeAnswerOutput.model_validate(generated)
    except Exception as exc:
        log_failure_diagnostic(
            stage="PERFORMANCE_FEE 최종 답변 LLM 스트리밍",
            code_location=(
                "app/mcp/scenarios/performance_fee.py:"
                "_generate_performance_fee_answer"
            ),
            exc=exc,
            likely_cause="GenOS LLM 연결·인증·모델 오류 또는 스트림 연결 종료",
            corrective_action="PERFORMANCE_FEE 답변 프롬프트와 GenOS 설정을 확인하세요.",
            retry_count=context.max_retries,
            context={
                "detail_scenario_codes": [
                    item.detail_scenario_code for item in context.items
                ],
                "detail_scenario_code": detail_scenario_code,
            },
        )
        raise

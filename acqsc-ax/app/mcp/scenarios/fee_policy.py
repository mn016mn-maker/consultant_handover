"""FEE_POLICY 수수료·환산점수 기준 조회의 MCP 입력부터 RAG 답변까지 담당한다.

하나의 세부 시나리오(``FEE_CONVERSION_CRITERIA``)에서 서브에이전트가 고른
``lookup_scope`` 값으로 어떤 문서를 읽을지 정한다.

| lookup_scope   | 질문 유형                               | 조회 문서                    |
|----------------|-----------------------------------------|------------------------------|
| ``CARD_SALES`` | 카드 판매·유치·접수 가능 여부            | 판매가능 상품                |
| ``CARD_FEE``   | 특정 카드의 상품군·환산점수·수수료       | 판매가능 상품 + 수수료기준   |
| ``FEE_CRITERIA``| 카드와 무관한 수수료·환산 기준          | 수수료기준                   |

판매가능 상품 문서는 카드명과 그 외 정보가 행으로 들어 있는 100행 이하의
마크다운 표 하나이며 문서 전체가 한 건으로 임베딩되어 있다. 카드명은
``플래티넘``→``PLATINUM``, ``더원``→``THE 1``처럼 의미로 찾아야 하므로 코드로
매칭하지 않고 두 단계로 처리한다.

1. 카드 행 선택(LLM): 문서 표의 각 행에 번호를 붙여 LLM에 주고, 사용자가 말한
   카드명마다 해당 행 번호와 상태(FOUND/AMBIGUOUS/NOT_FOUND)만 구조화 출력으로
   받는다. 상품명이나 값을 옮겨 적게 하지 않는다.
2. 검증·추출(코드): 받은 번호가 실제 행인지 확인하고 원문 행을 그대로 잘라
   헤더와 함께 답변 LLM에 넘긴다. 비슷한 이름의 다른 카드는 답변 단계에서
   보이지 않는다. 후보가 여럿이면 어느 카드인지 되묻고, 모두 없으면 정해진
   문구로 답한다. 이 두 경우는 답변 LLM을 호출하지 않는다.

특정 카드를 묻지 않는 목록 질문은 선택 단계를 건너뛰고 표 전체를 넘긴다.

RAG 검색 전에 반드시 유치조직 구분을 확정한다.

1. ``get_recruiter_info(atrRgno, bearerToken)``를 호출한다.
2. 결과가 ``arOgDvC=10``, ``arQlfEyn=Y``, ``agtDvC=T``를 모두 만족하면 특화로
   구분하고 특화SC 수수료기준 + 일반SC 판매가능 상품 문서를 사용한다.
3. 그 밖의 경우에는 MCP 결과를 사용하지 않고 로그인한 모집인의 사번에서
   파생된 유치조직구분코드로 일반/제휴/복합 문서를 선택한다.

검색은 chunk가 아니라 doc 단위로 동작해 문서 전체 본문을 한 건으로 돌려준다.
그래서 2차 검색, 검색 점수 임계값, Reranking을 사용하지 않는다. 문서번호,
도구명, 카드 선택 프롬프트 같은 FEE_POLICY 커스터마이징 값은 모두 이 파일 상단에서
관리한다. 다른 RAG 에이전트의 규칙과 섞지 않는다.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.mcp.models import McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios.contracts import (
    ScenarioRagOutput,
    ScenarioRagOutputContext,
)
from app.mcp.scenarios.helpers import text
from app.observability import log_failure_diagnostic, logger
from app.streaming import split_text
from app.subagents.fixed_responses import get_rag_fixed_response


FEE_POLICY_RAG_DETAIL_CODE = "FEE_CONVERSION_CRITERIA"

_NO_DOCUMENTS_ANSWER = get_rag_fixed_response("FEE_POLICY", "NO_DOCUMENTS")
_NOT_ANSWERABLE_ANSWER = get_rag_fixed_response("FEE_POLICY", "NOT_ANSWERABLE")
_CARD_NOT_FOUND_ANSWER = get_rag_fixed_response("FEE_POLICY", "CARD_NOT_FOUND")
_CARD_AMBIGUOUS_ANSWER = get_rag_fixed_response("FEE_POLICY", "CARD_AMBIGUOUS")


# ---------------------------------------------------------------------------
# FEE_POLICY 유치조직 구분 커스터마이징 지점
# ---------------------------------------------------------------------------
# 모집인 정보 조회 MCP. 운영 계약이 바뀌면 이 세 값과 아래 arguments만 바꾼다.
RECRUITER_INFO_TOOL_NAME = "get_recruiter_info"
RECRUITER_INFO_STEP_CODE = "FEE_POLICY_RECRUITER_INFO"
RECRUITER_INFO_ENABLED = True

# 특화 판정 조건. 세 값을 모두 만족할 때만 특화로 구분하고 나머지는 구분하지
# 않는다. 이 세 값은 모집인정보 MCP 응답의 코드 체계이며, 아래 사번 기반
# 유치조직구분코드와는 별개의 값이다.
SPECIALIZED_ORG_TYPE_CODE = "10"
SPECIALIZED_QUALIFICATION_FLAG = "Y"
SPECIALIZED_AGENT_TYPE_CODE = "T"

# 사번에서 파생된 유치조직구분코드 → 문서번호.
# 일반은 10, 제휴는 12, 복합은 13이다. 과거 일반 표기에 사용하던 11은 더 이상
# 사용하지 않으므로 이 표에 등록하지 않는다. 표에 없는 코드와 사번을 확인할 수
# 없는 요청은 임의 분류하지 않고 아래 기본 문서를 사용한다.
GENERAL_ORG_TYPE_CODE = "10"
AFFILIATE_ORG_TYPE_CODE = "12"
COMPOSITE_ORG_TYPE_CODE = "13"

FEE_DOCUMENT_ID_BY_ORG_TYPE_CODE: dict[str, str] = {
    # 일반SC 수수료기준_AI용_2604.docx
    GENERAL_ORG_TYPE_CODE: "ULD_20260001940000000001_00",
    # 제휴SC 수수료기준_AI용_2604.docx
    AFFILIATE_ORG_TYPE_CODE: "ULD_20260001940000000002_00",
    # 복합SC 수수료기준_AI용_2604.docx
    COMPOSITE_ORG_TYPE_CODE: "ULD_20260001940000000004_00",
}
# 특화SC 수수료기준_AI용_2604.docx
SPECIALIZED_FEE_DOCUMENT_ID = "ULD_20260001940000000003_00"

PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE: dict[str, str] = {
    # 일반SC 판매가능 상품.xlsx
    GENERAL_ORG_TYPE_CODE: "ULD_20260002410000000001_00",
    # 제휴SC 판매가능 상품.xlsx
    AFFILIATE_ORG_TYPE_CODE: "ULD_20260002410000000002_00",
    # 복합SC 판매가능 상품.xlsx
    COMPOSITE_ORG_TYPE_CODE: "ULD_20260002410000000003_00",
}
# 특화는 전용 판매가능 상품 문서가 없고 일반SC 판매가능 상품 문서를 사용한다.
SPECIALIZED_PRODUCT_DOCUMENT_ID = PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE[
    GENERAL_ORG_TYPE_CODE
]

# 사번으로 유치조직을 확정할 수 없을 때 사용할 기본 문서. 임의 분류를 피하기
# 위해 가장 넓게 적용되는 일반SC 문서를 사용한다.
DEFAULT_FEE_DOCUMENT_ID = FEE_DOCUMENT_ID_BY_ORG_TYPE_CODE[GENERAL_ORG_TYPE_CODE]
DEFAULT_PRODUCT_DOCUMENT_ID = PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE[
    GENERAL_ORG_TYPE_CODE
]

# 로그에만 사용하는 유치조직 이름이다.
ORG_TYPE_NAME_BY_CODE: dict[str, str] = {
    GENERAL_ORG_TYPE_CODE: "일반",
    AFFILIATE_ORG_TYPE_CODE: "제휴",
    COMPOSITE_ORG_TYPE_CODE: "복합",
}

# 답변에 쓰는 유치조직 표기다. 예: `일반SC 모집 가능한 상품이며 ...`,
# `일반SC는 모집 불가한 상품입니다.` 사번으로 유치조직을 확정할 수 없으면
# 일반SC 문서를 조회하므로 표기도 일반SC를 쓴다.
GENERAL_SALES_ORG_LABEL = "일반SC"
SPECIALIZED_SALES_ORG_LABEL = "특화SC"
SALES_ORG_LABEL_BY_ORG_TYPE_CODE: dict[str, str] = {
    GENERAL_ORG_TYPE_CODE: GENERAL_SALES_ORG_LABEL,
    AFFILIATE_ORG_TYPE_CODE: "제휴SC",
    COMPOSITE_ORG_TYPE_CODE: "복합모집인",
}


def with_topic_particle(label: str) -> str:
    """유치조직 표기에 은/는을 붙인다. 예: 일반SC는, 복합모집인은."""

    if not label:
        return label
    last = label[-1]
    if "가" <= last <= "힣" and (ord(last) - ord("가")) % 28:
        return f"{label}은"
    return f"{label}는"


# ---------------------------------------------------------------------------
# FEE_POLICY 문서 검색 MCP 커스터마이징 지점
# ---------------------------------------------------------------------------
# context.call에 전달하는 실제 MCP 도구명이다.
FEE_POLICY_SEARCH_TOOL_NAME = "databricks_search_vdb"

# arguments 본문은 내부망 qualification.py와 동일한 키/형식을 사용한다.
# columns에는 cnk_cn을 요청하지만 응답 본문은 content 키로 돌아온다.
# query/name/columns/top_k/dense_weight/filter/output_type 일곱 개만 사용하며
# top_k는 문자열, columns는 콤마로 구분한 단일 문자열이다.
FEE_POLICY_SEARCH_NAME = "msl001_search_hybrid"
FEE_POLICY_SEARCH_COLUMNS = "cnk_id, doc_id, tit_nm, orn_nm, cnk_cn"
FEE_POLICY_SEARCH_DENSE_WEIGHT = "0.5"

# output_type=doc은 chunk가 아니라 문서 전체 본문을 돌려준다. 그래서 조회
# 건수는 문서 한 건으로 고정이며 top_k를 올려도 더 가져올 내용이 없다.
FEE_POLICY_SEARCH_OUTPUT_TYPE = "doc"
FEE_POLICY_SEARCH_TOP_K = 1

FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE = "FEE_POLICY_DOCUMENT_SEARCH"
FEE_POLICY_PRODUCT_SEARCH_STEP_CODE = "FEE_POLICY_PRODUCT_SEARCH"

# 문서만으로 답할 수 없으면 고정답변을 내보낼지 결정한다.
FEE_POLICY_ANSWERABILITY_CHECK_ENABLED = True


# ---------------------------------------------------------------------------
# FEE_POLICY 조회 범위 커스터마이징 지점
# ---------------------------------------------------------------------------
# 서브에이전트 manifest의 lookup_scope.allowed_values와 같은 값이어야 한다.
LOOKUP_SCOPE_CARD_SALES = "CARD_SALES"
LOOKUP_SCOPE_CARD_FEE = "CARD_FEE"
LOOKUP_SCOPE_FEE_CRITERIA = "FEE_CRITERIA"

# (판매가능 상품 조회, 수수료기준 조회)
LOOKUP_SCOPE_DOCUMENTS: dict[str, tuple[bool, bool]] = {
    LOOKUP_SCOPE_CARD_SALES: (True, False),
    LOOKUP_SCOPE_CARD_FEE: (True, True),
    LOOKUP_SCOPE_FEE_CRITERIA: (False, True),
}
# 값이 없거나 모르는 값이면 기존 동작과 같이 수수료기준 문서만 조회한다.
DEFAULT_LOOKUP_SCOPE = LOOKUP_SCOPE_FEE_CRITERIA

# 최종 답변 LLM과 로그에 보여 줄 조회 범위 이름이다.
LOOKUP_SCOPE_NAMES: dict[str, str] = {
    LOOKUP_SCOPE_CARD_SALES: "카드 판매·유치 가능 여부(판매가능 상품 문서만 조회)",
    LOOKUP_SCOPE_CARD_FEE: (
        "카드 상품군·환산점수·수수료(판매가능 상품 문서 + 수수료기준 문서 조회)"
    ),
    LOOKUP_SCOPE_FEE_CRITERIA: "수수료·환산 기준(수수료기준 문서만 조회)",
}


# ---------------------------------------------------------------------------
# FEE_POLICY 카드 행 선택 커스터마이징 지점
# ---------------------------------------------------------------------------
# 판매가능 상품 문서에서 카드 상품명이 들어 있는 컬럼 후보다. 앞에서부터 먼저
# 발견된 컬럼을 상품명 컬럼으로 사용한다. 표에서 이 컬럼을 찾지 못하면 선택
# 단계를 건너뛰고 문서 전체를 답변 LLM에 넘긴다.
FEE_POLICY_PRODUCT_NAME_COLUMNS: tuple[str, ...] = ("상품명", "카드명", "카드상품명")

# 카드 행 선택 LLM의 시스템 프롬프트. 활성 answer-generation 버전 폴더 기준
# 상대 경로다.
FEE_POLICY_CARD_SELECTION_PROMPT = "rag/fee_policy/card_row_selection.md"
# 세부 시나리오 답변 지침(fee_conversion_criteria.md)을 등록한 manifest 키다.
# 공통 답변 서비스(app/answers.py)가 읽는 키와 같다.
ANSWER_PROMPT_MANIFEST_KEY = "scenario_answer_prompts"
_ANSWER_PROMPT_ROOT = (
    Path(__file__).resolve().parents[3] / "prompts" / "answer-generation"
)

# 카드명 하나에서 고를 수 있는 최대 행 수다. 넘으면 질문이 너무 넓다고 보고
# 어느 카드인지 되묻는다.
FEE_POLICY_MAX_SELECTED_ROWS_PER_CARD = 10

# 판매가능 상품 조회에 쓰는 검색 질문이다. 문서번호 filter로 문서가 이미 한
# 건으로 정해지므로 질문은 검색 점수에만 영향을 준다.
FEE_POLICY_PRODUCT_SEARCH_QUERY = "판매가능 상품 목록"

# terminal 결과 data의 문서 종류 표시 키와 값이다.
FEE_POLICY_DOCUMENT_TYPE_KEY = "fee_policy_document_type"
DOCUMENT_TYPE_PRODUCT = "판매가능 상품"
DOCUMENT_TYPE_SELECTED_PRODUCT = "판매가능 상품(질문한 카드)"
DOCUMENT_TYPE_UNCONFIRMED_CARD = "판매가능 상품 미확인 카드"
DOCUMENT_TYPE_FEE = "수수료기준"

# 조회 범위·카드명을 RAG output 단계로 넘기기 위해 terminal 결과에 넣는 키다.
FEE_POLICY_LOOKUP_KEY = "fee_policy_lookup"


# ---------------------------------------------------------------------------
# 유치조직 구분
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class FeePolicyOrgSelection:
    """한 요청에서 확정한 유치조직 구분과 검색 대상 문서번호."""

    org_type_name: str
    selection_reason: str
    fee_document_id: str
    product_document_id: str
    sales_org_label: str


def extract_recruiter_info(execution: McpExecutionResult) -> dict[str, str]:
    """``get_recruiter_info`` 결과에서 판정에 필요한 세 값을 뽑는다.

    운영 MCP가 평면 object, ``data`` object 또는 ``objId``/``objVal`` 행 배열 중
    어떤 형태로 응답해도 같은 키를 읽을 수 있도록 관용적으로 파싱한다. 값을
    찾지 못하면 빈 문자열을 돌려주고 특화로 구분하지 않는다.
    """

    wanted = ("arOgDvC", "arQlfEyn", "agtDvC")
    found: dict[str, str] = {name: "" for name in wanted}

    def absorb(source: Any) -> None:
        if isinstance(source, Mapping):
            object_id = str(source.get("objId", "")).strip()
            if object_id in found and not found[object_id]:
                found[object_id] = text(source.get("objVal"))
                return
            for name in wanted:
                if not found[name] and name in source:
                    found[name] = text(source.get(name))
            return
        if isinstance(source, list):
            for item in source:
                absorb(item)

    raw_result = execution.result
    absorb(raw_result)
    if isinstance(raw_result, Mapping):
        absorb(raw_result.get("data"))
    return found


def is_specialized_recruiter(recruiter_info: Mapping[str, str]) -> bool:
    """특화 유치조직 조건 세 가지를 모두 만족하는지 판정한다."""

    return (
        text(recruiter_info.get("arOgDvC")) == SPECIALIZED_ORG_TYPE_CODE
        and text(recruiter_info.get("arQlfEyn")).upper()
        == SPECIALIZED_QUALIFICATION_FLAG
        and text(recruiter_info.get("agtDvC")).upper()
        == SPECIALIZED_AGENT_TYPE_CODE
    )


def fee_policy_document_filter(document_id: str) -> str:
    """문서 한 건으로 검색 범위를 제한하는 filter 문자열.

    내부망 검색은 ``blsm_doc_id``가 아니라 ``doc_id``로 필터링한다. 이 값에는
    실제로 역슬래시가 없다. raw HTTP JSON의 ``\\"`` 표기는 문자열 내부 따옴표를
    나타내기 위한 JSON 표기일 뿐이다.
    """

    return f'{{"doc_id":["{text(document_id)}"]}}'


def _org_selection_from_employee_number(
    recruitment_org_type_code: str,
) -> FeePolicyOrgSelection:
    """사번에서 파생된 유치조직구분코드로 두 문서를 확정한다."""

    code = text(recruitment_org_type_code)
    return FeePolicyOrgSelection(
        org_type_name=ORG_TYPE_NAME_BY_CODE.get(code, "일반(기본값)"),
        selection_reason="사번",
        fee_document_id=FEE_DOCUMENT_ID_BY_ORG_TYPE_CODE.get(
            code,
            DEFAULT_FEE_DOCUMENT_ID,
        ),
        product_document_id=PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE.get(
            code,
            DEFAULT_PRODUCT_DOCUMENT_ID,
        ),
        sales_org_label=SALES_ORG_LABEL_BY_ORG_TYPE_CODE.get(
            code,
            GENERAL_SALES_ORG_LABEL,
        ),
    )


async def _resolve_org_selection(
    context: ScenarioMcpHandlerContext,
) -> FeePolicyOrgSelection:
    """검색 대상 수수료기준·판매가능 상품 문서와 선택 사유를 확정한다."""

    recruitment_org_type_code = text(
        context.request_context.get("recruitment_org_type_code")
    )
    if not RECRUITER_INFO_ENABLED:
        logger.info(
            "======== 수수료기준 유치조직 판정\n"
            "모집인정보MCP=비활성\n사번유치조직구분코드=%s",
            recruitment_org_type_code or "없음",
        )
        return _org_selection_from_employee_number(recruitment_org_type_code)

    recruiter_info_result = await context.call(
        step_code=RECRUITER_INFO_STEP_CODE,
        tool_name=RECRUITER_INFO_TOOL_NAME,
        arguments={
            "atrRgno": text(context.employee_id),
            "bearerToken": text(context.request_context.get("access_token")),
        },
    )
    if not recruiter_info_result.succeeded or (
        recruiter_info_result.outcome == "ERROR"
    ):
        # 모집인 정보를 확인하지 못하면 특화로 구분하지 않는다. 답변을 막지
        # 않고 사번 기준 문서로 검색을 이어간다.
        logger.info(
            "======== 수수료기준 유치조직 판정\n"
            "모집인정보MCP결과=%s\n특화여부=아니오(조회 실패)\n"
            "사번유치조직구분코드=%s",
            recruiter_info_result.outcome,
            recruitment_org_type_code or "없음",
        )
        return _org_selection_from_employee_number(recruitment_org_type_code)

    recruiter_info = extract_recruiter_info(recruiter_info_result)
    specialized = is_specialized_recruiter(recruiter_info)
    logger.info(
        "======== 수수료기준 유치조직 판정\n"
        "모집인정보MCP결과=%s\narOgDvC=%s\narQlfEyn=%s\nagtDvC=%s\n"
        "특화여부=%s\n사번유치조직구분코드=%s",
        recruiter_info_result.outcome,
        recruiter_info.get("arOgDvC") or "없음",
        recruiter_info.get("arQlfEyn") or "없음",
        recruiter_info.get("agtDvC") or "없음",
        "예" if specialized else "아니오",
        recruitment_org_type_code or "없음",
    )
    if specialized:
        return FeePolicyOrgSelection(
            org_type_name="특화",
            selection_reason="특화",
            fee_document_id=SPECIALIZED_FEE_DOCUMENT_ID,
            product_document_id=SPECIALIZED_PRODUCT_DOCUMENT_ID,
            sales_org_label=SPECIALIZED_SALES_ORG_LABEL,
        )
    # 특화가 아니면 MCP 결과를 사용하지 않고 사번 기준으로 문서를 고른다.
    return _org_selection_from_employee_number(recruitment_org_type_code)


# ---------------------------------------------------------------------------
# 조회 범위 판정
# ---------------------------------------------------------------------------
def resolve_lookup_scope(parameters: Mapping[str, Any]) -> str:
    """서브에이전트가 고른 ``lookup_scope``를 정규화한다."""

    scope = text(parameters.get("lookup_scope")).upper()
    if scope in LOOKUP_SCOPE_DOCUMENTS:
        return scope
    return DEFAULT_LOOKUP_SCOPE


def resolve_lookup_switches(parameters: Mapping[str, Any]) -> tuple[bool, bool]:
    """이 요청에서 실제로 수행할 (판매가능 상품, 수수료기준) 조회를 정한다.

    카드명이 없어도 판매가능 상품 조회는 끄지 않는다. ``일반SC가 팔 수 있는
    카드 알려줘``처럼 목록 자체를 묻는 질문은 문서 전체가 답의 근거다.
    """

    return LOOKUP_SCOPE_DOCUMENTS[resolve_lookup_scope(parameters)]


def requested_card_names(parameters: Mapping[str, Any]) -> list[str]:
    """``card_names`` 파라미터를 중복 없는 문자열 목록으로 정규화한다."""

    raw = parameters.get("card_names")
    if isinstance(raw, str):
        items: list[Any] = re.split(r"[,|]", raw)
    elif isinstance(raw, list):
        items = raw
    else:
        items = []
    names: list[str] = []
    for item in items:
        name = text(item)
        if name and name not in names:
            names.append(name)
    return names


# ---------------------------------------------------------------------------
# 판매가능 상품 문서 표 파싱
# ---------------------------------------------------------------------------
_MARKDOWN_SEPARATOR_CELL = re.compile(r"^:?-{2,}:?$")


def _split_markdown_row(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_separator_row(cells: Sequence[str]) -> bool:
    return bool(cells) and all(
        _MARKDOWN_SEPARATOR_CELL.fullmatch(cell.replace(" ", "")) for cell in cells
    )


@dataclass(frozen=True)
class MarkdownTable:
    """문서 본문의 마크다운 표 하나. 원문 줄을 그대로 보관한다."""

    header_line: str
    header: tuple[str, ...]
    row_lines: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


def parse_markdown_tables(content: str) -> list[MarkdownTable]:
    """문서 본문에서 마크다운 표를 모두 뽑는다.

    셀 값은 판단용으로만 나누고, 답변 LLM에 넘길 때는 원문 줄을 그대로 쓴다.
    """

    tables: list[MarkdownTable] = []
    header_line = ""
    header: list[str] | None = None
    row_lines: list[str] = []
    rows: list[tuple[str, ...]] = []

    def flush() -> None:
        nonlocal header_line, header, row_lines, rows
        if header is not None and rows:
            tables.append(
                MarkdownTable(
                    header_line=header_line,
                    header=tuple(header),
                    row_lines=tuple(row_lines),
                    rows=tuple(rows),
                )
            )
        header_line = ""
        header = None
        row_lines = []
        rows = []

    for line in text(content).splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            flush()
            continue
        cells = _split_markdown_row(stripped)
        if not any(cells):
            continue
        if _is_separator_row(cells):
            continue
        if header is None:
            header_line = stripped
            header = cells
            continue
        row_lines.append(stripped)
        rows.append(tuple(cells))
    flush()
    return tables


def _product_name_index(header: Sequence[str]) -> int:
    """헤더에서 상품명 컬럼 위치를 찾는다. 없으면 -1을 반환한다."""

    normalized_header = [text(cell).replace(" ", "") for cell in header]
    for candidate in FEE_POLICY_PRODUCT_NAME_COLUMNS:
        normalized_candidate = candidate.replace(" ", "")
        for index, cell in enumerate(normalized_header):
            if cell == normalized_candidate:
                return index
    return -1


@dataclass(frozen=True)
class ProductTableRow:
    """판매가능 상품 문서의 카드 한 행. ``number``는 선택 LLM에 보여 줄 번호다."""

    number: int
    card_name: str
    header_line: str
    line: str
    origin_name: str


def collect_product_rows(rows_source: Sequence[Mapping[str, Any]]) -> list[ProductTableRow]:
    """판매가능 상품 문서 행들의 본문에서 카드 행을 모두 모아 1부터 번호를 붙인다."""

    rows: list[ProductTableRow] = []
    for chunk in rows_source:
        origin_name = text(chunk.get("orn_nm"))
        for table in parse_markdown_tables(_chunk_content(chunk)):
            name_index = _product_name_index(table.header)
            if name_index < 0:
                continue
            for line, cells in zip(table.row_lines, table.rows):
                if name_index >= len(cells) or not text(cells[name_index]):
                    continue
                rows.append(
                    ProductTableRow(
                        number=len(rows) + 1,
                        card_name=text(cells[name_index]),
                        header_line=table.header_line,
                        line=line,
                        origin_name=origin_name,
                    )
                )
    return rows


def _labeled_rows(
    execution: McpExecutionResult,
    document_type: str,
) -> list[dict[str, Any]]:
    labeled: list[dict[str, Any]] = []
    for row in _result_rows(execution):
        copied = dict(row)
        copied.setdefault(FEE_POLICY_DOCUMENT_TYPE_KEY, document_type)
        labeled.append(copied)
    return labeled


def merge_terminal_documents(
    terminal: McpExecutionResult,
    *,
    leading_rows: Sequence[Mapping[str, Any]],
    terminal_document_type: str,
    scope: str,
    card_names: Sequence[str],
    sales_org_label: str = GENERAL_SALES_ORG_LABEL,
) -> McpExecutionResult:
    """앞선 조회 문서와 조회 범위를 terminal 결과에 합친다.

    RAG output handler는 세부 시나리오당 terminal 결과 하나만 받는다. 판매가능
    상품 조회는 별도 step이므로 문서 전체를 terminal 결과 ``data`` 앞에 합치고,
    카드 행 선택에 필요한 조회 범위·카드명과 답변에 쓸 유치조직 표기는
    ``fee_policy_lookup``에 넣는다.
    체크포인트 재사용으로 같은 결과가 두 번 들어와도 중복 삽입하지 않는다.
    """

    raw_result = terminal.result
    if not isinstance(raw_result, dict):
        return terminal
    raw_result[FEE_POLICY_LOOKUP_KEY] = {
        "lookup_scope": scope,
        "card_names": list(card_names),
        "sales_org_label": sales_org_label,
    }
    rows = raw_result.get("data")
    if not isinstance(rows, list):
        rows = []
    if any(
        isinstance(row, Mapping) and row.get(FEE_POLICY_DOCUMENT_TYPE_KEY)
        for row in rows
    ):
        return terminal
    own_rows = _labeled_rows(terminal, terminal_document_type)
    raw_result["data"] = [*(dict(row) for row in leading_rows), *own_rows]
    return terminal


# ---------------------------------------------------------------------------
# MCP handler
# ---------------------------------------------------------------------------
async def _search_document(
    context: ScenarioMcpHandlerContext,
    *,
    step_code: str,
    document_id: str,
    query: str,
    log_title: str,
    selection_reason: str,
) -> McpExecutionResult:
    """doc 단위 문서 조회 payload를 직접 구성해 한 번 호출한다.

    검색이 문서 전체를 한 건으로 돌려주므로 조회 차수를 나누지 않는다.
    """

    arguments: dict[str, Any] = {
        "name": FEE_POLICY_SEARCH_NAME,
        "query": query,
        "columns": FEE_POLICY_SEARCH_COLUMNS,
        "top_k": text(FEE_POLICY_SEARCH_TOP_K),
        "dense_weight": FEE_POLICY_SEARCH_DENSE_WEIGHT,
        "filter": fee_policy_document_filter(document_id),
        "output_type": FEE_POLICY_SEARCH_OUTPUT_TYPE,
    }
    logger.info(
        "======== %s 검색 실행\n"
        "MCP도구=%s\n검색명=%s\n문서선택사유=%s\n문서번호=%s\n"
        "output_type=%s\n조회건수=%d\n검색질문길이=%d\nMCP인자키=%s\n"
        "filter와 arguments 본문로그=생략",
        log_title,
        FEE_POLICY_SEARCH_TOOL_NAME,
        FEE_POLICY_SEARCH_NAME,
        selection_reason,
        document_id,
        FEE_POLICY_SEARCH_OUTPUT_TYPE,
        FEE_POLICY_SEARCH_TOP_K,
        len(query),
        sorted(arguments),
    )
    return await context.call(
        step_code=step_code,
        tool_name=FEE_POLICY_SEARCH_TOOL_NAME,
        arguments=arguments,
    )


async def fee_policy_document_search(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """유치조직 판정 → 판매가능 상품 조회 → 수수료기준 조회 순서로 실행한다.

    카드 행 선택은 LLM이 필요하므로 RAG output 단계에서 한다. 여기서는 조회
    범위에 맞는 문서를 통째로 모으기만 한다.
    """

    detail_code = context.subagent.detail_scenario_code.strip().upper()
    if detail_code != FEE_POLICY_RAG_DETAIL_CODE:
        raise ValueError(
            "FEE_POLICY RAG handler에 등록되지 않은 세부 시나리오입니다: "
            f"detail_scenario_code={detail_code}, "
            "수정위치=app/mcp/scenarios/fee_policy.py:"
            "FEE_POLICY_RAG_DETAIL_CODE"
        )

    parameters = context.subagent.parameters
    scope = resolve_lookup_scope(parameters)
    product_lookup, fee_lookup = LOOKUP_SCOPE_DOCUMENTS[scope]
    card_names = requested_card_names(parameters)
    query = text(parameters.get("rag_query")) or context.refined_query

    org = await _resolve_org_selection(context)
    logger.info(
        "======== 수수료기준 조회 분기 판정\n"
        "세부시나리오=%s\n유치조직=%s\n문서선택사유=%s\n조회범위=%s\n"
        "판매가능상품조회=%s\n수수료기준조회=%s\n카드명개수=%d",
        detail_code,
        org.org_type_name,
        org.selection_reason,
        scope,
        "예" if product_lookup else "아니오",
        "예" if fee_lookup else "아니오",
        len(card_names),
    )

    leading_rows: list[dict[str, Any]] = []
    if product_lookup:
        product_result = await _search_document(
            context,
            step_code=FEE_POLICY_PRODUCT_SEARCH_STEP_CODE,
            document_id=org.product_document_id,
            query=" ".join(card_names) or FEE_POLICY_PRODUCT_SEARCH_QUERY,
            log_title="판매가능 상품 문서",
            selection_reason=org.selection_reason,
        )
        if not product_result.succeeded or product_result.outcome != "SUCCESS":
            # NO_DATA/ERROR는 공통 계층이 세부 시나리오 고정답변으로 처리한다.
            return product_result
        if not fee_lookup:
            # 판매가능 상품 문서만으로 답변하는 질문이다.
            return merge_terminal_documents(
                product_result,
                leading_rows=(),
                terminal_document_type=DOCUMENT_TYPE_PRODUCT,
                scope=scope,
                card_names=card_names,
                sales_org_label=org.sales_org_label,
            )
        leading_rows = _labeled_rows(product_result, DOCUMENT_TYPE_PRODUCT)

    fee_result = await _search_document(
        context,
        step_code=FEE_POLICY_DOCUMENT_SEARCH_STEP_CODE,
        document_id=org.fee_document_id,
        query=query,
        log_title="수수료기준 문서",
        selection_reason=org.selection_reason,
    )
    if not fee_result.succeeded or fee_result.outcome != "SUCCESS":
        return fee_result
    return merge_terminal_documents(
        fee_result,
        leading_rows=leading_rows,
        terminal_document_type=DOCUMENT_TYPE_FEE,
        scope=scope,
        card_names=card_names,
        sales_org_label=org.sales_org_label,
    )


# ---------------------------------------------------------------------------
# 검색 결과 접근
# ---------------------------------------------------------------------------
def _result_rows(execution: McpExecutionResult) -> list[Mapping[str, Any]]:
    """MCP 결과에서 문서 행 목록만 안전하게 꺼낸다.

    ``execution.result``는 이미 structuredContent 본문이다. ``structuredContent``
    키를 한 번 더 벗기지 않는다. 결과가 없으면 빈 목록으로 본다.
    """

    if execution.result is None:
        return []
    raw_result = execution.result
    if not isinstance(raw_result, Mapping):
        return []
    rows = raw_result.get("data")
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, Mapping)]


def _chunk_content(row: Mapping[str, Any]) -> str:
    """검색 결과 한 건에서 문서 본문을 꺼낸다.

    arguments의 ``columns``에는 ``cnk_cn``을 요청하지만 실제 응답은 본문을
    ``content`` 키로 돌려준다. QUALIFICATION과 RP도 ``content``를 읽는다.
    망별 응답 차이를 흡수하도록 나머지 두 키를 fallback으로 둔다.
    """

    return text(
        row.get("content") or row.get("cnk_cn") or row.get("cnk_nm")
    )


def _lookup_info(execution: McpExecutionResult) -> tuple[str, list[str]]:
    """handler가 terminal 결과에 넣은 조회 범위와 카드명을 읽는다."""

    raw_result = execution.result
    info = raw_result.get(FEE_POLICY_LOOKUP_KEY) if isinstance(raw_result, Mapping) else None
    if not isinstance(info, Mapping):
        return DEFAULT_LOOKUP_SCOPE, []
    return resolve_lookup_scope(info), requested_card_names(info)


def _sales_org_label(execution: McpExecutionResult) -> str:
    """handler가 terminal 결과에 넣은 유치조직 표기를 읽는다."""

    raw_result = execution.result
    info = raw_result.get(FEE_POLICY_LOOKUP_KEY) if isinstance(raw_result, Mapping) else None
    if isinstance(info, Mapping):
        label = text(info.get("sales_org_label"))
        if label:
            return label
    return GENERAL_SALES_ORG_LABEL


def _document_type(row: Mapping[str, Any]) -> str:
    return text(row.get(FEE_POLICY_DOCUMENT_TYPE_KEY)) or DOCUMENT_TYPE_FEE


# ---------------------------------------------------------------------------
# 카드 행 선택(LLM) → 검증·원문 추출(코드)
# ---------------------------------------------------------------------------
class CardRowSelection(BaseModel):
    """카드 행 선택 LLM의 구조화 출력. 상품명이나 값은 받지 않는다."""

    status: Literal["FOUND", "AMBIGUOUS", "NOT_FOUND"] = Field(
        description=(
            "FOUND=질문한 카드에 해당하는 행을 찾음(그룹을 물으면 해당 행 전부), "
            "AMBIGUOUS=사용자가 카드 하나를 가리키는데 후보가 여러 개이거나, "
            "특정 카드가 아닌 범주·브랜드 표현이라 어느 카드인지 정할 수 없음, "
            "NOT_FOUND=특정 카드 상품명인데 해당하는 행이 없음"
        )
    )
    row_numbers: list[int] = Field(
        description=(
            "해당하는 행의 번호 목록. NOT_FOUND이면 빈 배열, AMBIGUOUS는 후보가 "
            "없으면 빈 배열"
        )
    )


@dataclass(frozen=True)
class CardSelectionResult:
    """카드명 하나의 검증된 선택 결과. ``rows``는 문서 원문 행이다."""

    requested_name: str
    status: str
    rows: tuple[ProductTableRow, ...]


@lru_cache(maxsize=1)
def card_selection_system_prompt() -> str:
    """활성 answer-generation 버전의 카드 행 선택 프롬프트를 읽는다."""

    active = yaml.safe_load(
        (_ANSWER_PROMPT_ROOT / "active.yaml").read_text(encoding="utf-8")
    )
    path = (
        _ANSWER_PROMPT_ROOT
        / str(active["active_version"])
        / FEE_POLICY_CARD_SELECTION_PROMPT
    )
    return path.read_text(encoding="utf-8").strip()


@lru_cache(maxsize=1)
def fee_policy_detail_prompts() -> dict[str, str]:
    """활성 answer-generation manifest의 FEE_POLICY 세부 시나리오 답변 지침을 읽는다.

    공통 답변 서비스(``AnswerPromptBundle.system_for``)가 같은 manifest 키
    ``scenario_answer_prompts.FEE_POLICY``의 지침을 ``context.system_prompt``에
    이미 붙여 넘긴다. 이 함수는 등록 누락을 기동 시점에 알리고, 지침이 빠진
    system_prompt가 들어온 경우에만 보충하는 데 쓴다.
    """

    active = yaml.safe_load(
        (_ANSWER_PROMPT_ROOT / "active.yaml").read_text(encoding="utf-8")
    )
    version_root = _ANSWER_PROMPT_ROOT / str(active["active_version"])
    manifest = yaml.safe_load(
        (version_root / "manifest.yaml").read_text(encoding="utf-8")
    )
    mapping = (manifest.get(ANSWER_PROMPT_MANIFEST_KEY) or {}).get("FEE_POLICY")
    if not isinstance(mapping, Mapping) or not mapping:
        raise ValueError(
            "answer-generation manifest에 FEE_POLICY 세부 시나리오 답변 지침이 "
            f"없습니다: key={ANSWER_PROMPT_MANIFEST_KEY}.FEE_POLICY"
        )
    return {
        str(code).strip().upper(): (version_root / str(path))
        .read_text(encoding="utf-8")
        .strip()
        for code, path in mapping.items()
    }


def fee_policy_answer_system_prompt(
    base_system_prompt: str,
    detail_codes: Sequence[str],
) -> str:
    """공통 RAG 시스템 프롬프트 뒤에 선택된 세부 시나리오 답변 지침을 붙인다.

    공통 답변 서비스가 이미 붙인 지침은 다시 붙이지 않는다(중복 방지).
    """

    configured = fee_policy_detail_prompts()
    parts = [base_system_prompt]
    for code in dict.fromkeys(detail_codes):
        if code in configured and configured[code] not in base_system_prompt:
            parts.append(f"## FEE_POLICY/{code} 답변 지침\n{configured[code]}")
    if len(parts) > 1:
        parts.append(
            "각 지침은 해당 세부시나리오의 문서와 질문 부분에만 적용한다. "
            "복수 시나리오는 중복 없이 하나의 최종 답변으로 통합한다. "
            "문서에 없는 사실을 만들지 않는 공통 안전 규칙을 유지한다."
        )
    return "\n\n".join(part for part in parts if part)


def numbered_product_table(rows: Sequence[ProductTableRow]) -> str:
    """선택 LLM에 보여 줄 표. 각 행 앞에 ``번호`` 열을 붙인다."""

    sections: list[str] = []
    current_header = ""
    lines: list[str] = []
    for row in rows:
        if row.header_line != current_header:
            if lines:
                sections.append("\n".join(lines))
            current_header = row.header_line
            column_count = len(_split_markdown_row(row.header_line))
            lines = [
                f"| 번호 {row.header_line}",
                "| --- |" + " --- |" * column_count,
            ]
        lines.append(f"| {row.number} {row.line}")
    if lines:
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def validate_card_selection(
    *,
    requested_name: str,
    selection: CardRowSelection,
    rows: Sequence[ProductTableRow],
) -> CardSelectionResult:
    """LLM이 고른 번호를 실제 행으로 바꾸고 상태를 행 수에 맞게 보정한다.

    없는 번호는 버린다. 남은 행이 없으면 NOT_FOUND, AMBIGUOUS인데 하나만
    남으면 FOUND, 한 카드명에 너무 많은 행이 걸리면 AMBIGUOUS로 본다.
    """

    by_number = {row.number: row for row in rows}
    selected: list[ProductTableRow] = []
    for number in selection.row_numbers:
        row = by_number.get(number)
        if row is not None and row not in selected:
            selected.append(row)

    status = selection.status
    if status == "AMBIGUOUS" and not selected:
        # 범주·브랜드 표현처럼 어느 카드인지 정할 수 없는 경우다.
        return CardSelectionResult(requested_name, "AMBIGUOUS", ())
    if status == "NOT_FOUND" or not selected:
        return CardSelectionResult(requested_name, "NOT_FOUND", ())
    if status == "AMBIGUOUS" and len(selected) == 1:
        status = "FOUND"
    if len(selected) > FEE_POLICY_MAX_SELECTED_ROWS_PER_CARD:
        status = "AMBIGUOUS"
    return CardSelectionResult(requested_name, status, tuple(selected))


async def select_card_rows(
    context: ScenarioRagOutputContext,
    *,
    card_name: str,
    rows: Sequence[ProductTableRow],
) -> CardSelectionResult:
    """카드명 하나에 해당하는 판매가능 상품 행 번호를 LLM으로 고른다."""

    chain = context.llm.with_structured_output(
        CardRowSelection,
        method="json_schema",
        strict=True,
    )
    human_prompt = (
        f"사용자 질문:\n{context.master_query}\n\n"
        f"찾을 카드명:\n{card_name}\n\n"
        f"판매가능 상품 표(번호 열은 행 번호):\n{numbered_product_table(rows)}"
    )
    selection = await chain.ainvoke(
        [
            SystemMessage(content=card_selection_system_prompt()),
            HumanMessage(content=human_prompt),
        ]
    )
    if not isinstance(selection, CardRowSelection):
        selection = CardRowSelection.model_validate(selection)
    result = validate_card_selection(
        requested_name=card_name,
        selection=selection,
        rows=rows,
    )
    logger.info(
        "======== 판매가능 상품 카드 행 선택\n"
        "카드명길이=%d\n표행수=%d\nLLM상태=%s\nLLM선택번호=%s\n"
        "검증상태=%s\n검증행번호=%s",
        len(card_name),
        len(rows),
        selection.status,
        selection.row_numbers,
        result.status,
        [row.number for row in result.rows],
    )
    return result


def build_selected_product_chunk(
    results: Sequence[CardSelectionResult],
    *,
    source: Mapping[str, Any],
) -> dict[str, Any]:
    """선택된 원문 행만 헤더와 함께 담은 판매가능 상품 문서 한 건."""

    sections: list[str] = []
    for result in results:
        if result.status != "FOUND":
            continue
        tables: dict[str, list[str]] = {}
        for row in result.rows:
            tables.setdefault(row.header_line, []).append(row.line)
        for header_line, lines in tables.items():
            column_count = len(_split_markdown_row(header_line))
            separator = "|" + " --- |" * column_count
            sections.append(
                f"사용자가 말한 '{result.requested_name}'에 해당하는 행\n"
                + "\n".join((header_line, separator, *lines))
            )
    return {
        "cnk_id": f"{text(source.get('cnk_id'))}:selected",
        "doc_id": source.get("doc_id"),
        "tit_nm": text(source.get("tit_nm")),
        "orn_nm": source.get("orn_nm"),
        "content": "\n\n".join(sections),
        FEE_POLICY_DOCUMENT_TYPE_KEY: DOCUMENT_TYPE_SELECTED_PRODUCT,
    }


def build_unconfirmed_card_chunk(
    names: Sequence[str],
    sales_org_label: str,
) -> dict[str, Any]:
    joined = ", ".join(f"'{name}'" for name in names)
    return {
        "cnk_id": "fee-policy:unconfirmed-card",
        "doc_id": None,
        "tit_nm": DOCUMENT_TYPE_UNCONFIRMED_CARD,
        "orn_nm": None,
        "content": (
            f"{joined} 카드는 {sales_org_label} 판매가능 상품 목록에 없습니다. "
            f"이 카드는 '{with_topic_particle(sales_org_label)} 모집 불가한 "
            "상품입니다.'로 안내하고 "
            "상품군·점수·수수료를 추측하지 않습니다."
        ),
        FEE_POLICY_DOCUMENT_TYPE_KEY: DOCUMENT_TYPE_UNCONFIRMED_CARD,
    }


def card_not_found_answer(names: Sequence[str], sales_org_label: str) -> str:
    """모집 불가 고정답변. 카드를 여러 개 물었을 때만 카드명을 앞에 붙인다."""

    answer = _CARD_NOT_FOUND_ANSWER.replace(
        "{sales_org}", with_topic_particle(sales_org_label)
    )
    if len(names) > 1:
        return f"{', '.join(names)}: {answer}"
    return answer


def card_ambiguous_answer(result: CardSelectionResult) -> str:
    candidates = "\n".join(
        f"- {name}" for name in dict.fromkeys(row.card_name for row in result.rows)
    )
    return _CARD_AMBIGUOUS_ANSWER.replace(
        "{card_name}", result.requested_name
    ).replace("{candidates}", candidates)


@dataclass(frozen=True)
class _ItemRows:
    """한 detail 결과의 최종 문서 행 또는 즉시 반환할 고정답변."""

    rows: list[Mapping[str, Any]]
    fixed_answer: str | None = None
    metadata: Mapping[str, Any] | None = None


async def _resolve_item_rows(
    context: ScenarioRagOutputContext,
    execution: McpExecutionResult,
) -> _ItemRows:
    """판매가능 상품 문서 전체를 질문한 카드의 원문 행으로 좁힌다.

    카드명이 없거나(목록 질문), 표에서 상품명 컬럼을 찾지 못했거나, LLM이 없거나
    선택 LLM이 실패하면 문서 전체를 그대로 둔다.
    """

    rows = _result_rows(execution)
    scope, card_names = _lookup_info(execution)
    product_sources = [
        row for row in rows if _document_type(row) == DOCUMENT_TYPE_PRODUCT
    ]
    if (
        not LOOKUP_SCOPE_DOCUMENTS[scope][0]
        or not card_names
        or not product_sources
        or context.llm is None
    ):
        return _ItemRows(rows=rows)
    product_rows = collect_product_rows(product_sources)
    if not product_rows:
        logger.info(
            "======== 판매가능 상품 카드 행 선택 생략\n사유=상품명 컬럼 또는 표 없음"
        )
        return _ItemRows(rows=rows)

    try:
        results = await asyncio.gather(
            *(
                select_card_rows(context, card_name=name, rows=product_rows)
                for name in card_names
            )
        )
    except Exception as exc:
        log_failure_diagnostic(
            stage="판매가능 상품 카드 행 선택 LLM",
            code_location="app/mcp/scenarios/fee_policy.py:select_card_rows",
            exc=exc,
            likely_cause=(
                "GenOS 연결·인증·모델 오류 또는 json_schema 구조화 출력 미지원"
            ),
            corrective_action=(
                "선택 단계 없이 판매가능 상품 문서 전체로 답변을 계속합니다. "
                "GenOS structured output 지원 여부를 확인하세요."
            ),
            retry_count=context.max_retries,
            context={"card_count": len(card_names), "row_count": len(product_rows)},
        )
        return _ItemRows(rows=rows)

    metadata = {
        "cardSelection": [
            {
                "requestedName": result.requested_name,
                "status": result.status,
                "rowNumbers": [row.number for row in result.rows],
            }
            for result in results
        ]
    }
    for result in results:
        if result.status == "AMBIGUOUS":
            return _ItemRows(
                rows=[],
                fixed_answer=card_ambiguous_answer(result),
                metadata={**metadata, "reason": "card_ambiguous"},
            )
    not_found = [r.requested_name for r in results if r.status == "NOT_FOUND"]
    if len(not_found) == len(results):
        return _ItemRows(
            rows=[],
            fixed_answer=card_not_found_answer(
                not_found, _sales_org_label(execution)
            ),
            metadata={**metadata, "reason": "card_not_found"},
        )

    narrowed: list[Mapping[str, Any]] = [
        build_selected_product_chunk(results, source=product_sources[0])
    ]
    if not_found:
        narrowed.append(
            build_unconfirmed_card_chunk(not_found, _sales_org_label(execution))
        )
    narrowed.extend(
        row for row in rows if _document_type(row) != DOCUMENT_TYPE_PRODUCT
    )
    return _ItemRows(rows=narrowed, metadata=metadata)


# ---------------------------------------------------------------------------
# 문서 전처리와 최종 답변
# ---------------------------------------------------------------------------
def preprocess_fee_policy_documents(
    execution: McpExecutionResult,
    rows: Sequence[Mapping[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """FEE_POLICY 문서 행을 RAG 문서 계약으로 변환한다.

    ``rows``를 주지 않으면 ``execution.result.data``를 그대로 쓴다. 결과가 없으면
    오류로 보지 않고 빈 목록을 돌려주며, 최종 답변은 문서 없음 고정답변으로
    이어진다. 각 문서 제목 앞에 ``[문서종류]``를 붙인다.
    """

    if rows is None:
        if execution.result is None:
            logger.info(
                "======== 수수료기준 검색 결과 없음\nMCP추적ID=%s\n처리=빈 문서 목록",
                execution.request_id,
            )
            return []
        raw_result = execution.result
        if not isinstance(raw_result, Mapping):
            raise ValueError(
                "수수료기준 MCP structuredContent는 object 형식이어야 합니다."
            )
        raw_rows = raw_result.get("data")
        if not isinstance(raw_rows, list):
            raise ValueError(
                "수수료기준 MCP structuredContent.data는 list 형식이어야 합니다."
            )
        rows = raw_rows

    documents: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            raise ValueError(
                "수수료기준 MCP data의 각 문서는 object 형식이어야 합니다: "
                f"index={index}"
            )
        content = _chunk_content(row)
        if not content:
            logger.info(
                "======== 수수료기준 검색 문서 제외\n순번=%d\n사유=본문 없음",
                index,
            )
            continue
        document_type = _document_type(row)
        title = text(row.get("tit_nm")) or "조회 문서"
        documents.append(
            {
                "document_id": text(row.get("cnk_id"))
                or f"{execution.request_id}:fee-policy-document:{index}",
                "title": f"[{document_type}] {title}",
                "source": execution.tool_name,
                "content": content,
                "metadata": {
                    "detail_scenario_code": FEE_POLICY_RAG_DETAIL_CODE,
                    "mcp_request_id": execution.request_id,
                    "doc_id": row.get("doc_id"),
                    "source_uri": row.get("orn_nm"),
                    "document_type": document_type,
                },
            }
        )

    logger.info(
        "======== 수수료기준 MCP 검색 결과 전처리 완료\n"
        "조회행=%d\n유효문서=%d\n본문총글자수=%d\n문서본문로그=생략",
        len(rows),
        len(documents),
        sum(len(document["content"]) for document in documents),
    )
    return documents


def _fee_policy_batch_query(context: ScenarioRagOutputContext) -> str:
    """마스터 질문과 detail별 검색 질문·키워드를 하나로 묶는다."""

    request_lines = [
        (
            f"- {item.detail_scenario_code}: {item.query} "
            f"(키워드: {', '.join(item.keywords)})"
        )
        for item in context.items
    ]
    return f"{context.master_query}\n세부 요청:\n" + "\n".join(request_lines)


async def fee_policy_document_rag_output(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    """카드 행 선택 → 문서 답변 가능성 판별 → 최종 답변 순서로 처리한다.

    doc 단위 검색으로 문서가 이미 한 건으로 확정되므로 검색 점수 임계값과
    Reranking을 적용하지 않는다.
    """

    if not context.items:
        raise ValueError("수수료기준 RAG batch에는 하나 이상의 검색 결과가 필요합니다.")
    invalid_detail_codes = [
        item.detail_scenario_code
        for item in context.items
        if item.detail_scenario_code.strip().upper() != FEE_POLICY_RAG_DETAIL_CODE
    ]
    if invalid_detail_codes:
        raise ValueError(
            "FEE_POLICY RAG output handler에 등록되지 않은 세부 시나리오가 "
            f"전달되었습니다: detail_scenario_codes={invalid_detail_codes}"
        )

    documents: list[dict[str, Any]] = []
    selection_metadata: list[Mapping[str, Any]] = []
    for item in context.items:
        if item.execution.result is None:
            documents.extend(preprocess_fee_policy_documents(item.execution))
            continue
        item_rows = await _resolve_item_rows(context, item.execution)
        if item_rows.metadata:
            selection_metadata.append(item_rows.metadata)
        if item_rows.fixed_answer is not None:
            logger.info(
                "======== 수수료기준 RAG 고정답변 선택\n사유=%s",
                (item_rows.metadata or {}).get("reason"),
            )
            return ScenarioRagOutput(
                answer=item_rows.fixed_answer,
                metadata=dict(item_rows.metadata or {}),
            )
        documents.extend(
            preprocess_fee_policy_documents(item.execution, item_rows.rows)
        )

    if not documents:
        logger.info(
            "======== 수수료기준 RAG 고정답변 선택\n사유=본문 있는 문서 없음",
        )
        return ScenarioRagOutput(
            answer=_NO_DOCUMENTS_ANSWER,
            metadata={"reason": "no_retrieval_documents"},
        )

    batch_query = _fee_policy_batch_query(context)
    if FEE_POLICY_ANSWERABILITY_CHECK_ENABLED:
        answerable = await context.answerability.is_answerable(
            query=batch_query,
            documents=documents,
        )
        if not answerable:
            logger.info(
                "======== 수수료기준 RAG 고정답변 선택\n"
                "사유=통합 LLM 문서 답변 가능성 판별 false",
            )
            return ScenarioRagOutput(
                answer=_NOT_ANSWERABLE_ANSWER,
                metadata={"reason": "not_answerable"},
            )

    logger.info(
        "======== 수수료기준 통합 RAG output 준비 완료\n"
        "최종문서개수=%d\n통합질문길이=%d",
        len(documents),
        len(batch_query),
    )
    return ScenarioRagOutput(
        answer=_stream_fee_policy_answer(context, documents),
        source_documents=documents,
        metadata={
            "detailScenarioCode": FEE_POLICY_RAG_DETAIL_CODE,
            "documentCount": len(documents),
            "cardSelection": [
                entry
                for metadata in selection_metadata
                for entry in metadata.get("cardSelection", [])
            ],
        },
    )


async def _stream_fee_policy_answer(
    context: ScenarioRagOutputContext,
    documents: list[dict[str, Any]],
) -> AsyncIterator[str]:
    """수수료기준 질문·이력·문서를 LLM에 전달하고 토큰을 그대로 중계한다."""

    document_text = json.dumps(documents, ensure_ascii=False, default=str)
    detail_requests_text = json.dumps(
        [
            {
                "detail_scenario_code": item.detail_scenario_code,
                "rag_query": item.query,
                "keywords": list(item.keywords),
            }
            for item in context.items
        ],
        ensure_ascii=False,
        default=str,
    )
    history_text = json.dumps(
        [dict(item) for item in context.chat_history],
        ensure_ascii=False,
        default=str,
    )
    user_text = json.dumps(
        dict(context.request_user),
        ensure_ascii=False,
        default=str,
    )
    sales_org_label = next(
        (
            _sales_org_label(item.execution)
            for item in context.items
            if item.execution.result is not None
        ),
        GENERAL_SALES_ORG_LABEL,
    )
    human_prompt = (
        f"마스터 보정 사용자 질문:\n{context.master_query}\n\n"
        f"현재 요청 사용자 정보:\n{user_text}\n\n"
        f"모집인 유치조직:\n{sales_org_label}\n\n"
        f"현재 수수료기준 세부 시나리오 검색 질문과 키워드:\n"
        f"{detail_requests_text}\n\n"
        f"같은 에이전트의 이전 대화 이력:\n{history_text}\n\n"
        f"판매가능 상품·수수료기준 문서:\n{document_text}"
    )
    if context.llm is None:
        fallback = (
            "테스트 RAG 답변입니다. 조회된 수수료기준 문서를 기반으로 안내합니다. "
            f"참고 문서: {document_text}"
        )
        for chunk in split_text(fallback):
            yield chunk
        return

    logger.info(
        "======== 수수료기준 최종 답변 LLM 스트리밍 시작\n"
        "코드위치=app/mcp/scenarios/fee_policy.py:"
        "_stream_fee_policy_answer\n엔드포인트=%s\n모델=%s\n"
        "질문길이=%d\n문서개수=%d\n문서JSON길이=%d\n대화이력개수=%d",
        context.endpoint,
        context.model,
        len(context.master_query),
        len(documents),
        len(document_text),
        len(context.chat_history),
    )
    try:
        async for chunk in context.llm.astream(
            [
                SystemMessage(
                    content=fee_policy_answer_system_prompt(
                        context.system_prompt,
                        [item.detail_scenario_code for item in context.items],
                    )
                ),
                HumanMessage(content=human_prompt),
            ]
        ):
            chunk_text = _message_content_text(getattr(chunk, "content", ""))
            if chunk_text:
                yield chunk_text
    except Exception as exc:
        log_failure_diagnostic(
            stage="수수료기준 최종 RAG 답변 LLM 스트리밍",
            code_location=(
                "app/mcp/scenarios/fee_policy.py:_stream_fee_policy_answer"
            ),
            exc=exc,
            likely_cause=(
                "GenOS LLM 연결·인증·모델 오류, 입력 문서 크기 초과 또는 "
                "스트림 도중 연결 종료"
            ),
            corrective_action=(
                "fee_policy.py의 문서 전처리 결과와 GenOS LLM 설정을 "
                "확인하세요."
            ),
            retry_count=context.max_retries,
            context={
                "document_count": len(documents),
                "document_json_length": len(document_text),
            },
        )
        raise
    logger.info(
        "======== 수수료기준 최종 답변 LLM 스트리밍 완료\n문서개수=%d",
        len(documents),
    )


def _message_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, Mapping) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return str(content) if content is not None else ""

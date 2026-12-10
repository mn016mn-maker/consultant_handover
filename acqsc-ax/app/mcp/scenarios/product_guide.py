"""PRODUCT_GUIDE 카드상품 조회의 MCP 입력부터 RAG 답변까지 담당한다.

카드·혜택·연회비 문서는 Weaviate 컬렉션 하나에 적재돼 있고 MCP 도구
``search_card_product``가 검색한다(``MCP_server/product-guide``). 역할은 다음과 같이
나뉜다.

    ① 질문 분석     서브에이전트 구조화 출력이 카드명·혜택어·연회비 조건을 추출한다.
                    (노트북 analyze_question 의 LLM 호출을 대신한다.)
    ② 도구 인자     이 파일의 ``build_search_arguments``가 detail 별 규칙으로 옮긴다.
    ③ 검색 조합     MCP 도구가 Hybrid/Filter 검색을 조합해 한글 키 JSON 을 돌려준다.
    ④ 답변          이 파일의 RAG output 이 QA 유형별 형식으로 LLM 답변을 한 번 만든다.

detail 은 고객 QA 시나리오의 문의 분류와 1:1 이다. 같은 도구를 쓰지만 detail 이
``all_benefits`` 같은 검색 범위와 답변 형식을 정한다. LLM 이 검색 범위 플래그를 직접
고르게 하지 않고 detail 로 고정해 "혜택 알려줘"에 본문이 빠지는 일을 막는다.

카드명은 GENOS 상품검색 서브(product_search/1.10)와 같은 규칙으로 다룬다.

    · 서브에이전트가 한글 카드명을 영문 표기와 함께 넘긴다(``["삼성카드 탭탭오",
      "Samsung card taptap O"]``). 같은 카드의 두 표기는 MCP 도구가 한 카드로 묶는다.
    · 카드명을 확정하지 못하면(``조회상태=확인필요``) 먼저 ``카드명후보`` 중 질문의 카드명을
      **다르게 적은 것이 정확히 하나**인지 LLM 이 판정한다(``card_name_retry.md``). 하나면 그
      제목을 글자 그대로 ``card_names``에 넣어 도구를 **한 번만** 다시 부른다("더 원" →
      ``THE 1(스카이패스)``). 아니면, 또는 다시 부른 결과도 확인필요면 LLM 답변 없이 후보로
      되묻는다. 틀린 카드를 골라 그 카드의 연회비를 답하는 것보다 되묻는 편이 안전하다.
    · 사용자가 후보 중 하나로 다시 물으면 마스터 질문 보정이 대화 이력으로 질문을 복원한다.

혜택어로 찾은 혜택은 의미·키워드 검색 후보라 질문과 상관없는 혜택이 섞인다. 답변 전에 LLM 이
혜택마다 대상 일치·근거 구절·혜택 방식(할인/적립/혼합/기타)을 분류한다(``benefit_relevance.md``).
질문의 혜택 방식은 서브에이전트가 정한다(``benefit_method``). 남길 혜택은 코드가 정한다 — 대상이
맞고, 근거 구절이 본문에 실제로 있고, 방식이 질문 방식에 맞는 혜택만 남기고(``_keeps_benefit``), 나머지 혜택과 그 혜택으로만 찾은 카드는 답변 근거에서 뺀다
(``keep_relevant_benefits``).

대상카드 문의("주유 할인되는 카드 알려줘")는 카드 **전부**를 안내한다.

    · MCP 는 카드 수로 자르지 않는다(``PRODUCT_MAX_CARDS``). 판정 LLM 은 혜택을
      ``BENEFIT_RELEVANCE_CHUNK_SIZE``개씩 나눠 동시에 판정한다. 모두 실패하면 관련도 순 앞의
      ``BENEFIT_RELEVANCE_FALLBACK_MAX_CARDS``장만 남긴다.
    · 판정을 거친 카드와 그 카드의 혜택명을 요청의 ``답변카드목록``으로 답변 LLM 에 넘긴다
      (``benefit_answer_cards``). 답변은 LLM 이 전부 쓰고, 이 목록의 카드를 빠짐없이 안내한다.
    · 혜택 본문이 ``ANSWER_BENEFIT_TEXT_MAX_CHARS``를 넘으면 관련도 낮은 카드의 본문부터 뺀다.
      카드 목록은 줄이지 않는다.
    · 혜택을 묻는 detail 은 연회비 조건이 없으면 답변 LLM 입력에서 연회비·로고·가족카드 필드를
      뺀다(``strip_fee_fields_for_benefit_answer``).
"""

from __future__ import annotations

import asyncio
import json
import re
import unicodedata
from collections.abc import AsyncIterator, Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Protocol
from time import perf_counter

import yaml
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.mcp.models import MCP_SAFE_ERROR_MESSAGE, McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios.contracts import (
    ScenarioRagOutput,
    ScenarioRagOutputContext,
    ScenarioRagOutputItem,
)
from app.mcp.scenarios.helpers import text
from app.observability import (
    create_llm_usage_callback,
    log_failure_diagnostic,
    logger,
    collect_llm_usage,
)
from app.streaming import split_text
from app.subagents.fixed_responses import get_rag_fixed_response

_NO_DOCUMENTS_ANSWER = get_rag_fixed_response("PRODUCT_GUIDE", "NO_DOCUMENTS")
_CARD_NAME_CLARIFICATION_ANSWER = get_rag_fixed_response(
    "PRODUCT_GUIDE",
    "CARD_NAME_CLARIFICATION",
)


# ---------------------------------------------------------------------------
# PRODUCT_GUIDE 커스터마이징 지점
# ---------------------------------------------------------------------------
PRODUCT_SEARCH_TOOL_NAME = "search_card_product"
PRODUCT_SEARCH_STEP_CODE = "PRODUCT_GUIDE_CARD_SEARCH"
# 카드명 확인필요 → 후보 제목으로 다시 조회하는 step. 질문(세부 요청) 하나에 한 번뿐이다.
PRODUCT_SEARCH_RETRY_STEP_CODE = "PRODUCT_GUIDE_CARD_SEARCH_RETRY"
# False 면 확인필요에서 다시 조회하지 않고 바로 카드명후보로 되묻는다(이전 동작).
CARD_NAME_RETRY_ENABLED = True
# False 면 혜택 관련성 판정 없이 MCP 가 찾은 혜택·카드를 모두 답변 근거로 쓴다(이전 동작).
BENEFIT_RELEVANCE_FILTER_ENABLED = True
# 혜택 관련성 판정 LLM 한 번에 보내는 혜택 수. 혜택이 많으면 나눠서 동시에 판정한다
# (한 번에 수십 개를 넣으면 중간 항목을 빠뜨리거나 번호를 잘못 고른다).
BENEFIT_RELEVANCE_CHUNK_SIZE = 10
# 판정 LLM 동시 호출 수.
BENEFIT_RELEVANCE_MAX_CONCURRENCY = 4
# 판정이 모두 실패했을 때 답변 근거로 남길 카드 수(관련도 순 앞에서부터). 카드명 없이
# 혜택으로 찾은 질문에만 적용한다.
BENEFIT_RELEVANCE_FALLBACK_MAX_CARDS = 10
# 답변 LLM 에 넘기는 혜택 본문 총 글자 상한(조회 결과 하나 기준). 넘으면 관련도가 낮은
# 카드의 혜택부터 본문을 빼고 이름만 `생략된혜택`에 남긴다. 카드 목록은 줄이지 않는다.
ANSWER_BENEFIT_TEXT_MAX_CHARS = 40000
# 판정을 거친 대상카드와 혜택명을 `답변카드목록`으로 답변 LLM 에 넘기는 detail.
# 긴 목록에서 카드를 빠뜨리지 않도록 LLM 이 안내할 카드를 정리해 준다(답변 문장은 LLM 이 쓴다).
ANSWER_CARD_LIST_DETAIL_CODES = frozenset({"BENEFIT_TARGET_CARDS"})
# 연회비 조건 없이 혜택을 물을 때 답변 LLM 입력에서 빼는 카드 필드(detail 별).
# 혜택 답변에는 연회비·로고·가족카드가 필요 없고, 연회비안내·카드설명은 본문이 길다.
_CARD_FIELDS_WITHOUT_FEE = ("연회비", "연회비안내", "발급가능브랜드", "가족카드발급")
BENEFIT_ANSWER_DROPPED_CARD_FIELDS: dict[str, tuple[str, ...]] = {
    "BENEFIT_TARGET_CARDS": (*_CARD_FIELDS_WITHOUT_FEE, "카드설명"),
    "CARD_BENEFIT_GUIDE": _CARD_FIELDS_WITHOUT_FEE,
    "CARD_PERFORMANCE_REQUIREMENT": _CARD_FIELDS_WITHOUT_FEE,
    "CARD_PERFORMANCE_EXCLUSION": _CARD_FIELDS_WITHOUT_FEE,
}
# 이 인자 중 하나라도 있으면 연회비 조건이 있는 질문이다(연회비 필드를 남긴다).
_FEE_CONDITION_ARGUMENTS = ("fee_min", "fee_max", "fee_order", "extreme_only")

# search_card_product 검색 조정값. 값이 None 이면 인자를 넘기지 않아 MCP 서버 기본값
# (MCP_server/config.py PRODUCT_HYBRID_LIMIT 등)을 쓴다. MCP 가 범위를 벗어난 값은 무시한다.
PRODUCT_SEARCH_OPTIONS: dict[str, int | float | None] = {
    # Hybrid 검색 후보 수(1 이상, MCP 상한 PRODUCT_HYBRID_LIMIT_MAX).
    "hybrid_limit": 80,
    # Hybrid 벡터(임베딩) 비중. 1 = 임베딩만, 0 = 키워드(BM25)만.
    "hybrid_alpha": 0.5,
    # 혜택 Hybrid 점수 하한(1 이하). 음수면 하한을 끈다.
    "benefit_min_score": 0.1,
}
# detail 별로 바꿀 검색 조정값. 예: {"BENEFIT_TARGET_CARDS": {"benefit_min_score": 0.5}}
# 대상카드 문의는 관련성 판정 LLM 이 정밀도를 맡으므로 후보를 넓게 본다(재현율 우선).
# benefit_min_score 는 trace 의 raw_count/count 분포를 보고 낮출지 정한다.
PRODUCT_SEARCH_OPTIONS_BY_DETAIL: dict[str, dict[str, int | float | None]] = {
    "BENEFIT_TARGET_CARDS": {"hybrid_limit": 150},
}

# detail → 답변 LLM 에 전달하는 QA 답변 유형 이름(prompts/answer-generation/*/rag/
# product_guide/<detail 코드 소문자>.md 가 detail 별 답변 작성 규칙이다).
PRODUCT_GUIDE_ANSWER_TYPES: dict[str, str] = {
    "CARD_ANNUAL_FEE": "연회비 문의",
    "CARD_PERFORMANCE_REQUIREMENT": "전월실적 문의",
    "CARD_PERFORMANCE_EXCLUSION": "전월실적 제외 매출 문의",
    "CARD_BENEFIT_GUIDE": "카드 혜택 문의",
    "BENEFIT_TARGET_CARDS": "대상카드 문의",
    "CARD_BRAND_AVAILABILITY": "로고 문의",
    "FAMILY_CARD_AVAILABILITY": "가족카드 발급 여부 문의",
    "CARD_PRODUCT_GUIDE_SEARCH": "추천·비교·연회비 조건",
}
PRODUCT_GUIDE_DETAIL_CODES = frozenset(PRODUCT_GUIDE_ANSWER_TYPES)

# 혜택어를 검색에 쓰는 detail. 연회비·로고·가족카드는 카드 문서만으로 답한다.
BENEFIT_KEYWORD_DETAIL_CODES = frozenset(
    {
        "CARD_PERFORMANCE_REQUIREMENT",
        "CARD_PERFORMANCE_EXCLUSION",
        "CARD_BENEFIT_GUIDE",
        "BENEFIT_TARGET_CARDS",
        "CARD_PRODUCT_GUIDE_SEARCH",
    }
)
# 혜택어가 없으면 카드의 혜택 본문 전체가 필요한 detail.
# (혜택 소개·혜택명 없는 전월실적/제외 매출은 모든 혜택 본문을 읽어야 한다.)
ALL_BENEFITS_WITHOUT_KEYWORD_DETAIL_CODES = frozenset(
    {
        "CARD_PERFORMANCE_REQUIREMENT",
        "CARD_PERFORMANCE_EXCLUSION",
        "CARD_BENEFIT_GUIDE",
    }
)
# 연회비 금액 조건을 검색 Filter 로 거는 detail.
FEE_CONDITION_DETAIL_CODES = frozenset(
    {"BENEFIT_TARGET_CARDS", "CARD_PRODUCT_GUIDE_SEARCH"}
)
# 연회비 정렬·최저/최고를 거는 detail.
FEE_SORT_DETAIL_CODES = frozenset({"CARD_PRODUCT_GUIDE_SEARCH"})

# 서브에이전트 코드값 → search_card_product 인자값.
_FEE_HOLDER_ARGUMENTS = {"PRIMARY": "본인", "FAMILY": "가족"}
_FEE_MARKET_ARGUMENTS = {"OVERSEAS": "해외겸용", "DOMESTIC": "국내전용"}
_FEE_ORDER_ARGUMENTS = {"ASC": "낮은순", "DESC": "높은순"}
_BENEFIT_MATCH_ARGUMENTS = {"ALL": "모두", "ANY": "하나라도"}
# 서브에이전트 benefit_method 코드값 → 혜택 관련성 판정의 질문 방식. 없으면(null) "무관".
_BENEFIT_METHOD_QUESTION_METHODS = {"DISCOUNT": "할인", "ACCRUAL": "적립", "BOTH": "둘다"}

# 답변 LLM 에 넘기는 요청 파라미터. rag_query/keywords 는 검색 질문에 이미 담긴다.
_ANSWER_HINT_PARAMETERS = (
    "card_names",
    "benefit_keywords",
    "benefit_method",
    "benefit_match",
    "fee_holder",
    "fee_market",
    "fee_min",
    "fee_max",
    "fee_order",
    "extreme_only",
    "card_brand",
)

# 카드 조회 결과는 조건 판단을 도구가 끝낸 근거 JSON 이다. 범용 answerability LLM 은
# "XX카드에는 OTT 혜택이 확인되지 않습니다" 같은 정답을 "답변 불가"로 잘못 막을 수
# 있어 끈다. 근거가 없을 때의 답은 시나리오 답변 작성 규칙(md)이 정한다.
PRODUCT_GUIDE_ANSWERABILITY_CHECK_ENABLED = False

_ANSWER_PROMPT_ROOT = (
    Path(__file__).resolve().parents[3] / "prompts" / "answer-generation"
)
_SUBAGENT_PROMPT_ROOT = (
    Path(__file__).resolve().parents[3] / "prompts" / "subagents" / "product-guide"
)
# 서브에이전트 manifest 에서 카드명 후보 재조회 판정 프롬프트 경로를 담는 키.
CARD_NAME_RETRY_PROMPT_MANIFEST_KEY = "card_name_retry_prompt"
# 서브에이전트 manifest 에서 혜택 관련성 판정 프롬프트 경로를 담는 키.
BENEFIT_RELEVANCE_PROMPT_MANIFEST_KEY = "benefit_relevance_prompt"
# answer-generation manifest 에서 "에이전트 → 세부 시나리오 코드 → md 경로"를 담는 키.
# 내부망 manifest 의 키 이름이 다르면 이 한 줄만 바꾼다.
ANSWER_PROMPT_MANIFEST_KEY = "scenario_answer_prompts"
PRODUCT_GUIDE_AGENT_CODE = "PRODUCT_GUIDE"

_STATUS_OK = "정상"
_STATUS_PARTIAL = "일부확인"
_STATUS_NEEDS_CLARIFICATION = "확인필요"
_STATUS_NO_RESULTS = "결과없음"


# ---------------------------------------------------------------------------
# 도구 인자
# ---------------------------------------------------------------------------
def _string_list(value: Any) -> list[str]:
    items = value if isinstance(value, list) else [value] if isinstance(value, str) else []
    return list(dict.fromkeys(text(item) for item in items if text(item)))


def _won_amount(value: Any) -> int | None:
    raw = text(value).replace(",", "")
    return int(raw) if raw.isdigit() else None


def build_search_arguments(
    detail_scenario_code: str,
    parameters: Mapping[str, Any],
    *,
    fallback_query: str,
) -> dict[str, Any]:
    """서브에이전트 추출값을 ``search_card_product`` 인자로 옮긴다.

    검색 범위(``all_benefits``, 연회비 조건 적용 여부)는 detail 이 정한다. 질문에 없는
    값은 인자에 넣지 않아 도구 기본값을 쓴다.
    """

    detail_code = detail_scenario_code.strip().upper()
    if detail_code not in PRODUCT_GUIDE_DETAIL_CODES:
        raise ValueError(
            "PRODUCT_GUIDE handler에 등록되지 않은 세부 시나리오입니다: "
            f"detail_scenario_code={detail_code}, "
            "수정위치=app/mcp/scenarios/product_guide.py:PRODUCT_GUIDE_ANSWER_TYPES"
        )

    query = text(parameters.get("rag_query")) or text(fallback_query)
    card_names = (
        []
        if detail_code == "BENEFIT_TARGET_CARDS"
        else _string_list(parameters.get("card_names"))
    )
    benefit_keywords = (
        _string_list(parameters.get("benefit_keywords"))
        if detail_code in BENEFIT_KEYWORD_DETAIL_CODES
        else []
    )
    arguments: dict[str, Any] = {
        "query": query,
        "card_names": card_names,
        "benefit_keywords": benefit_keywords,
    }

    benefit_match = _BENEFIT_MATCH_ARGUMENTS.get(
        text(parameters.get("benefit_match")).upper()
    )
    if benefit_match and len(benefit_keywords) > 1:
        arguments["benefit_match"] = benefit_match

    has_fee_condition = False
    if detail_code in FEE_CONDITION_DETAIL_CODES:
        fee_min = _won_amount(parameters.get("fee_min"))
        fee_max = _won_amount(parameters.get("fee_max"))
        if fee_min is not None:
            arguments["fee_min"] = fee_min
        if fee_max is not None:
            arguments["fee_max"] = fee_max
        has_fee_condition = fee_min is not None or fee_max is not None

    has_fee_sort = False
    if detail_code in FEE_SORT_DETAIL_CODES:
        fee_order = _FEE_ORDER_ARGUMENTS.get(text(parameters.get("fee_order")).upper())
        extreme_only = text(parameters.get("extreme_only")).upper() == "YES"
        if fee_order:
            arguments["fee_order"] = fee_order
        if extreme_only:
            arguments["extreme_only"] = True
        has_fee_sort = bool(fee_order) or extreme_only

    if has_fee_condition or has_fee_sort:
        holder = _FEE_HOLDER_ARGUMENTS.get(text(parameters.get("fee_holder")).upper())
        market = _FEE_MARKET_ARGUMENTS.get(text(parameters.get("fee_market")).upper())
        if holder:
            arguments["fee_holder"] = holder
        if market:
            arguments["fee_market"] = market

    all_benefits = False
    if card_names and not benefit_keywords:
        if detail_code in ALL_BENEFITS_WITHOUT_KEYWORD_DETAIL_CODES:
            all_benefits = True
        elif detail_code == "CARD_PRODUCT_GUIDE_SEARCH":
            # 카드 비교·소개는 혜택 본문이 필요하다. 연회비 조건만 확인하는 질문은 아니다.
            all_benefits = not (has_fee_condition or has_fee_sort)
    arguments["all_benefits"] = all_benefits
    arguments.update(product_search_options(detail_code))
    return arguments


def product_search_options(detail_code: str) -> dict[str, int | float]:
    """detail 에 적용할 검색 조정값(기본값 + detail 별 덮어쓰기). None 인 값은 넘기지 않는다."""

    options = {
        **PRODUCT_SEARCH_OPTIONS,
        **PRODUCT_SEARCH_OPTIONS_BY_DETAIL.get(detail_code.strip().upper(), {}),
    }
    return {name: value for name, value in options.items() if value is not None}


async def product_guide_card_search(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """detail 규칙으로 인자를 만들어 카드상품 조회 도구를 호출한다.

    1차 결과가 ``확인필요``(카드명 미확정)이면 ``카드명후보`` 중 같은 카드를 다르게 적은
    후보가 정확히 하나일 때만 그 제목으로 한 번 더 부른다(``_retry_card_title``).
    """

    detail_code = context.subagent.detail_scenario_code.strip().upper()
    arguments = build_search_arguments(
        detail_code,
        context.subagent.parameters,
        fallback_query=context.refined_query,
    )
    logger.info(
        "[SUBAGENT] [MCP] 카드 상품 조회 결과 | 에이전트=PRODUCT_GUIDE | 세부시나리오=%s |"
        " 카드명개수=%s | 혜택어개수=%d",
        detail_code,
        len(arguments["card_names"]),
        len(arguments["benefit_keywords"]),
    )
    search_started = perf_counter()
    first = await context.call(
        step_code=PRODUCT_SEARCH_STEP_CODE,
        tool_name=PRODUCT_SEARCH_TOOL_NAME,
        arguments=arguments,
    )
    _log_search_return("카드상품 조회 반환", detail_code, first, search_started)
    # action 재진입 등으로 handler 가 다시 돌면 재조회도 원장에서 그대로 꺼낸다
    # (후보 판정 LLM 을 다시 부르지 않는다).
    restored_retry = context.checkpoint(PRODUCT_SEARCH_RETRY_STEP_CODE)
    if restored_retry is not None:
        return restored_retry
    retry_title = await _retry_card_title(first, arguments)
    if retry_title is None:
        return first
    retry_arguments = {**arguments, "card_names": [retry_title]}
    logger.info(
        "[SUBAGENT] [MCP] 카드상품 후보 재조회 | 에이전트 : PRODUCT_GUIDE | "
        "세부시나리오=%s | 질문카드명=%s | 재조회카드명=%s",
        detail_code,
        arguments["card_names"],
        retry_title,
    )
    retry_started = perf_counter()
    retried = await context.call(
        step_code=PRODUCT_SEARCH_RETRY_STEP_CODE,
        tool_name=PRODUCT_SEARCH_TOOL_NAME,
        arguments=retry_arguments,
    )
    _log_search_return("카드상품 재조회 반환", detail_code, retried, retry_started)
    if product_search_payload(retried) is None:
        return first
    return retried

def _log_search_return(
    title: str,
    detail_code: str,
    execution: McpExecutionResult,
    started: float,
) -> None:
    """카드상품 조회 한 번의 반환 상태·소요시간을 한 줄로 남긴다."""

    payload = product_search_payload(execution)
    logger.info(
        "[MCP] %s | 에이전트=PRODUCT_GUIDE | 세부시나리오=%s | 결과=%s | "
        "업무코드=%s | 조회상태=%s | 카드수=%s | 후보수=%d | 소요시간=%.3f초",
        title,
        detail_code,
        execution.outcome,
        execution.business_code,
        text(payload.get("조회상태")) if payload is not None else "도구오류",
        payload.get("카드총건수") if payload is not None else None,
        len(payload.get("카드명후보") or []) if payload is not None else 0,
        perf_counter() - started,
    )

async def _retry_card_title(
    first: McpExecutionResult,
    arguments: Mapping[str, Any],
) -> str | None:
    """1차 결과가 확인필요면 다시 조회할 후보 제목을 고른다. 고르지 못하면 None.

    GENOS 상품검색 서브(product_search/1.10 "후보 제목으로 다시 조회")와 같은 기준이다.
    판정은 LLM(``card_name_retry.md``)이 하고, 반환값은 ``카드명후보``에 **글자 그대로**
    있는 제목이어야 한다(지어낸 이름으로 조회하지 않는다).
    """

    if not CARD_NAME_RETRY_ENABLED or _card_name_candidate_selector is None:
        return None
    payload = product_search_payload(first)
    if payload is None or text(payload.get("조회상태")) != _STATUS_NEEDS_CLARIFICATION:
        return None
    card_names = [text(name) for name in arguments.get("card_names") or [] if text(name)]
    candidates = list(
        dict.fromkeys(text(name) for name in payload.get("카드명후보") or [] if text(name))
    )
    if not card_names or not candidates:
        return None
    select_started = perf_counter()
    selected = await _card_name_candidate_selector.select(
        question=text(arguments.get("query")),
        card_names=card_names,
        candidates=candidates,
    )
    logger.info(
        "[ANSWER] 카드명 후보 판정 | 에이전트=PRODUCT_GUIDE | 후보수=%d | "
        "선택있음=%s | 소요시간=%.3f초",
        len(candidates),
        bool(text(selected)),
        perf_counter() - select_started,
    )
    title = text(selected)
    if not title:
        logger.info(
            "[SUBAGENT] [MCP] 카드상품 후보 재조회 안 함 | 에이전트=PRODUCT_GUIDE | "
            "사유=같은 이름 후보가 하나가 아님 | 질문카드명=%s | 후보=%s",
            card_names,
            candidates,
        )
        return None
    if title not in candidates or title in card_names:
        return None
    return title


# ---------------------------------------------------------------------------
# 카드명 후보 판정(LLM)
# ---------------------------------------------------------------------------
class CardNameCandidateSelector(Protocol):
    """카드명후보 중 질문 카드명을 다르게 적은 후보 하나를 고르는 계약."""

    async def select(
        self,
        *,
        question: str,
        card_names: Sequence[str],
        candidates: Sequence[str],
    ) -> str | None: ...


class CardNameRetryDecision(BaseModel):
    """판정 LLM 의 구조화 출력. 같은 이름 후보가 정확히 하나가 아니면 null."""

    model_config = ConfigDict(extra="forbid")

    card_title: str | None


class GenosCardNameCandidateSelector:
    """GenOS LLM 구조화 출력으로 다시 조회할 후보 제목을 판정한다."""

    def __init__(self, settings: Settings, system_prompt: str) -> None:
        llm = ChatOpenAI(
            base_url=settings.genos_openai_base_url,
            model=settings.genos_model,
            api_key=settings.genos_bearer_token,
            temperature=0,
            callbacks=[
                create_llm_usage_callback(
                    stage="product_guide.card_name_retry",
                    model=settings.genos_model,
                )
            ],
            **settings.llm_client_options,
        )
        self._chain = llm.with_structured_output(
            CardNameRetryDecision,
            method="json_schema",
            strict=True,
        )
        self._system_prompt = system_prompt
        self._model = settings.genos_model
        self._max_retries = settings.llm_max_retries

    async def select(
        self,
        *,
        question: str,
        card_names: Sequence[str],
        candidates: Sequence[str],
    ) -> str | None:
        human = json.dumps(
            {
                "사용자질문": question,
                "질문카드명": list(card_names),
                "카드명후보": list(candidates),
            },
            ensure_ascii=False,
        )
        try:
            decision = await self._chain.ainvoke(
                [SystemMessage(content=self._system_prompt), HumanMessage(content=human)]
            )
        except Exception as exc:
            # 판정 실패는 답변 실패가 아니다 — 재조회 없이 후보로 되묻는다.
            log_failure_diagnostic(
                stage="카드상품 카드명 후보 재조회 판정 LLM",
                code_location=(
                    "app/mcp/scenarios/product_guide.py:"
                    "GenosCardNameCandidateSelector.select"
                ),
                exc=exc,
                likely_cause="GenOS 연결·인증·모델 오류 또는 json_schema 구조화 출력 미지원",
                corrective_action="GENOS_* 환경변수와 structured output 지원 여부를 확인하세요.",
                retry_count=self._max_retries,
                context={
                    "model": self._model,
                    "card_name_count": len(card_names),
                    "candidate_count": len(candidates),
                },
            )
            return None
        if isinstance(decision, CardNameRetryDecision):
            return decision.card_title
        if isinstance(decision, Mapping):
            return decision.get("card_title")
        return None


_card_name_candidate_selector: CardNameCandidateSelector | None = None


def configure_card_name_candidate_selector(
    selector: CardNameCandidateSelector | None,
) -> None:
    """앱 조립 시 판정기를 등록한다. None 이면 재조회 없이 후보로 되묻는다."""

    global _card_name_candidate_selector
    _card_name_candidate_selector = selector


def create_card_name_candidate_selector(
    settings: Settings,
) -> CardNameCandidateSelector | None:
    """GenOS 토큰이 있으면 실제 판정기를, 없으면(로컬·테스트) None 을 만든다."""

    if not settings.genos_bearer_token:
        return None
    return GenosCardNameCandidateSelector(settings, load_card_name_retry_prompt())


@lru_cache(maxsize=1)
def load_card_name_retry_prompt() -> str:
    """활성 서브에이전트 manifest 에 등록된 카드명 후보 재조회 판정 프롬프트를 읽는다."""

    return _load_subagent_manifest_prompt(
        CARD_NAME_RETRY_PROMPT_MANIFEST_KEY, "카드명 후보 재조회 판정"
    )


def _load_subagent_manifest_prompt(key: str, label: str) -> str:
    """활성 PRODUCT_GUIDE 서브에이전트 manifest 의 ``key``에 등록된 프롬프트 파일을 읽는다."""

    active = yaml.safe_load(
        (_SUBAGENT_PROMPT_ROOT / "active.yaml").read_text(encoding="utf-8")
    )
    version_root = _SUBAGENT_PROMPT_ROOT / str(active["active_version"])
    manifest = yaml.safe_load(
        (version_root / "manifest.yaml").read_text(encoding="utf-8")
    )
    path = manifest.get(key)
    if not path:
        raise ValueError(
            f"PRODUCT_GUIDE manifest에 {label} 프롬프트가 없습니다: key={key}"
        )
    return (version_root / str(path)).read_text(encoding="utf-8").strip()


# ---------------------------------------------------------------------------
# 혜택 관련성 판정(LLM) — 질문한 혜택을 실제로 주는 혜택만 답변 근거로
# ---------------------------------------------------------------------------
class BenefitRelevanceJudge(Protocol):
    """``혜택[]``의 혜택마다 대상 일치·근거 구절·혜택 방식을 분류하는 계약.

    질문의 혜택 방식은 서브에이전트가 정한다(``benefit_method``). 고를지 말지는 판정기가 아니라
    코드가 정한다(``_keeps_benefit``). 판정하지 못하면(오류) None.
    """

    async def judge(
        self,
        *,
        question: str,
        detail_question: str,
        benefit_keywords: Sequence[str],
        benefits: Sequence[Mapping[str, Any]],
    ) -> BenefitRelevanceDecision | None: ...


# 혜택 본문이 질문 대상에 주는 혜택 방식(질문과 상관없이 본문만으로 정한다).
BenefitMethod = Literal["할인", "적립", "혼합", "기타"]

# 질문 방식(서브에이전트 benefit_method)별로 남기는 혜택 방식. "무관"은 모두 남긴다.
_KEPT_BENEFIT_METHODS: dict[str, frozenset[str]] = {
    "할인": frozenset({"할인", "혼합"}),
    "적립": frozenset({"적립", "혼합"}),
    "둘다": frozenset({"할인", "적립", "혼합"}),
    "무관": frozenset({"할인", "적립", "혼합", "기타"}),
}


class BenefitClassification(BaseModel):
    """혜택 하나의 분류."""

    model_config = ConfigDict(extra="forbid")

    number: int = Field(description="입력 혜택의 번호")
    target_match: bool = Field(
        description="본문에서 질문한 혜택 대상(혜택어)이 실제 혜택 대상인지"
    )
    evidence: str = Field(
        description=(
            "target_match 가 true 이면 본문에서 질문한 대상이 혜택 대상으로 적힌 구절을 "
            "본문 글자 그대로 한 구절. false 이면 빈 문자열"
        )
    )
    method: BenefitMethod = Field(
        description="본문이 그 대상에 주는 혜택 방식: 할인 / 적립 / 혼합 / 기타"
    )


class BenefitRelevanceDecision(BaseModel):
    """판정 LLM 의 구조화 출력. 입력 혜택마다 분류 하나씩."""

    model_config = ConfigDict(extra="forbid")

    benefits: list[BenefitClassification]


def question_method_of(parameters: Mapping[str, Any]) -> str:
    """서브에이전트 ``benefit_method`` → 질문 방식(할인/적립/둘다/무관)."""
    return _BENEFIT_METHOD_QUESTION_METHODS.get(
        text(parameters.get("benefit_method")).upper(), "무관"
    )


def evidence_in_body(evidence: str, body: str) -> bool:
    """근거 구절이 본문에 실제로 있는지. 공백·문장부호·대소문자 차이는 무시한다.

    단어 검사가 아니다 — 판정 LLM 이 옮긴 구절이 지어낸 문장이 아닌지만 확인한다.
    """

    quote = _compact(evidence)
    return len(quote) >= 2 and quote in _compact(body)


def _keeps_benefit(
    question_method: str,
    classification: BenefitClassification,
    body: str,
) -> bool:
    """대상이 맞고(근거 구절이 본문에 있고) 혜택 방식이 질문 방식에 맞는 혜택만 남긴다."""

    allowed = _KEPT_BENEFIT_METHODS.get(question_method, _KEPT_BENEFIT_METHODS["무관"])
    return (
        classification.target_match
        and evidence_in_body(classification.evidence, body)
        and classification.method in allowed
    )


class GenosBenefitRelevanceJudge:
    """GenOS LLM 구조화 출력으로 혜택마다 대상 일치·혜택 방식을 분류한다."""

    def __init__(self, settings: Settings, system_prompt: str) -> None:
        llm = ChatOpenAI(
            base_url=settings.genos_openai_base_url,
            model=settings.genos_model,
            api_key=settings.genos_bearer_token,
            temperature=0,
            callbacks=[
                create_llm_usage_callback(
                    stage="product_guide.benefit_relevance",
                    model=settings.genos_model,
                )
            ],
            **settings.llm_client_options,
        )
        self._chain = llm.with_structured_output(
            BenefitRelevanceDecision,
            method="json_schema",
            strict=True,
        )
        self._system_prompt = system_prompt
        self._model = settings.genos_model
        self._max_retries = settings.llm_max_retries

    async def judge(
        self,
        *,
        question: str,
        detail_question: str,
        benefit_keywords: Sequence[str],
        benefits: Sequence[Mapping[str, Any]],
    ) -> BenefitRelevanceDecision | None:
        human = json.dumps(
            {
                "사용자질문": question,
                "세부질문": detail_question,
                "혜택어": list(benefit_keywords),
                "혜택": list(benefits),
            },
            ensure_ascii=False,
        )
        try:
            decision = await self._chain.ainvoke(
                [SystemMessage(content=self._system_prompt), HumanMessage(content=human)]
            )
        except Exception as exc:
            # 판정 실패는 답변 실패가 아니다 — 거르지 않고 답변 규칙(md)에 맡긴다.
            log_failure_diagnostic(
                stage="카드상품 혜택 관련성 판정 LLM",
                code_location=(
                    "app/mcp/scenarios/product_guide.py:GenosBenefitRelevanceJudge.judge"
                ),
                exc=exc,
                likely_cause="GenOS 연결·인증·모델 오류 또는 json_schema 구조화 출력 미지원",
                corrective_action="GENOS_* 환경변수와 structured output 지원 여부를 확인하세요.",
                retry_count=self._max_retries,
                context={"model": self._model, "benefit_count": len(benefits)},
            )
            return None
        if isinstance(decision, BenefitRelevanceDecision):
            return decision
        if isinstance(decision, Mapping):
            try:
                return BenefitRelevanceDecision.model_validate(decision)
            except ValueError:
                return None
        return None


_benefit_relevance_judge: BenefitRelevanceJudge | None = None


def configure_benefit_relevance_judge(judge: BenefitRelevanceJudge | None) -> None:
    """앱 조립 시 혜택 관련성 판정기를 등록한다. None 이면 거르지 않는다."""

    global _benefit_relevance_judge
    _benefit_relevance_judge = judge


def create_benefit_relevance_judge(settings: Settings) -> BenefitRelevanceJudge | None:
    """GenOS 토큰이 있으면 실제 판정기를, 없으면(로컬·테스트) None 을 만든다."""

    if not settings.genos_bearer_token:
        return None
    return GenosBenefitRelevanceJudge(settings, load_benefit_relevance_prompt())


@lru_cache(maxsize=1)
def load_benefit_relevance_prompt() -> str:
    """활성 서브에이전트 manifest 에 등록된 혜택 관련성 판정 프롬프트를 읽는다."""

    return _load_subagent_manifest_prompt(
        BENEFIT_RELEVANCE_PROMPT_MANIFEST_KEY, "혜택 관련성 판정"
    )


# ---------------------------------------------------------------------------
# 조회 결과 해석
# ---------------------------------------------------------------------------
def product_search_payload(execution: McpExecutionResult) -> Mapping[str, Any] | None:
    """정상 조회 결과 JSON 을 돌려준다. 도구 오류·형식 오류면 None."""

    raw_result = execution.result
    if not isinstance(raw_result, Mapping):
        return None
    # 내부망 추출기는 도구 결과를 {"data" : [결과]} 로 감싼다.
    if "조회상태" not in raw_result:
        rows = raw_result.get("data")
        if isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], Mapping):
            raw_result = rows[0]
        elif isinstance(rows, Mapping):
            raw_result = rows
    if raw_result.get("error") is not None:
        return None
    if not isinstance(raw_result.get("조회상태"), str):
        return None
    return raw_result


def preprocess_product_guide_documents(
    *,
    execution: McpExecutionResult,
    detail_scenario_code: str,
    payload: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """조회 결과를 SSE ``sourceDocuments``용 카드·혜택 문서로 나눈다.

    ``payload``를 주면(관련 없는 혜택을 거른 결과) 그것으로, 없으면 도구 결과 그대로 만든다.
    """

    if payload is None:
        payload = product_search_payload(execution)
    if payload is None:
        return []
    documents: list[dict[str, Any]] = []
    base_metadata = {
        "detail_scenario_code": detail_scenario_code,
        "mcp_request_id": execution.request_id,
        "search_status": payload.get("조회상태"),
        "search_arguments": execution.arguments,
    }
    for card in payload.get("카드") or []:
        if not isinstance(card, Mapping):
            continue
        title = text(card.get("카드명")) or "카드 상품"
        lines = [f"카드명: {title}"]
        fees = card.get("연회비")
        if isinstance(fees, Mapping) and fees:
            lines.append(
                "연회비: " + ", ".join(f"{label} {value}" for label, value in fees.items())
            )
        brands = card.get("발급가능브랜드") or []
        if brands:
            lines.append("발급가능브랜드: " + ", ".join(str(brand) for brand in brands))
        if card.get("가족카드발급"):
            lines.append(f"가족카드발급: {card['가족카드발급']}")
        linked = card.get("연결혜택") or []
        if linked:
            lines.append("연결혜택: " + ", ".join(str(item) for item in linked))
        for field in ("연회비안내", "카드설명"):
            if text(card.get(field)):
                lines.append(f"{field}: {text(card.get(field))}")
        documents.append(
            {
                "document_id": f"{execution.request_id}:card:{card.get('번호')}",
                "title": title,
                "source": execution.tool_name,
                "content": "\n".join(lines),
                "metadata": {**base_metadata, "document_type": "card"},
            }
        )
    for index, benefit in enumerate(payload.get("혜택") or [], start=1):
        if not isinstance(benefit, Mapping):
            continue
        content = text(benefit.get("본문"))
        if not content:
            continue
        documents.append(
            {
                "document_id": f"{execution.request_id}:benefit:{index}",
                "title": text(benefit.get("혜택명")) or "카드 혜택",
                "source": execution.tool_name,
                "content": content,
                "metadata": {
                    **base_metadata,
                    "document_type": "benefit",
                    "linked_cards": list(benefit.get("연결카드") or []),
                },
            }
        )
    return documents


_NO_BENEFIT_FOUND = "찾은 혜택 없음"
# 예전 MCP 가 싣던 자연어 메모 필드. 지금 MCP 는 보내지 않는다(필요한 사실은 구조화 필드로 온다).
_LEGACY_NOTICE_FIELD = "확인사항"


def drop_legacy_notices(payload: Mapping[str, Any]) -> Mapping[str, Any]:
    """예전 MCP 결과의 ``확인사항``을 통째로 뺀다 — 답변 LLM 이 그 문장을 옮겨 쓰지 않게."""

    if _LEGACY_NOTICE_FIELD not in payload:
        return payload
    cleaned = dict(payload)
    cleaned.pop(_LEGACY_NOTICE_FIELD, None)
    return cleaned


def _benefit_entries(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    return [benefit for benefit in payload.get("혜택") or [] if isinstance(benefit, Mapping)]


def keep_relevant_benefits(
    payload: Mapping[str, Any],
    matched_numbers: Sequence[int],
    *,
    card_scoped: bool,
    benefit_keywords: Sequence[str],
) -> Mapping[str, Any]:
    """판정 LLM 이 고른 혜택(``혜택[]`` 번호, 1부터)만 남기고 답변 근거를 다시 맞춘다.

    · ``혜택[]``은 고른 혜택만 남긴다.
    · 카드의 ``검색혜택``·``연결혜택``은 그 카드에 연결된 고른 혜택(과 본문을 싣지 못한
      ``생략된혜택``)만 남긴다. 남는 것이 없는 혜택어는 "찾은 혜택 없음"이다.
    · 카드명 없이 혜택으로 찾은 질문이면 고른 혜택이 하나도 연결되지 않은 카드를 뺀다. 카드가
      하나도 남지 않으면 ``결과없음``으로 바꾼다. 카드명을 물은 질문은 카드를 남긴다
      ("XX카드에는 넷플릭스 혜택이 확인되지 않습니다"가 답이다).
    """

    entries = _benefit_entries(payload)
    matched = {number for number in matched_numbers if isinstance(number, int)}
    kept = [benefit for number, benefit in enumerate(entries, start=1) if number in matched]
    omitted = set(_string_list(payload.get("생략된혜택")))
    if omitted:
        # 본문이 없어 판정하지 못한 혜택이다. 그 혜택으로만 찾은 카드는 답변 규칙(md)이 빼므로
        # 카드가 조용히 누락된다. 자주 보이면 MCP PRODUCT_RESULT_MAX_CHARS 를 늘린다.
        logger.warning(
            "======== 카드상품 혜택 관련성 판정 — 본문 없는 혜택\n생략된혜택수=%d\n"
            "조치=MCP_server PRODUCT_RESULT_MAX_CHARS 확인",
            len(omitted),
        )

    cards: list[dict[str, Any]] = []
    dropped_cards: list[str] = []
    for card in payload.get("카드") or []:
        if not isinstance(card, Mapping):
            continue
        title = text(card.get("카드명"))
        relevant = {
            text(benefit.get("혜택명"))
            for benefit in kept
            if title in _string_list(benefit.get("연결카드"))
        }
        allowed = relevant | omitted
        updated = dict(card)
        has_benefit = bool(relevant)
        hits = card.get("검색혜택")
        if isinstance(hits, Mapping):
            filtered_hits: dict[str, list[str]] = {}
            for keyword, titles in hits.items():
                titles_kept = [name for name in _string_list(titles) if name in allowed]
                has_benefit = has_benefit or bool(titles_kept)
                filtered_hits[keyword] = titles_kept or [_NO_BENEFIT_FOUND]
            updated["검색혜택"] = filtered_hits
            updated["연결혜택"] = [
                name for name in _string_list(card.get("연결혜택")) if name in allowed
            ]
        if not card_scoped and not has_benefit:
            dropped_cards.append(title)
            continue
        cards.append(updated)
    for number, card in enumerate(cards, start=1):
        card["번호"] = number

    cleaned = dict(payload)
    cleaned["카드"] = cards
    if kept:
        cleaned["혜택"] = kept
    else:
        cleaned.pop("혜택", None)
    total = payload.get("카드총건수")
    if isinstance(total, int):
        cleaned["카드총건수"] = max(len(cards), total - len(dropped_cards))
    if not card_scoped and not cards:
        cleaned["조회상태"] = _STATUS_NO_RESULTS
        cleaned["안내"] = (
            f"질문하신 혜택({', '.join(benefit_keywords)})이 확인되는 카드를 찾지 못했습니다."
        )
        cleaned["카드총건수"] = 0
        cleaned.pop("생략된혜택", None)
    logger.info(
        "======== 카드상품 혜택 관련성 판정 반영\n혜택어=%s\n남긴혜택=%s\n뺀혜택=%s\n"
        "뺀카드=%s\n조회상태=%s",
        list(benefit_keywords),
        [text(benefit.get("혜택명")) for benefit in kept],
        [
            text(benefit.get("혜택명"))
            for number, benefit in enumerate(entries, start=1)
            if number not in matched
        ],
        dropped_cards,
        cleaned.get("조회상태"),
    )
    return cleaned


async def _filter_irrelevant_benefits(
    context: ScenarioRagOutputContext,
    item: ScenarioRagOutputItem,
    payload: Mapping[str, Any],
) -> tuple[Mapping[str, Any], bool]:
    """혜택어로 찾은 결과면 판정 LLM 으로 질문과 맞지 않는 혜택·카드를 답변 근거에서 뺀다.

    ``(결과, 판정반영여부)``를 돌려준다. 판정반영여부가 True 일 때만 남은 카드가 "질문한 혜택이
    본문에서 확인된 카드"다(``답변카드목록``을 만든다).

    · 판정기는 혜택마다 대상 일치·근거 구절·혜택 방식을 분류하고, 남길지는 코드가 서브에이전트의
      질문 방식(``benefit_method``)과 맞춰 정한다.

    · 혜택이 많으면 ``BENEFIT_RELEVANCE_CHUNK_SIZE``개씩 나눠 동시에 판정한다.
    · 일부 묶음만 실패하면 그 묶음의 혜택은 고르지 않은 것으로 본다(틀린 카드 안내보다 빼는 편이 안전).
    · 모두 실패하면 거르지 않고, 카드명 없이 찾은 질문이면 관련도 순 앞의
      ``BENEFIT_RELEVANCE_FALLBACK_MAX_CARDS``장과 그 카드의 혜택만 남긴다.
    """

    arguments = item.execution.arguments or {}
    keywords = _string_list(arguments.get("benefit_keywords"))
    entries = _benefit_entries(payload)
    judge = _benefit_relevance_judge
    if (
        not BENEFIT_RELEVANCE_FILTER_ENABLED
        or judge is None
        or not keywords
        or not entries
        or text(payload.get("조회상태")) not in (_STATUS_OK, _STATUS_PARTIAL)
    ):
        return payload, False
    card_scoped = bool(_string_list(arguments.get("card_names")))
    matched = await _judge_benefits_in_chunks(
        judge,
        question=context.master_query,
        detail_question=item.query,
        benefit_keywords=keywords,
        question_method=question_method_of(_subagent_parameters(item)),
        entries=entries,
    )
    if matched is None:
        if card_scoped:
            return payload, False
        return cap_unjudged_cards(payload, BENEFIT_RELEVANCE_FALLBACK_MAX_CARDS), False
    return (
        keep_relevant_benefits(
            payload,
            sorted(matched),
            card_scoped=card_scoped,
            benefit_keywords=keywords,
        ),
        True,
    )


async def _judge_benefits_in_chunks(
    judge: BenefitRelevanceJudge,
    *,
    question: str,
    detail_question: str,
    benefit_keywords: Sequence[str],
    question_method: str,
    entries: Sequence[Mapping[str, Any]],
) -> set[int] | None:
    """``혜택[]``을 묶음으로 나눠 동시에 분류하고, 남길 혜택 번호(전체 기준, 1부터)를 돌려준다.

    · 묶음 안의 번호는 1부터 다시 매겨 판정기에 넘기고, 돌아온 번호를 전체 번호로 되돌린다.
    · 질문 방식은 서브에이전트가 정한 값 하나를 모든 묶음에 똑같이 쓴다.
    · 남길지는 코드가 정한다 — 대상 일치이고, 근거 구절이 본문에 있고, 혜택 방식이 질문 방식에
      맞을 때(``_keeps_benefit``).
    · 판정기가 분류를 빠뜨린 혜택은 남기지 않는다. 모든 묶음이 실패하면 None.
    """

    size = max(1, BENEFIT_RELEVANCE_CHUNK_SIZE)
    chunks = [
        (start, list(entries[start:start + size]))
        for start in range(0, len(entries), size)
    ]
    semaphore = asyncio.Semaphore(max(1, BENEFIT_RELEVANCE_MAX_CONCURRENCY))

    async def run(
        start: int, chunk: list[Mapping[str, Any]]
    ) -> dict[int, BenefitClassification] | None:
        async with semaphore:
            decision = await judge.judge(
                question=question,
                detail_question=detail_question,
                benefit_keywords=list(benefit_keywords),
                benefits=[
                    {
                        "번호": number,
                        "혜택명": text(benefit.get("혜택명")),
                        "본문": text(benefit.get("본문")),
                    }
                    for number, benefit in enumerate(chunk, start=1)
                ],
            )
        if decision is None:
            return None
        return {
            start + item.number: item
            for item in decision.benefits
            if 1 <= item.number <= len(chunk)
        }

    results = await asyncio.gather(
        *(run(start, chunk) for start, chunk in chunks), return_exceptions=True
    )
    classified: dict[int, BenefitClassification] = {}
    failed: list[int] = []
    judged_numbers: set[int] = set()
    for index, result in enumerate(results):
        if isinstance(result, BaseException) or result is None:
            failed.append(index + 1)
            continue
        classified.update(result)
        start, chunk = chunks[index]
        judged_numbers.update(range(start + 1, start + len(chunk) + 1))
    if len(failed) == len(chunks):
        logger.info(
            "======== 카드상품 혜택 관련성 판정(묶음)\n혜택수=%d\n묶음수=%d\n결과=모두 실패",
            len(entries),
            len(chunks),
        )
        return None

    def body(number: int) -> str:
        return text(entries[number - 1].get("본문"))

    matched = {
        number
        for number, classification in classified.items()
        if _keeps_benefit(question_method, classification, body(number))
    }
    missing = sorted(judged_numbers - set(classified))
    logger.info(
        "======== 카드상품 혜택 관련성 판정(묶음)\n혜택수=%d\n묶음크기=%d\n묶음수=%d\n"
        "실패묶음=%s\n질문방식=%s\n분류누락=%s\n남긴혜택수=%d\n분류=%s",
        len(entries),
        size,
        len(chunks),
        failed,
        question_method,
        [text(entries[number - 1].get("혜택명")) for number in missing],
        len(matched),
        [
            {
                "혜택명": text(entries[number - 1].get("혜택명")),
                "대상일치": classification.target_match,
                "근거": classification.evidence,
                "근거확인": evidence_in_body(classification.evidence, body(number)),
                "방식": classification.method,
                "남김": number in matched,
            }
            for number, classification in sorted(classified.items())
        ],
    )
    if failed:
        logger.warning(
            "======== 카드상품 혜택 관련성 판정 일부 실패\n실패묶음=%s\n"
            "처리=실패한 묶음의 혜택은 답변 근거에서 뺌",
            failed,
        )
    return matched


def cap_unjudged_cards(payload: Mapping[str, Any], max_cards: int) -> Mapping[str, Any]:
    """판정하지 못한 혜택어 결과를 관련도 순 앞의 ``max_cards``장과 그 카드의 혜택으로 줄인다.

    판정이 실패하면 거르지 않은 결과가 그대로 답변 LLM 에 들어가 입력이 커진다. MCP 는 카드를
    연결 혜택 점수 순으로 주므로 앞에서부터 남긴다.
    """

    cards = [card for card in payload.get("카드") or [] if isinstance(card, Mapping)]
    if len(cards) <= max_cards:
        return payload
    kept_cards = cards[:max_cards]
    titles = {text(card.get("카드명")) for card in kept_cards}
    cleaned = dict(payload)
    cleaned["카드"] = kept_cards
    kept_benefits = [
        benefit
        for benefit in _benefit_entries(payload)
        if titles & set(_string_list(benefit.get("연결카드")))
    ]
    if kept_benefits:
        cleaned["혜택"] = kept_benefits
    else:
        cleaned.pop("혜택", None)
    logger.warning(
        "======== 카드상품 혜택 관련성 판정 실패 — 카드 수 제한\n카드수=%d\n남긴카드수=%d",
        len(cards),
        len(kept_cards),
    )
    return cleaned


def verified_benefit_cards(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """판정을 거친 결과에서 질문한 혜택이 본문으로 확인된 카드(``카드[]`` 순서 그대로).

    ``혜택[]``에 남은(판정에서 고른) 혜택의 ``연결카드``인 카드만이다. 본문이 없어 판정하지 못한
    ``생략된혜택``으로만 걸린 카드는 넣지 않는다.
    """

    linked = {
        title
        for benefit in _benefit_entries(payload)
        for title in _string_list(benefit.get("연결카드"))
    }
    return [
        card
        for card in payload.get("카드") or []
        if isinstance(card, Mapping) and text(card.get("카드명")) in linked
    ]


def benefit_answer_cards(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """판정을 거친 대상카드와 그 카드의 혜택명(``카드[]`` 순서 그대로).

    혜택명은 판정에서 고른 혜택 중 그 카드에 연결된 것이다(``혜택[].연결카드``).
    예) [{"카드명": "A카드", "혜택명": ["S-OIL 리터당 40원 할인"]}, ...]
    """

    benefit_titles: dict[str, list[str]] = {}
    for benefit in _benefit_entries(payload):
        name = text(benefit.get("혜택명"))
        for title in _string_list(benefit.get("연결카드")):
            names = benefit_titles.setdefault(title, [])
            if name and name not in names:
                names.append(name)
    return [
        {"카드명": text(card.get("카드명")),
         "혜택명": benefit_titles.get(text(card.get("카드명")), [])}
        for card in verified_benefit_cards(payload)
    ]


def limit_benefit_text(payload: Mapping[str, Any], max_chars: int) -> Mapping[str, Any]:
    """혜택 본문 총 글자가 ``max_chars``를 넘으면 관련도가 낮은 카드의 혜택부터 본문을 뺀다.

    카드 순서(관련도 순)에서 가장 앞에 있는 연결카드의 순위로 혜택 순위를 정하고, 순위대로
    예산 안에서 남긴다. 뺀 혜택은 이름만 ``생략된혜택``에 넣는다. 본문 중간은 자르지 않는다.
    카드 목록(``카드[]``)은 줄이지 않는다.
    """

    entries = _benefit_entries(payload)
    total = sum(len(text(benefit.get("본문"))) for benefit in entries)
    if total <= max_chars:
        return payload
    card_rank = {
        text(card.get("카드명")): index
        for index, card in enumerate(payload.get("카드") or [])
        if isinstance(card, Mapping)
    }

    def rank(index: int) -> tuple[int, int]:
        linked = _string_list(entries[index].get("연결카드"))
        best = min((card_rank[title] for title in linked if title in card_rank),
                   default=len(card_rank))
        return best, index

    kept_indexes: set[int] = set()
    used = 0
    for index in sorted(range(len(entries)), key=rank):
        size = len(text(entries[index].get("본문")))
        if kept_indexes and used + size > max_chars:
            continue
        kept_indexes.add(index)
        used += size
    kept = [benefit for index, benefit in enumerate(entries) if index in kept_indexes]
    dropped = [
        text(benefit.get("혜택명"))
        for index, benefit in enumerate(entries)
        if index not in kept_indexes
    ]
    cleaned = dict(payload)
    cleaned["혜택"] = kept
    cleaned["생략된혜택"] = list(
        dict.fromkeys([*_string_list(payload.get("생략된혜택")), *dropped])
    )
    logger.info(
        "======== 카드상품 답변 입력 혜택 본문 제한\n본문총글자=%d\n상한=%d\n남긴혜택수=%d\n"
        "뺀혜택수=%d",
        total,
        max_chars,
        len(kept),
        len(dropped),
    )
    return cleaned


def has_fee_condition(arguments: Mapping[str, Any]) -> bool:
    return any(arguments.get(name) not in (None, "", [], False) for name in _FEE_CONDITION_ARGUMENTS)


def strip_fee_fields_for_benefit_answer(
    payload: Mapping[str, Any],
    *,
    detail_code: str,
    arguments: Mapping[str, Any],
) -> Mapping[str, Any]:
    """혜택을 묻는 detail 이고 연회비 조건이 없으면 답변 LLM 입력에서 연회비 관련 카드 필드를 뺀다.

    답변 LLM 입력에만 적용한다. 출처 문서(sourceDocuments)는 그대로 둔다.
    """

    fields = BENEFIT_ANSWER_DROPPED_CARD_FIELDS.get(detail_code.strip().upper())
    if not fields or has_fee_condition(arguments):
        return payload
    cleaned = dict(payload)
    cleaned["카드"] = [
        {key: value for key, value in card.items() if key not in fields}
        if isinstance(card, Mapping)
        else card
        for card in payload.get("카드") or []
    ]
    return cleaned


def _compact(value: str) -> str:
    """질문 포함 여부 비교용 — NFKC · 소문자 · 글자/숫자만."""

    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", value or "").casefold())


def hide_search_only_card_names(
    payload: Mapping[str, Any],
    *,
    question_texts: Sequence[str],
) -> Mapping[str, Any]:
    """일부확인 결과에서 사용자가 질문에 적지 않은 검색용 카드명을 걷어 낸다.

    서브에이전트는 한글 카드명에 영문 표기를 붙여 함께 넘긴다("삼성화재 삼성카드" +
    "Samsung Fire & Marine Samsung card"). 한글명으로 카드가 확정됐는데 붙인 영문 표기만
    상품을 찾지 못하면 MCP 는 ``일부확인``과 ``확인필요카드명: ["Samsung Fire …"]``을 돌려준다.
    그 이름은 사용자가 말한 적 없는 검색 보조값이라 답변에 보여 줄 이유가 없다.

    · ``확인필요카드명`` 중 질문(마스터 보정 질문·세부 질문·검색 질문)에 들어 있지 않은 이름은 뺀다.
    · 남는 이름이 없으면 ``정상``으로 바꾸고 일부확인 ``안내``·``카드명후보``를 지운다.
    · 남는 이름(사용자가 직접 적은 카드명)이 있으면 ``확인필요카드명``을 그 이름만 남긴다.
    확정된 카드가 하나도 없으면(확인필요) 손대지 않는다 — 그때는 후보로 되묻는다.
    """

    if text(payload.get("조회상태")) != _STATUS_PARTIAL or not payload.get("카드"):
        return payload
    missing = _string_list(payload.get("확인필요카드명"))
    if not missing:
        return payload
    questions = [_compact(question) for question in question_texts if text(question)]
    typed = [
        name
        for name in missing
        if _compact(name) and any(_compact(name) in question for question in questions)
    ]
    if len(typed) == len(missing):
        return payload

    cleaned = dict(payload)
    if typed:
        cleaned["확인필요카드명"] = typed
    else:
        cleaned["조회상태"] = _STATUS_OK
        cleaned.pop("확인필요카드명", None)
        cleaned.pop("카드명후보", None)
        # 일부확인의 ``안내``는 "일부 카드명은 … 찾지 못했습니다" 뿐이라 정상이 되면 쓸 데가 없다.
        cleaned.pop("안내", None)
    logger.info(
        "======== 카드상품 검색용 카드명 숨김\n숨긴카드명=%s\n남은확인필요카드명=%s\n조회상태=%s",
        [name for name in missing if name not in typed],
        typed,
        cleaned["조회상태"],
    )
    return cleaned


def build_card_name_clarification(payloads: Sequence[Mapping[str, Any]]) -> str:
    """카드명을 확정하지 못한 요청들의 후보를 모아 되묻는 고정 문구를 만든다."""

    candidates = list(
        dict.fromkeys(
            text(name)
            for payload in payloads
            for name in payload.get("카드명후보") or []
            if text(name)
        )
    )
    if candidates:
        numbered = "\n".join(
            f"{number}. {name}" for number, name in enumerate(candidates, start=1)
        )
        return f"{_CARD_NAME_CLARIFICATION_ANSWER}\n\n{numbered}"
    notices = list(
        dict.fromkeys(text(payload.get("안내")) for payload in payloads if text(payload.get("안내")))
    )
    return "\n".join(notices) or _CARD_NAME_CLARIFICATION_ANSWER


@lru_cache(maxsize=1)
def load_product_guide_detail_prompts() -> dict[str, str]:
    """활성 답변 manifest 에 등록된 PRODUCT_GUIDE 세부 시나리오별 답변 작성 규칙을 읽는다.

    반환값은 ``{세부 시나리오 코드: md 본문}``이다. 등록이 없거나 파일이 없으면 기동 시점에
    바로 알 수 있도록 예외를 낸다.
    """

    active = yaml.safe_load(
        (_ANSWER_PROMPT_ROOT / "active.yaml").read_text(encoding="utf-8")
    )
    version_root = _ANSWER_PROMPT_ROOT / str(active["active_version"])
    manifest = yaml.safe_load(
        (version_root / "manifest.yaml").read_text(encoding="utf-8")
    )
    mapping = (manifest.get(ANSWER_PROMPT_MANIFEST_KEY) or {}).get(
        PRODUCT_GUIDE_AGENT_CODE
    )
    if not isinstance(mapping, Mapping) or not mapping:
        raise ValueError(
            "answer-generation manifest에 PRODUCT_GUIDE 세부 시나리오 답변 규칙이 없습니다: "
            f"key={ANSWER_PROMPT_MANIFEST_KEY}.{PRODUCT_GUIDE_AGENT_CODE}"
        )
    return {
        str(detail_code).strip().upper(): (version_root / str(path))
        .read_text(encoding="utf-8")
        .strip()
        for detail_code, path in mapping.items()
    }


def product_guide_answer_prompt(
    detail_codes: Sequence[str],
    base_system_prompt: str = "",
) -> str:
    """이번 요청의 세부 시나리오 답변 규칙을 요청 순서대로 합친다(같은 detail 은 한 번).

    공통 답변 서비스(``AnswerPromptBundle.system_for``)가 같은 manifest 키의 규칙을
    ``base_system_prompt``에 이미 붙였으면 그 규칙은 빼고 남은 것만 돌려준다(중복 방지).
    """

    prompts = load_product_guide_detail_prompts()
    selected: list[str] = []
    for code in dict.fromkeys(text(code).upper() for code in detail_codes):
        if code not in prompts:
            raise ValueError(
                "PRODUCT_GUIDE 세부 시나리오 답변 규칙이 등록되지 않았습니다: "
                f"detail_scenario_code={code}, 수정위치=prompts/answer-generation/*/manifest.yaml:"
                f"{ANSWER_PROMPT_MANIFEST_KEY}"
            )
        if prompts[code] not in base_system_prompt:
            selected.append(prompts[code])
    return "\n\n".join(selected)


# ---------------------------------------------------------------------------
# RAG output
# ---------------------------------------------------------------------------
async def product_guide_rag_output(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    """모든 PRODUCT_GUIDE detail 의 조회 결과로 최종 답변을 정확히 한 번 만든다."""

    if not context.items:
        raise ValueError("PRODUCT_GUIDE RAG batch에는 하나 이상의 조회 결과가 필요합니다.")
    invalid_detail_codes = [
        item.detail_scenario_code
        for item in context.items
        if item.detail_scenario_code.strip().upper() not in PRODUCT_GUIDE_DETAIL_CODES
    ]
    if invalid_detail_codes:
        raise ValueError(
            "PRODUCT_GUIDE RAG output handler에 등록되지 않은 세부 시나리오가 "
            f"전달되었습니다: detail_scenario_codes={invalid_detail_codes}"
        )

    payloads: list[Mapping[str, Any]] = []
    # 요청별 답변카드목록(판정을 거친 대상카드와 혜택명). 없으면 None.
    answer_cards: list[list[dict[str, Any]] | None] = []
    documents: list[dict[str, Any]] = []
    for item in context.items:
        detail_code = item.detail_scenario_code.strip().upper()
        payload = product_search_payload(item.execution)
        if payload is None:
            error = (
                item.execution.result.get("error")
                if isinstance(item.execution.result, Mapping)
                else None
            )
            logger.error(
                "======== 카드상품 조회 결과 사용 불가\n"
                "세부시나리오=%s\nMCP추적ID=%s\n오류코드=%s",
                detail_code,
                item.execution.request_id,
                error.get("error_code") if isinstance(error, Mapping) else "형식 오류",
            )
            return ScenarioRagOutput(
                answer=MCP_SAFE_ERROR_MESSAGE,
                metadata={"reason": "product_search_error"},
            )
        payload = drop_legacy_notices(payload)
        payload = hide_search_only_card_names(
            payload,
            question_texts=(
                context.master_query,
                item.query,
                text((item.execution.arguments or {}).get("query")),
            ),
        )
        payload, judged = await _filter_irrelevant_benefits(context, item, payload)
        arguments = item.execution.arguments or {}
        cards_for_answer: list[dict[str, Any]] | None = None
        if (
            judged
            and detail_code in ANSWER_CARD_LIST_DETAIL_CODES
            and not _string_list(arguments.get("card_names"))
            and text(payload.get("조회상태")) in (_STATUS_OK, _STATUS_PARTIAL)
        ):
            # 본문 상한(limit_benefit_text)으로 혜택이 빠지기 전에 정리한다 — 카드는 빠지지 않는다.
            cards_for_answer = benefit_answer_cards(payload) or None
        answer_cards.append(cards_for_answer)
        # 출처 문서(sourceDocuments)는 판정 결과 그대로, 답변 LLM 입력만 본문 상한을 건다.
        documents.extend(
            preprocess_product_guide_documents(
                execution=item.execution,
                detail_scenario_code=detail_code,
                payload=payload,
            )
        )
        payloads.append(limit_benefit_text(payload, ANSWER_BENEFIT_TEXT_MAX_CHARS))

    statuses = [text(payload.get("조회상태")) for payload in payloads]
    logger.info(
        "======== 카드상품 조회 결과 전처리 완료\n"
        "세부시나리오=%s\n조회상태=%s\n출처문서개수=%d",
        [item.detail_scenario_code for item in context.items],
        statuses,
        len(documents),
    )

    if all(status == _STATUS_NEEDS_CLARIFICATION for status in statuses):
        logger.info("======== 카드상품 고정답변 선택\n사유=카드명 미확정(후보 되묻기)")
        return ScenarioRagOutput(
            answer=build_card_name_clarification(payloads),
            metadata={"reason": "card_name_clarification", "statuses": statuses},
        )
    if all(status == _STATUS_NO_RESULTS for status in statuses) and not any(
        payload.get("연회비조건불일치카드") for payload in payloads
    ):
        notices = list(
            dict.fromkeys(
                text(payload.get("안내")) for payload in payloads if text(payload.get("안내"))
            )
        )
        logger.info("======== 카드상품 고정답변 선택\n사유=조건에 맞는 카드·혜택 없음")
        return ScenarioRagOutput(
            answer="\n".join(notices) or _NO_DOCUMENTS_ANSWER,
            metadata={"reason": "no_results", "statuses": statuses},
        )

    requests = _answer_requests(context, payloads, answer_cards)
    if PRODUCT_GUIDE_ANSWERABILITY_CHECK_ENABLED:
        answerable = await context.answerability.is_answerable(
            query=context.master_query,
            documents=documents,
        )
        if not answerable:
            return ScenarioRagOutput(
                answer=get_rag_fixed_response("PRODUCT_GUIDE", "NOT_ANSWERABLE"),
                metadata={"reason": "not_answerable"},
            )

    return ScenarioRagOutput(
        answer=_stream_product_guide_answer(context, requests),
        source_documents=documents,
        metadata={
            "detailScenarioCodes": [item.detail_scenario_code for item in context.items],
            "searchStatuses": statuses,
            "documentCount": len(documents),
            "answerCardCounts": [len(cards or []) for cards in answer_cards],
        },
    )


def _answer_requests(
    context: ScenarioRagOutputContext,
    payloads: Sequence[Mapping[str, Any]],
    answer_cards: Sequence[list[dict[str, Any]] | None] | None = None,
) -> list[dict[str, Any]]:
    """세부 요청마다 답변 유형·요청 파라미터·조회 결과를 묶는다.

    ``answer_cards``는 요청별 답변카드목록(판정을 거친 대상카드와 혜택명)이다. 없으면 None.
    """

    answer_cards = list(answer_cards or [])
    answer_cards += [None] * (len(payloads) - len(answer_cards))
    requests: list[dict[str, Any]] = []
    for number, (item, payload, cards_for_answer) in enumerate(
        zip(context.items, payloads, answer_cards), start=1
    ):
        detail_code = item.detail_scenario_code.strip().upper()
        parameters = item.execution.arguments
        payload = strip_fee_fields_for_benefit_answer(
            payload, detail_code=detail_code, arguments=parameters or {}
        )
        subagent_parameters = _subagent_parameters(item)
        hints = {
            name: subagent_parameters[name]
            for name in _ANSWER_HINT_PARAMETERS
            if subagent_parameters.get(name) not in (None, "", [])
        }
        request: dict[str, Any] = {
            "순번": number,
            "detail_scenario_code": detail_code,
            "답변유형": PRODUCT_GUIDE_ANSWER_TYPES[detail_code],
            "세부질문": item.query,
            "요청파라미터": hints,
            "조회인자": parameters,
            "카드상품조회결과": dict(payload),
        }
        if cards_for_answer:
            # 답변에 빠짐없이 안내할 카드와 혜택명. 답변 규칙(md) "답변카드목록".
            request["답변카드목록"] = cards_for_answer
        if item.execution.workflow_step_code == PRODUCT_SEARCH_RETRY_STEP_CODE:
            # 질문의 카드명을 다르게 적은 후보 제목으로 다시 조회한 결과다. 답변 첫머리에
            # 확정한 제목을 쓰게 한다(답변 규칙 md "카드명재조회").
            request["카드명재조회"] = {
                "질문카드명": _string_list(subagent_parameters.get("card_names")),
                "재조회카드명": _string_list(parameters.get("card_names")),
            }
        requests.append(request)
    return requests


def _subagent_parameters(item: ScenarioRagOutputItem) -> dict[str, Any]:
    """서브에이전트가 추출한 원래 파라미터(benefit_method 등 답변 힌트 포함)."""

    return dict(item.parameters) if isinstance(item.parameters, Mapping) else {}


async def _stream_product_guide_answer(
    context: ScenarioRagOutputContext,
    requests: list[dict[str, Any]],
) -> AsyncIterator[str]:
    """질문·이력·조회 결과를 LLM 에 전달하고 토큰을 그대로 중계한다."""

    requests_text = json.dumps(requests, ensure_ascii=False, default=str)
    history_text = json.dumps(
        [dict(item) for item in context.chat_history],
        ensure_ascii=False,
        default=str,
    )
    human_prompt = (
        f"마스터 보정 사용자 질문:\n{context.master_query}\n\n"
        f"세부 요청별 답변유형·요청파라미터·카드상품 조회 결과:\n{requests_text}\n\n"
        f"같은 에이전트의 이전 대화 이력:\n{history_text}"
    )
    if context.llm is None:
        fallback = (
            "테스트 RAG 답변입니다. 조회된 카드상품 정보를 기반으로 안내합니다. "
            f"참고 결과: {requests_text}"
        )
        for chunk in split_text(fallback):
            yield chunk
        return

    # 공통 답변 서비스가 세부 시나리오 규칙을 이미 system_prompt 에 합쳐 넘긴다.
    # 빠진 규칙이 있을 때만 뒤에 보충한다.
    scenario_prompt = product_guide_answer_prompt(
        [item.detail_scenario_code for item in context.items],
        context.system_prompt,
    )
    system_prompt = f"{context.system_prompt}\n\n{scenario_prompt}".strip()
    logger.info(
        "======== 카드상품 최종 답변 LLM 스트리밍 시작\n"
        "코드위치=app/mcp/scenarios/product_guide.py:"
        "_stream_product_guide_answer\n엔드포인트=%s\n모델=%s\n"
        "질문길이=%d\n세부요청개수=%d\n결과JSON길이=%d\n대화이력개수=%d",
        context.endpoint,
        context.model,
        len(context.master_query),
        len(requests),
        len(requests_text),
        len(context.chat_history),
    )
    try:
        async for chunk in context.llm.astream(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=human_prompt),
            ]
        ):
            chunk_text = _message_content_text(getattr(chunk, "content", ""))
            if chunk_text:
                yield chunk_text
    except Exception as exc:
        log_failure_diagnostic(
            stage="카드상품 최종 RAG 답변 LLM 스트리밍",
            code_location=(
                "app/mcp/scenarios/product_guide.py:_stream_product_guide_answer"
            ),
            exc=exc,
            likely_cause=(
                "GenOS LLM 연결·인증·모델 오류, 입력 크기 초과 또는 스트림 도중 "
                "연결 종료"
            ),
            corrective_action=(
                "MCP_server PRODUCT_RESULT_MAX_CHARS와 GenOS LLM 설정을 확인하세요."
            ),
            retry_count=context.max_retries,
            context={
                "detail_scenario_codes": [
                    item.detail_scenario_code for item in context.items
                ],
                "result_json_length": len(requests_text),
            },
        )
        raise
    logger.info(
        "======== 카드상품 최종 답변 LLM 스트리밍 완료\n세부요청개수=%d",
        len(requests),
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

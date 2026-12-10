"""TABLET 문서 검색부터 RAG 답변까지 담당하는 전용 파이프라인.

RAG 검색어는 프론트 Action으로 받지 않는다. 마스터 보정 질문과 서브에이전트가
세부 시나리오별로 추출한 keywords를 Databricks 하이브리드 검색에 전달한다.
검색 결과 schema 변환, 임계값, reranking, 답변 가능성 판별과 최종 LLM
스트리밍도 이 파일에서 직접 관리한다. 다른 RAG 에이전트의 규칙과 섞지 않는다.
"""

import json
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Any
from time import perf_counter

from langchain_core.messages import HumanMessage, SystemMessage

from app.mcp.models import McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios.contracts import (
    ScenarioRagOutput,
    ScenarioRagOutputContext,
)
from app.mcp.scenarios.helpers import keyword_list, text, html_to_markdown
from app.observability import log_failure_diagnostic, logger, collect_llm_usage
from app.streaming import split_text


_NO_DOCUMENTS_ANSWER = (
    "질문과 관련된 태블릿 FAQ 문서를 찾지 못했습니다. 질문을 조금 더 "
    "구체적으로 입력해 주세요."
)
_NOT_ANSWERABLE_ANSWER = (
    "조회된 태블릿 FAQ 문서만으로는 질문에 정확히 답변할 수 없습니다. "
    "질문을 구체적으로 입력하거나 관련 업무 담당 채널을 통해 확인해 주세요."
)


# ---------------------------------------------------------------------------
# 태블릿 RAG 커스터마이징 지점
# ---------------------------------------------------------------------------
# 별도의 공통 policy/registry에서 가져오지 않는다. 태블릿 검색을 바꿀 때는
# 이 파일의 값과 아래 tablet_document_search()의 payload만 수정한다.ㅁㄴ
# 수정 필요
TABLET_DOCUMENT_CHARACTER_THRESHOLD = 60_000
TABLET_FIRST_SEARCH_NUM_RESULTS = 1
TABLET_SECOND_SEARCH_NUM_RESULTS = 30

# 중요: 아래 문자열은 현재 테스트용 기본값이다. 실제 Databricks MCP가 허용하는
# output_type 명칭이 다르면 이 두 줄만 실제 계약값으로 변경한다.
TABLET_FIRST_SEARCH_OUTPUT_TYPE = "doc"
TABLET_SECOND_SEARCH_OUTPUT_TYPE = "chunk"

# 문서번호는 이 dict에 세부 시나리오별로 직접 등록한다.
TABLET_DOCUMENT_NUMBER_BY_DETAIL_CODE: dict[str,str] = {
    "TABLET_ISSUE" : "ULD_20260002000000000001_00, # 태블릿유치 FAQ
}

TABLET_ANSWERABILITY_CHECK_ENABLES = False

# 세부 시나리오별 검색 점수 임계값도 이 파일에서 직접 관리한다.
TABLET_RETRIEVAL_SCORE_THRESHOLDS: dict[str, float] = {
    "TABLET_ISSUE": 0.8,
}

async def tablet_document_search(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """태블릿 1차/2차 MCP payload를 이 함수에서 직접 구성해 호출한다."""

"""QUALIFICATION 문서 검색부터 RAG 답변까지 담당하는 전용 파이프라인.

RAG 검색어는 프론트 Action으로 받지 않는다. 마스터 보정 질문과 서브에이전트가
세부 시나리오별로 추출한 keywords를 Databricks 하이브리드 검색에 전달한다.
검색 결과 schema 변환, 임계값, 답변 가능성 판별과 최종 LLM
스트리밍도 이 파일에서 직접 관리한다. 다른 RAG 에이전트의 규칙과 섞지 않는다.
"""

import json
from collections.abc import AsyncIterator, Mapping, Sequence
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from langchain_core.messages import HumanMessage, SystemMessage

from app.mcp.models import McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios.contracts import (
    ScenarioRagOutput,
    ScenarioRagOutputContext,
)
from app.mcp.scenarios.helpers import keyword_list, text
from app.observability import log_failure_diagnostic, logger
from app.query_period import extract_birth_parts, full_age
from app.subagents.fixed_responses import get_rag_fixed_response


_NO_DOCUMENTS_ANSWER = get_rag_fixed_response("QUALIFICATION", "NO_DOCUMENTS")
_NOT_ANSWERABLE_ANSWER = get_rag_fixed_response(
    "QUALIFICATION",
    "NOT_ANSWERABLE",
)


# ---------------------------------------------------------------------------
# 자격기준 RAG 커스터마이징 지점
# ---------------------------------------------------------------------------
# 별도의 공통 policy/registry에서 가져오지 않는다. 자격기준 검색을 바꿀 때는
# 이 파일의 값과 아래 qualification_document_search()의 payload만 수정한다.
QUALIFICATION_DOCUMENT_CHARACTER_THRESHOLD = 12_000
QUALIFICATION_FIRST_SEARCH_NUM_RESULTS = 5
QUALIFICATION_SECOND_SEARCH_NUM_RESULTS = 30

# 중요: 아래 문자열은 현재 테스트용 기본값이다. 실제 Databricks MCP가 허용하는
# output_type 명칭이 다르면 이 두 줄만 실제 계약값으로 변경한다.
QUALIFICATION_FIRST_SEARCH_OUTPUT_TYPE = "summary"
QUALIFICATION_SECOND_SEARCH_OUTPUT_TYPE = "full"

# 운영 문서번호는 이 dict에 세부 시나리오별로 직접 등록한다.
# 예: "NEW_MEMBER_QUALIFICATION": "128174"
QUALIFICATION_DOCUMENT_NUMBER_BY_DETAIL_CODE: dict[str, str] = {}

QUALIFICATION_ANSWERABILITY_CHECK_ENABLED = True

# 세부 시나리오별 검색 점수 임계값도 이 파일에서 직접 관리한다.
QUALIFICATION_RETRIEVAL_SCORE_THRESHOLDS: dict[str, float] = {
    "NEW_MEMBER_QUALIFICATION": 0.60,
    "FOREIGNER_QUALIFICATION": 0.62,
    "MINOR_QUALIFICATION": 0.62,
    "FAMILY_CARD_ISSUANCE_QUALIFICATION": 0.60,
}


async def qualification_document_search(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """자격기준 1차/2차 MCP payload를 이 함수에서 직접 구성해 호출한다."""

    query = text(context.subagent.parameters.get("rag_query")) or context.refined_query
    keywords = keyword_list(
        context.subagent.parameters.get("keywords"),
        fallback_query=query,
    )
    detail_code = context.subagent.detail_scenario_code.strip().upper()

    # document_number는 운영자가 세부 시나리오에 맞게 직접 매핑할 수 있다.
    # 현재 요청 파라미터나 request_context에 값이 있으면 우선 사용하고, 값이
    # 없을 때는 detail_code를 사용해 filter 형식 자체가 깨지지 않게 한다.
    document_number = text(
        QUALIFICATION_DOCUMENT_NUMBER_BY_DETAIL_CODE.get(detail_code)
    )
    if not document_number:
        document_number = text(context.subagent.parameters.get("document_number"))
    if not document_number:
        document_number = text(context.request_context.get("document_number"))
    if not document_number:
        document_number = detail_code

    # 이 변수의 실제 값에는 역슬래시가 없다. raw HTTP JSON에서 보이는 \"는
    # 문자열 안쪽 따옴표를 표현하기 위한 JSON 표기일 뿐이다.
    filter_value = f'{{"blsm_doc_id":["{document_number}"]}}'

    if context.rag_search_pass == "SECOND":
        # ---------------------- 자격기준 2차 조회 payload ----------------------
        step_code = "QUALIFICATION_DOCUMENT_SEARCH_SECOND"
        arguments: dict[str, Any] = {
            "query": query,
            "keywords": keywords,
            "query_type": "HYBRID",
            "index_name": "qualification_documents",
            "columns": [
                "document_id",
                "title",
                "content",
                "source_uri",
                "updated_at",
            ],
            "output_type": QUALIFICATION_SECOND_SEARCH_OUTPUT_TYPE,
            "num_results": QUALIFICATION_SECOND_SEARCH_NUM_RESULTS,
            "filter": filter_value,
        }
    else:
        # ---------------------- 자격기준 1차 조회 payload ----------------------
        step_code = "QUALIFICATION_DOCUMENT_SEARCH"
        arguments = {
            "query": query,
            "keywords": keywords,
            "query_type": "HYBRID",
            "index_name": "qualification_documents",
            "columns": [
                "document_id",
                "title",
                "content",
                "source_uri",
                "updated_at",
            ],
            "output_type": QUALIFICATION_FIRST_SEARCH_OUTPUT_TYPE,
            "num_results": QUALIFICATION_FIRST_SEARCH_NUM_RESULTS,
            "filter": filter_value,
        }

    logger.info(
        "======== 자격기준 문서 검색 실행\n"
        "세부시나리오=%s\n검색차수=%s\noutput_type=%s\n조회건수=%d\n"
        "검색질문길이=%d\n키워드개수=%d\nMCP인자키=%s\n"
        "filter와 arguments 본문로그=생략",
        detail_code,
        context.rag_search_pass,
        arguments["output_type"],
        arguments["num_results"],
        len(query),
        len(keywords),
        sorted(arguments),
    )
    return await context.call(
        step_code=step_code,
        tool_name="databricks_hybrid_search",
        arguments=arguments,
    )


def qualification_document_character_count(
    execution: McpExecutionResult,
) -> int:
    """자격기준 검색 결과의 모든 ``content`` 본문 글자 수를 합산한다."""

    raw_result = execution.result
    if not isinstance(raw_result, Mapping):
        return 0
    rows = raw_result.get("data")
    if not isinstance(rows, list):
        return 0
    return sum(
        len(str(row.get("content") or ""))
        for row in rows
        if isinstance(row, Mapping)
    )


def qualification_second_search_decision(
    executions: Sequence[tuple[str, McpExecutionResult]],
) -> dict[str, Any]:
    """자격기준 전체 1차 결과를 합산해 2차 조회 여부를 직접 결정한다."""

    detail_character_counts = {
        detail_code: qualification_document_character_count(execution)
        for detail_code, execution in executions
    }
    total_character_count = sum(detail_character_counts.values())
    already_second = any(
        execution.workflow_step_code == "QUALIFICATION_DOCUMENT_SEARCH_SECOND"
        for _, execution in executions
    )
    all_first_searches_succeeded = bool(executions) and all(
        execution.succeeded and execution.outcome == "SUCCESS"
        for _, execution in executions
    )
    should_search_again = (
        all_first_searches_succeeded
        and not already_second
        and total_character_count > QUALIFICATION_DOCUMENT_CHARACTER_THRESHOLD
    )
    return {
        "detail_character_counts": detail_character_counts,
        "total_character_count": total_character_count,
        "character_threshold": QUALIFICATION_DOCUMENT_CHARACTER_THRESHOLD,
        "all_first_searches_succeeded": all_first_searches_succeeded,
        "already_second": already_second,
        "should_search_again": should_search_again,
    }


async def qualification_rag_output(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    """모든 자격기준 detail 문서를 합쳐 LLM 답변을 정확히 한 번 만든다."""

    if not context.items:
        raise ValueError("자격기준 RAG batch에는 하나 이상의 검색 결과가 필요합니다.")

    documents: list[dict[str, Any]] = []
    detail_codes: list[str] = []
    for item in context.items:
        detail_code = item.detail_scenario_code.strip().upper()
        logger.info(
            "======== 자격기준 조회 결과별 전처리 시작\n"
            "세부시나리오=%s\nMCP추적ID=%s\nMCP도구=%s",
            detail_code,
            item.execution.request_id,
            item.execution.tool_name,
        )
        retrieval_score_threshold = QUALIFICATION_RETRIEVAL_SCORE_THRESHOLDS.get(
            detail_code
        )
        if retrieval_score_threshold is None:
            raise ValueError(
                "자격기준 RAG 정책이 등록되지 않았습니다: "
                f"detail_scenario_code={detail_code}"
            )
        detail_documents = preprocess_qualification_documents(
            execution=item.execution,
            detail_scenario_code=detail_code,
        )
        detail_documents = _filter_qualification_documents(
            documents=detail_documents,
            threshold=retrieval_score_threshold,
            agent_code=context.agent_code,
            detail_scenario_code=detail_code,
        )
        detail_codes.append(detail_code)
        documents.extend(detail_documents)
        logger.info(
            "======== 자격기준 조회 결과별 전처리 완료\n"
            "세부시나리오=%s\n현재결과유효문서=%d\n누적유효문서=%d",
            detail_code,
            len(detail_documents),
            len(documents),
        )

    if not documents:
        logger.info(
            "======== 자격기준 RAG 고정답변 선택\n"
            "세부시나리오=%s\n사유=전체 검색 결과 중 임계점수 통과 문서 없음",
            detail_codes,
        )
        return ScenarioRagOutput(
            answer=_NO_DOCUMENTS_ANSWER,
            metadata={"reason": "no_retrieval_documents"},
        )

    second_search_used = any(
        item.execution.workflow_step_code
        == "QUALIFICATION_DOCUMENT_SEARCH_SECOND"
        for item in context.items
    )
    answer_query = _qualification_batch_query(context)
    today = datetime.now(ZoneInfo("Asia/Seoul")).date()

    if QUALIFICATION_ANSWERABILITY_CHECK_ENABLED:
        history_text = json.dumps(
            [dict(item) for item in context.chat_history], ensure_ascii=False, default=str,
        )
        answerable = await context.answerability.is_answerable(
            query=(
                f"{answer_query}\n\n오늘 날짜(한국 시간): {today.isoformat()}\n"
                "현재 만 나이의 기준일은 제공된 오늘 날짜다. 문서 본문이 해당 자격의 "
                "판정일을 명시한 경우에만 그 날짜를 자격 판정에 적용한다. "
                "문서 작성·수정일, 예시 날짜, 이전 대화의 날짜는 현재 나이 기준일로 쓰지 않는다. "
                "문서의 연령 기준을 안내하거나 생년월일로 계산해 적용할 수 있으면 답변 가능하다. "
                "이전 대화는 같은 대상의 생략된 조건을 확인할 때만 참고한다.\n"
                f"같은 에이전트의 이전 대화 이력:\n{history_text}"
            ),
            documents=documents,
        )
        if not answerable:
            logger.info(
                "======== 자격기준 RAG 고정답변 선택\n"
                "세부시나리오=%s\n사유=통합 LLM 문서 답변 가능성 판별 false",
                detail_codes,
            )
            return ScenarioRagOutput(
                answer=_NOT_ANSWERABLE_ANSWER,
                metadata={"reason": "not_answerable"},
            )

    logger.info(
        "======== 자격기준 통합 RAG output 준비 완료\n"
        "세부시나리오=%s\n검색차수=%s\n"
        "최종문서개수=%d\n통합질문길이=%d",
        detail_codes,
        "SECOND" if second_search_used else "FIRST",
        len(documents),
        len(answer_query),
    )
    return ScenarioRagOutput(
        answer=_stream_qualification_answer(context, documents, today=today),
        source_documents=documents,
        metadata={
            "detailScenarioCodes": detail_codes,
            "documentCount": len(documents),
            "documentCharacterCount": sum(
                qualification_document_character_count(item.execution)
                for item in context.items
            ),
            "searchPass": "SECOND" if second_search_used else "FIRST",
        },
    )


def preprocess_qualification_documents(
    *,
    execution: McpExecutionResult,
    detail_scenario_code: str,
) -> list[dict[str, Any]]:
    """자격기준 MCP ``data`` 행을 RAG 문서 계약으로 변환한다.

    Databricks MCP의 실제 컬럼명이 바뀌면 이 함수의 row 필드 매핑만 수정한다.
    다른 서브에이전트와 공통 파서를 공유하지 않아 독립적으로 변경할 수 있다.
    """

    raw_result = execution.result
    if not isinstance(raw_result, Mapping):
        raise ValueError("자격기준 MCP structuredContent는 object 형식이어야 합니다.")
    rows = raw_result.get("data")
    if not isinstance(rows, list):
        raise ValueError(
            "자격기준 MCP structuredContent.data는 list 형식이어야 합니다."
        )

    documents: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            raise ValueError(
                "자격기준 MCP data의 각 문서는 object 형식이어야 합니다: "
                f"index={index}"
            )
        content = str(row.get("content") or "").strip()
        if not content:
            logger.info(
                "======== 자격기준 검색 문서 제외\n"
                "순번=%d\n사유=content 없음",
                index,
            )
            continue
        document_id = str(
            row.get("document_id")
            or f"{execution.request_id}:qualification-document:{index}"
        )
        documents.append(
            {
                "document_id": document_id,
                "title": str(row.get("title") or "자격기준 조회 문서"),
                "source": execution.tool_name,
                "content": content,
                "metadata": {
                    "detail_scenario_code": detail_scenario_code,
                    "mcp_request_id": execution.request_id,
                    "source_uri": row.get("source_uri"),
                    "updated_at": row.get("updated_at"),
                    "score": row.get("score"),
                    "matched_query": row.get("matched_query"),
                    "search_arguments": execution.arguments,
                },
            }
        )

    logger.info(
        "======== 자격기준 MCP 검색 결과 전처리 완료\n"
        "세부시나리오=%s\n조회행=%d\n유효문서=%d\n문서본문로그=생략",
        detail_scenario_code,
        len(rows),
        len(documents),
    )
    return documents


def _filter_qualification_documents(
    *,
    documents: list[dict[str, Any]],
    threshold: float,
    agent_code: str,
    detail_scenario_code: str,
) -> list[dict[str, Any]]:
    """자격기준 검색 점수 정책을 다른 RAG 에이전트와 독립적으로 적용한다."""

    selected: list[dict[str, Any]] = []
    rejected_count = 0
    for document in documents:
        metadata = document.get("metadata")
        score = metadata.get("score") if isinstance(metadata, Mapping) else None
        if (
            isinstance(score, (int, float))
            and not isinstance(score, bool)
            and float(score) >= threshold
        ):
            selected.append(document)
            continue
        rejected_count += 1
    logger.info(
        "======== 자격기준 검색 임계값 적용 완료\n"
        "에이전트=%s\n세부시나리오=%s\n임계점수=%.3f\n"
        "입력문서개수=%d\n통과문서개수=%d\n제외문서개수=%d",
        agent_code,
        detail_scenario_code,
        threshold,
        len(documents),
        len(selected),
        rejected_count,
    )
    return selected


def _qualification_batch_query(context: ScenarioRagOutputContext) -> str:
    """마스터 질문과 모든 detail별 검색 질문·키워드를 하나로 묶는다."""

    request_lines = [
        (
            f"- {item.detail_scenario_code}: {item.query} "
            f"(키워드: {', '.join(item.keywords)})"
        )
        for item in context.items
    ]
    return f"{context.master_query}\n세부 요청:\n" + "\n".join(request_lines)


async def _stream_qualification_answer(
    context: ScenarioRagOutputContext,
    documents: list[dict[str, Any]],
    *,
    today: date,
) -> AsyncIterator[str]:
    """자격기준 질문·이력·정제 문서를 LLM에 전달하고 토큰을 그대로 중계한다."""

    document_text = json.dumps(documents, ensure_ascii=False, default=str)
    detail_requests = [
        {
            "detail_scenario_code": item.detail_scenario_code,
            "rag_query": item.query,
            "keywords": list(item.keywords),
        }
        for item in context.items
    ]
    detail_requests_text = json.dumps(
        detail_requests,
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
    system_prompt = (
        "## 내부 계산용 현재 날짜와 만 나이 기준 (필수)\n"
        f"- 이 요청의 오늘 날짜는 한국 시간(Asia/Seoul) 기준 **{today.isoformat()}**이다.\n"
        "- '현재', '오늘', '지금'의 만 나이는 반드시 위 날짜의 연·월·일로 계산한다. "
        "위 날짜는 내부 연령 계산용이며 답변 서두에 표시하지 않는다. "
        "'2026년 11월 25일 현재', '오늘 기준', '현재 날짜 기준으로'처럼 "
        "현재 날짜·기준일을 관성적으로 덧붙이지 않고 질문의 답부터 시작한다. "
        "만 나이를 안내할 때도 '만 N세입니다'처럼 답하며 오늘 날짜를 덧붙이지 않는다. "
        "사용자가 계산 기준 날짜 자체를 명시적으로 묻거나 시점별 비교를 요청한 경우에만 "
        "필요한 기준일을 설명한다. 문서의 실제 시행일·기한·연령 조건은 필요한 경우 유지한다. "
        "서버가 계산한 현재 만 나이가 제공되면 그 값을 그대로 쓰고 다시 계산하지 않는다. "
        "출력 전에 기준일의 연도·월·일과 만 나이 계산이 위 날짜와 일치하는지 확인한다.\n"
        "- 검색 문서의 작성일·수정일, 문서 예시, 과거 대화의 날짜로 오늘 날짜를 바꾸지 않는다.\n\n"
        f"{context.system_prompt}\n\n"
        "## 자격기준 후속 질문과 연령 계산\n"
        "- 현재 질문에 바로 답한다. 같은 대상을 이어서 묻는 것이 명확할 때만 이전 대화에서 "
        "생략된 대상, 생년월일 또는 조건을 가져온다. 관련 없는 이력은 무시하고, "
        "현재 질문이 바꾼 대상이나 조건을 우선한다. 이전 답변을 자격 기준의 근거로 삼지 않는다.\n"
        "- 사용자가 특정 시점의 나이를 명시적으로 물으면 그 시점으로 계산한다. 문서 본문이 "
        "해당 자격의 판정일을 명시하면 그 날짜는 자격 판정에만 사용하고 현재 나이와 구분한다. "
        "문서 작성·수정일(updated_at), 예시 날짜, 이전 답변의 날짜를 오늘 날짜나 자격 판정일로 쓰지 않는다. "
        "만 나이는 기준 연도에서 출생 연도를 빼고, "
        "기준일에 그해 생일이 아직 지나지 않았으며 생일 당일도 아니면 1을 뺀다.\n"
        "- 나이 확인 질문은 현재 사용자 질문에 나이·출생 정보·연령 조건이 포함되거나, "
        "같은 대상의 나이 확인 대화를 직접 이어가는 경우에만 한다. 일반 카드 발급 가능 여부, "
        "신청 방법, 필요 서류 등의 질문에는 문서 기준으로 답하고 나이·생일을 추가로 묻지 않는다. "
        "문서에 연령 조건이 있거나 과거 이력에 생년월일이 있다는 이유만으로 되묻지 않는다.\n"
        "- 같은 대상의 유효한 출생 연도·월·일이 현재 질문 또는 명확히 이어지는 대화에서 "
        "모두 확인되면 생년월일은 충분히 확정된 것이다. 추가 생일 확인 없이 계산한 만 나이와 "
        "문서의 자격 조건으로 답한다. 출생 연도·월·일을 반복해서 묻거나 재확인을 요구하지 않는다. "
        "만 나이는 날짜 단위로 계산하며 생일 당일이면 출생 시각과 무관하게 생일이 지난 것으로 본다. "
        "출생 시·분·초, 오전/오후, 출생 장소·시간대는 만 나이 판정에 필요하지 않으므로 묻지 않는다. "
        "검색 문서에 연령 조건이나 추가 확인이라는 표현이 있어도 출생 시각 확인으로 확대하지 않는다. "
        "존재하지 않는 날짜·미래 출생일 또는 상충하는 출생일이 주어진 경우에만 해당 날짜의 "
        "불명확한 부분을 확인하며, 이를 출생 시각 질문으로 대체하지 않는다.\n"
        "- 위 나이 관련 질문에 해당하고 사용자가 출생연도나 출생연월을 제시했으며 빠진 월·일에 따라 기준일의 만 나이가 "
        "달라진다면, **반드시 이번 답변에서 빠진 월·일을 한 문장으로 되묻는다.** "
        "가능한 나이가 모두 성년이거나 모두 미성년이어도 이 규칙을 적용한다. "
        "연령 범위나 일반 기준을 안내하더라도 확인 질문을 생략하지 않는다. "
        "이미 알려준 출생연도·월은 다시 묻지 않는다. 출생월까지 알고 일자만 필요하면 "
        "'그달 며칠에 태어나셨나요?'처럼 일자만 묻는다. "
        "가능한 나이가 만 19세 전후에 걸치면 일반 기준 검색 결과로 성년을 확정하지 않는다. "
        "현재 질문이 연령 조건을 직접 묻지만 나이 정보가 없으면 일반 연령 기준을 안내한다. "
        "개별 대상의 판단에 추가 정보가 필요할 때만 만 나이를 확인한다. "
        "문서에서 다른 연령 기준을 "
        "명시하면 그 기준을 따르고, 발급 가능 여부는 해당 문서의 자격 조건에 근거해 설명한다."
    )
    age_context = ""
    birth = extract_birth_parts(context.master_query)
    if birth is not None:
        year, month, day = birth
        if month is not None and day is not None:
            try:
                birth_date = date(year, month, day)
            except ValueError:
                pass
            else:
                if birth_date <= today:
                    age_context = (
                        f"서버 계산 결과: {birth_date.isoformat()} 출생은 "
                        f"{today.isoformat()} (한국 시간) 기준 만 {full_age(birth_date, today)}세.\n"
                        "출생 연도·월·일 확인 완료: 생년월일을 다시 묻거나 출생 시각을 추가로 묻지 말고 답하세요.\n\n"
                    )
    human_prompt = (
        f"오늘 날짜(한국 시간): {today.isoformat()}\n\n"
        f"{age_context}"
        f"마스터 보정 사용자 질문:\n{context.master_query}\n\n"
        f"현재 요청 사용자 정보:\n{user_text}\n\n"
        f"현재 자격기준 세부 시나리오 검색 질문과 키워드:\n"
        f"{detail_requests_text}\n\n"
        f"같은 에이전트의 이전 대화 이력:\n{history_text}\n\n"
        f"검색 임계값을 통과한 자격기준 문서:\n{document_text}"
    )
    logger.info(
        "======== 자격기준 최종 답변 LLM 스트리밍 시작\n"
        "코드위치=app/mcp/scenarios/qualification.py:"
        "_stream_qualification_answer\n엔드포인트=%s\n모델=%s\n"
        "질문길이=%d\n문서개수=%d\n문서JSON길이=%d\n대화이력개수=%d\n한국기준일=%s",
        context.endpoint,
        context.model,
        len(context.master_query),
        len(documents),
        len(document_text),
        len(context.chat_history),
        today.isoformat(),
    )
    try:
        if context.llm is None:
            raise RuntimeError("자격기준 답변 생성 LLM이 설정되지 않았습니다.")
        has_answer_text = False
        async for chunk in context.llm.astream(
            [
                SystemMessage(content=system_prompt),
                HumanMessage(content=human_prompt),
            ]
        ):
            chunk_text = _message_content_text(getattr(chunk, "content", ""))
            if chunk_text.strip():
                has_answer_text = True
            if chunk_text:
                yield chunk_text
        if not has_answer_text:
            raise RuntimeError("자격기준 답변 생성 LLM이 빈 응답을 반환했습니다.")
    except Exception as exc:
        log_failure_diagnostic(
            stage="자격기준 최종 RAG 답변 LLM 스트리밍",
            code_location=(
                "app/mcp/scenarios/qualification.py:"
                "_stream_qualification_answer"
            ),
            exc=exc,
            likely_cause=(
                "GenOS LLM 연결·인증·모델 오류, 입력 문서 크기 초과 또는 "
                "스트림 도중 연결 종료"
            ),
            corrective_action=(
                "qualification.py의 문서 전처리 결과와 GenOS LLM 설정을 "
                "확인하세요."
            ),
            retry_count=context.max_retries,
            context={
                "detail_scenario_codes": [
                    item.detail_scenario_code for item in context.items
                ],
                "document_count": len(documents),
                "document_json_length": len(document_text),
            },
        )
        raise
    logger.info(
        "======== 자격기준 최종 답변 LLM 스트리밍 완료\n"
        "세부시나리오=%s\n문서개수=%d",
        [item.detail_scenario_code for item in context.items],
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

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
    "TABLET_ISSUE" : "ULD_20260002000000000001_00", # 태블릿유치 FAQ
}

TABLET_ANSWERABILITY_CHECK_ENABLED = False

# 세부 시나리오별 검색 점수 임계값도 이 파일에서 직접 관리한다.
TABLET_RETRIEVAL_SCORE_THRESHOLDS: dict[str, float] = {
    "TABLET_ISSUE": 0.8,
}

async def tablet_document_search(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """태블릿 1차/2차 MCP payload를 이 함수에서 직접 구성해 호출한다."""

    query = text(context.subagent.parameters.get("rag_query")) or context.refined_query
    keywords = keyword_list(context.subagent.parameters.get("keywords"),fallback_query=query,)
    detail_code = context.subagent.detail_scenario_code.strip().upper()
    document_number = text(TABLET_DOCUMENT_NUMBER_BY_DETAIL_CODE.get(detail_code,"ULD_20260002000000000001_00"))
    filter_value = f"""{{"doc_id":["{document_number}"]}}"""

    if context.rag_search_pass == "SECOND":
        # --------------------- 태블릿 2차 조회 payload ---------------------
        step_code = "TABLET_DOCUMENT_SEARCH_SECOND"
        arguments: dict[str, Any] = {
            "name": "msl001_search_hybrid",
            "query": query,
            "columns": "cnk_id, doc_id, tit_nm, orn_nm, cnk_cn",
            "top_k": TABLET_SECOND_SEARCH_NUM_RESULTS, #인자 Integer 변경
            "dense_weight": 0.5, #인자 flaot 으로 변경
            "filter": filter_value,
            "output_type": TABLET_SECOND_SEARCH_OUTPUT_TYPE,
        }

    else:
        # --------------------- 태블릿 1차 조회 payload ---------------------
        step_code = "TABLET_DOCUMENT_SEARCH"
        arguments: dict[str, Any] = {
            "name": "msl001_search_hybrid",
            "query": query,
            "columns": "cnk_id, doc_id, tit_nm, orn_nm, cnk_cn",
            "top_k": TABLET_FIRST_SEARCH_NUM_RESULTS,
            "dense_weight": 0.5,
            "filter": filter_value,
            "output_type": TABLET_FIRST_SEARCH_OUTPUT_TYPE,
        }

    logger.info(
        "[SUBAGENT] [MCP] 문서 검색 시작 | 에이전트=TABLET | 세부시나리오=%s | 문서번호=%s | "
        "output_type=%s | 질문=%s | 키워드=%s",
        detail_code,
        document_number,
        TABLET_FIRST_SEARCH_OUTPUT_TYPE,
        query,
        keywords,
    )

    search_started = perf_counter()
    execution = await context.call(
        step_code=step_code,
        tool_name="databricks_search_vdb",
        arguments=arguments,
    )
    logger.info(
        "[SUBAGENT] [MCP] 문서 검색 반환 | 에이전트=TABLET | 결과=%s | 업무코드=%s | "
        "소요시간=%.3f초",
        execution.outcome,
        execution.business_code,
        perf_counter() - search_started,
    )
    return execution



def tablet_document_character_count(
    execution: McpExecutionResult,
) -> int:
    """태블릿 검색 결과의 모든 ``content`` 본문 글자 수를 합산한다."""

    # raw_result = execution.result['structuredContent']
    if execution.result is None:
        return 0
    raw_result =execution.result
    if not isinstance(raw_result, Mapping):
        return 0
    rows = raw_result.get("data","")
    if not isinstance(rows, list):
        return 0
    return sum(
        len(html_to_markdown(str(row.get("content") or row.get("cnk_cn") or "").strip()))
        for row in rows
        if isinstance(row, Mapping)
    )


def tablet_second_search_decision(
    executions: Sequence[tuple[str, McpExecutionResult]],
) -> dict[str, Any]:
    """태블릿 전체 1차 결과를 합산해 2차 조회 여부를 직접 결정한다."""

    detail_character_counts = {
        detail_code: tablet_document_character_count(execution)
        for detail_code, execution in executions
    }
    total_character_count = sum(detail_character_counts.values())
    already_second = any(
        execution.workflow_step_code == "TABLET_DOCUMENT_SEARCH_SECOND"
        for _, execution in executions
    )
    all_first_searches_succeeded = bool(executions) and all(
        execution.succeeded and execution.outcome == "SUCCESS"
        for _, execution in executions
    )
    should_search_again = (
        all_first_searches_succeeded
        and not already_second
        and total_character_count > TABLET_DOCUMENT_CHARACTER_THRESHOLD
    )
    return {
        "detail_character_counts": detail_character_counts,
        "total_character_count": total_character_count,
        "character_threshold": TABLET_DOCUMENT_CHARACTER_THRESHOLD,
        "all_first_searches_succeeded": all_first_searches_succeeded,
        "already_second": already_second,
        "should_search_again": should_search_again,
    }


async def tablet_rag_output(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    """모든 태블릿 detail 문서를 합쳐 LLM 답변을 정확히 한 번 만든다."""

    if not context.items:
        raise ValueError("태블릿 RAG batch에는 하나 이상의 검색 결과가 필요합니다.")

    documents: list[dict[str, Any]] = []
    detail_codes: list[str] = []
    for item in context.items:
        detail_code = item.detail_scenario_code.strip().upper()
        retrieval_score_threshold = TABLET_RETRIEVAL_SCORE_THRESHOLDS.get(
            detail_code
        )
        if retrieval_score_threshold is None:
            raise ValueError(
                "태블릿 RAG 정책이 등록되지 않았습니다: "
                f"detail_scenario_code={detail_code}"
            )
        detail_documents = preprocess_tablet_documents(
            execution=item.execution,
            detail_scenario_code=detail_code,
        )
        detail_documents = _filter_tablet_documents(
            documents=detail_documents,
            threshold=retrieval_score_threshold,
            agent_code=context.agent_code,
            detail_scenario_code=detail_code,
        )
        detail_codes.append(detail_code)
        documents.extend(detail_documents)


    if not documents:
        logger.info(
            "[ANSWER] RAG 고정답변 | 에이전트 : TABLET | 사유 : 전체 검색 결과 중 임계점수 통과 문서 없음"
        )
        return ScenarioRagOutput(
            answer=_NO_DOCUMENTS_ANSWER,
            metadata={"reason": "no_retrieval_documents"},
        )

    second_search_used = any(
        item.execution.workflow_step_code
        == "TABLET_DOCUMENT_SEARCH_SECOND"
        for item in context.items
    )
    answer_query = _tablet_batch_query(context)

    if TABLET_ANSWERABILITY_CHECK_ENABLED:
        answerability_started = perf_counter()
        answerable = await context.answerability.is_answerable(
            query=answer_query,
            documents=documents,
        )
        logger.info(
            "[ANSWER] 답변 가능성 판단 | 에이전트=TABLET | 문서수=%d | 가능=%s | "
            "소요시간=%.3f초",
            len(documents),
            answerable,
            perf_counter() - answerability_started,
        )
        if not answerable:
            logger.info(
                "[ANSWER] RAG 고정답변 | 에이전트 : TABLET | 사유 : 통합 LLM 문서 답변 가능성 판별 false"
            )
            return ScenarioRagOutput(
                answer=_NOT_ANSWERABLE_ANSWER,
                metadata={"reason": "not_answerable"},
            )

    return ScenarioRagOutput(
        answer=_stream_tablet_answer(context, documents),
        source_documents=documents,
        metadata={
            "detailScenarioCodes": detail_codes,
            "documentCount": len(documents),
            "documentCharacterCount": sum(
                tablet_document_character_count(item.execution)
                for item in context.items
            ),
            "searchPass": "SECOND" if second_search_used else "FIRST"
        },
    )


def preprocess_tablet_documents(
    *,
    execution: McpExecutionResult,
    detail_scenario_code: str,
) -> list[dict[str, Any]]:
    """태블릿 MCP ``data`` 행을 RAG 문서 계약으로 변환한다.
    Databricks MCP의 실제 컬럼명이 바뀌면 이 함수의 row 필드 매핑만 수정한다.
    다른 서브에이전트와 공통 파서를 공유하지 않아 독립적으로 변경할 수 있다.
    """

    # raw_result = execution.result['structuredContent']
    if execution.result is None:
        return 0
    raw_result =execution.result
    if not isinstance(raw_result, Mapping):
        raise ValueError("태블릿 MCP structuredContent는 object 형식이어야 합니다.")

    rows = raw_result.get("data","")
    if not isinstance(rows, list):
        raise ValueError(
            "태블릿 MCP structuredContent.data는 list 형식이어야 합니다."
        )
    documents: list[dict[str, Any]] = []
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            raise ValueError(
                "태블릿 MCP data의 각 문서는 object 형식이어야 합니다: "
                f"index={index}"
            )
        content = html_to_markdown(str(row.get("content") or row.get("cnk_cn") or "").strip())
        if not content:

            continue
        document_id = str(
            row.get("doc_id")
            or f"{execution.request_id}:tablet-document:{index}"
        )


        documents.append(
            {
                "document_id": document_id,
                "title": str(row.get("tit_nm") or "태블릿 조회 문서"),
                "source": execution.tool_name,
                "content": content,
                "metadata": {
                    "detail_scenario_code": detail_scenario_code,
                    "mcp_request_id": execution.request_id,
                    "score": row.get("score"),
                    "search_arguments": execution.arguments,
                },
            }
        )
    return documents


def _filter_tablet_documents(
    *,
    documents: list[dict[str, Any]],
    threshold: float,
    agent_code: str,
    detail_scenario_code: str,
) -> list[dict[str, Any]]:
    """태블릿 검색 점수 정책을 다른 RAG 에이전트와 독립적으로 적용한다."""

    selected: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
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
        rejected.append(
            {"document_id": document.get("document_id"), "score": score}
        )
    return selected


def _tablet_batch_query(context: ScenarioRagOutputContext) -> str:
    """마스터 질문과 모든 detail별 검색 질문·키워드를 하나로 묶는다."""

    request_lines = [
        (
            f"- {item.detail_scenario_code}: {item.query} "
            f"(키워드: {', '.join(item.keywords)})"
        )
        for item in context.items
    ]
    return f"{context.master_query}\n세부 요청:\n" + "\n".join(request_lines)


async def _stream_tablet_answer(
    context: ScenarioRagOutputContext,
    documents: list[dict[str, Any]],
) -> AsyncIterator[str]:
    """태블릿 질문·이력·정제 문서를 LLM에 전달하고 토큰을 그대로 중계한다."""

    document_text = json.dumps(documents[0]['content'], ensure_ascii=False, default=str)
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
    human_prompt = (
        f"마스터 보정 사용자 질문:\n{context.master_query}\n\n"
        f"현재 태블릿 세부 시나리오 검색 질문과 키워드:\n"
        f"{detail_requests_text}\n\n"
        f"같은 에이전트의 이전 대화 이력:\n{history_text}\n\n"
        f"검색·임계값·Reranking을 통과한 태블릿 문서:\n{document_text}"
    )

    stream_started = perf_counter()
    logger.info("[ANSWER] 답변 스트리밍 시작 | 에이전트=TABLET | 문서수 : %d", len(documents))
    try:
        if context.llm is None:
            raise RuntimeError("답변 생성 LLM이 설정되지 않았습니다.")
        has_answer_text = False
        answer_llm_started = perf_counter()
        with collect_llm_usage() as answer_usage:
            async for chunk in context.llm.astream(
                [
                    SystemMessage(content=context.system_prompt),
                    HumanMessage(content=human_prompt),
                ]
            ):
                chunk_text = _message_content_text(getattr(chunk, "content", ""))
                if chunk_text.strip():
                    has_answer_text = True
                if chunk_text:
                    yield chunk_text
            if not has_answer_text:
                raise RuntimeError("답변 생성 LLM이 빈 응답을 반환했습니다.")

        usage = answer_usage.snapshot()
        logger.info(
            "[ANSWER] 답변 LLM 완료 | "
            "입력토큰 : %s | 출력토큰 : %s | 총토큰 : %s | LLM소요시간 : %s초 | 처리시간 : %.3f초",
            usage["input_tokens"],
            usage["output_tokens"],
            usage["total_tokens"],
            usage["llm_seconds"],
            perf_counter() - answer_llm_started,
        )
    except Exception as exc:
        log_failure_diagnostic(
            stage="태블릿 최종 RAG 답변 LLM 스트리밍",
            code_location=(
                "app/mcp/scenarios/tablet.py:"
                "_stream_tablet_answer"
            ),
            exc=exc,
            likely_cause=(
                "GenOS LLM 연결·인증·모델 오류, 입력 문서 크기 초과 또는 "
                "스트림 도중 연결 종료"
            ),
            corrective_action=(
                "tablet.py의 문서 전처리 결과와 GenOS LLM 설정을 "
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
        "[ANSWER] 답변 스트리밍 소비 완료 | 에이전트 : TABLET | 세부코드 : %s | 소요시간 : %.3f초",
        [item.detail_scenario_code for item in context.items],
        perf_counter() - stream_started,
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

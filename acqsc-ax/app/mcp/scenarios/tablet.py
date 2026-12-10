"""TABLET 세부 시나리오의 MCP 입력부터 최종 RAG 답변까지 담당한다.

TABLET에서 문서를 검색하는 세부 시나리오는 ``TABLET_ISSUE`` 하나다. 나머지
``GREETING_MESSAGE_CONFIRMATION``, ``PASSWORD_CHANGE``, ``PASSWORD_RESET``은
MCP를 호출하지 않고 ``app/subagents/fixed_responses.py``의 고정 답변으로
종료하므로 이 파일에 handler가 없다.

검색은 chunk가 아니라 doc 단위로 동작해 문서 전체 본문을 한 건으로 돌려준다.
그래서 2차 검색, 검색 점수 임계값, Reranking을 사용하지 않는다. 문서번호,
도구명, 임계값 같은 TABLET 커스터마이징 값은 모두 이 파일 상단에서 관리한다.
다른 서브에이전트의 RAG 정책과 섞지 않는다.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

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


TABLET_RAG_DETAIL_CODE = "TABLET_ISSUE"

_NO_DOCUMENTS_ANSWER = get_rag_fixed_response("TABLET", "NO_DOCUMENTS")
_NOT_ANSWERABLE_ANSWER = get_rag_fixed_response("TABLET", "NOT_ANSWERABLE")


# ---------------------------------------------------------------------------
# TABLET 문서 검색 MCP 커스터마이징 지점
# ---------------------------------------------------------------------------
# context.call에 전달하는 실제 MCP 도구명이다.
TABLET_SEARCH_TOOL_NAME = "databricks_search_vdb"

# arguments 본문은 내부망 qualification.py와 동일한 키/형식을 사용한다.
# columns에는 cnk_cn을 요청하지만 응답 본문은 content 키로 돌아온다.
# query/name/columns/top_k/dense_weight/filter/output_type 일곱 개만 사용하며
# top_k는 문자열, columns는 콤마로 구분한 단일 문자열이다.
TABLET_SEARCH_NAME = "msl001_search_hybrid"
TABLET_SEARCH_COLUMNS = "cnk_id, doc_id, tit_nm, orn_nm, cnk_cn"
TABLET_SEARCH_DENSE_WEIGHT = "0.5"

# output_type=doc은 chunk가 아니라 문서 전체 본문을 돌려준다. 그래서 조회
# 건수는 문서 한 건으로 고정이며 top_k를 올려도 더 가져올 내용이 없다.
TABLET_SEARCH_OUTPUT_TYPE = "doc"
TABLET_SEARCH_TOP_K = 1

# 태블릿유치 FAQ_260826_모집인.xlsx
TABLET_FAQ_DOCUMENT_ID = "ULD_20260002000000000001_00"

TABLET_DOCUMENT_SEARCH_STEP_CODE = "TABLET_DOCUMENT_SEARCH"

# 문서만으로 답할 수 없으면 고정답변을 내보낼지 결정한다.
TABLET_ANSWERABILITY_CHECK_ENABLED = True


def tablet_document_filter() -> str:
    """태블릿 FAQ 문서 한 건으로 검색 범위를 제한하는 filter 문자열.

    내부망 검색은 ``blsm_doc_id``가 아니라 ``doc_id``로 필터링한다. 이 값에는
    실제로 역슬래시가 없다. raw HTTP JSON의 ``\\"`` 표기는 문자열 내부 따옴표를
    나타내기 위한 JSON 표기일 뿐이다.
    """

    return f'{{"doc_id":["{TABLET_FAQ_DOCUMENT_ID}"]}}'


async def tablet_document_search(
    context: ScenarioMcpHandlerContext,
) -> McpExecutionResult:
    """태블릿 FAQ 문서 전체를 가져오는 MCP payload를 직접 구성해 호출한다.

    doc 단위 검색이므로 한 번 호출로 FAQ 문서 전체가 돌아온다. 조회 차수를
    나누지 않는다.
    """

    detail_code = context.subagent.detail_scenario_code.strip().upper()
    if detail_code != TABLET_RAG_DETAIL_CODE:
        raise ValueError(
            "TABLET RAG handler에 등록되지 않은 세부 시나리오입니다: "
            f"detail_scenario_code={detail_code}, "
            "수정위치=app/mcp/scenarios/tablet.py:TABLET_RAG_DETAIL_CODE"
        )

    query = (
        text(context.subagent.parameters.get("rag_query"))
        or context.refined_query
    )
    arguments: dict[str, Any] = {
        "name": TABLET_SEARCH_NAME,
        "query": query,
        "columns": TABLET_SEARCH_COLUMNS,
        "top_k": text(TABLET_SEARCH_TOP_K),
        "dense_weight": TABLET_SEARCH_DENSE_WEIGHT,
        "filter": tablet_document_filter(),
        "output_type": TABLET_SEARCH_OUTPUT_TYPE,
    }
    logger.info(
        "======== 태블릿 FAQ 검색 실행\n"
        "세부시나리오=%s\nMCP도구=%s\n검색명=%s\n문서번호=%s\n"
        "output_type=%s\n조회건수=%d\n검색질문길이=%d\nMCP인자키=%s\n"
        "filter와 arguments 본문로그=생략",
        detail_code,
        TABLET_SEARCH_TOOL_NAME,
        TABLET_SEARCH_NAME,
        TABLET_FAQ_DOCUMENT_ID,
        TABLET_SEARCH_OUTPUT_TYPE,
        TABLET_SEARCH_TOP_K,
        len(query),
        sorted(arguments),
    )
    return await context.call(
        step_code=TABLET_DOCUMENT_SEARCH_STEP_CODE,
        tool_name=TABLET_SEARCH_TOOL_NAME,
        arguments=arguments,
    )


# ---------------------------------------------------------------------------
# 검색 결과 전처리와 최종 답변
# ---------------------------------------------------------------------------
def _chunk_content(row: Mapping[str, Any]) -> str:
    """검색 결과 한 건에서 문서 본문을 꺼낸다.

    arguments의 ``columns``에는 ``cnk_cn``을 요청하지만 실제 응답은 본문을
    ``content`` 키로 돌려준다. QUALIFICATION과 RP도 ``content``를 읽는다.
    망별 응답 차이를 흡수하도록 나머지 두 키를 fallback으로 둔다.
    """

    return text(
        row.get("content") or row.get("cnk_cn") or row.get("cnk_nm")
    )


def preprocess_tablet_documents(
    execution: McpExecutionResult,
) -> list[dict[str, Any]]:
    """태블릿 MCP ``data`` 행을 RAG 문서 계약으로 변환한다.

    ``execution.result``는 이미 structuredContent 본문이므로 ``structuredContent``
    키를 한 번 더 벗기지 않는다. 결과가 없으면 오류로 보지 않고 빈 목록을
    돌려주며, 최종 답변은 문서 없음 고정답변으로 이어진다.

    내부망 검색 컬럼은 ``cnk_id, doc_id, tit_nm, orn_nm, cnk_cn``이다. 실제
    컬럼명이 바뀌면 이 함수의 필드 매핑만 수정한다.
    """

    if execution.result is None:
        logger.info(
            "======== 태블릿 검색 결과 없음\nMCP추적ID=%s\n처리=빈 문서 목록",
            execution.request_id,
        )
        return []
    raw_result = execution.result
    if not isinstance(raw_result, Mapping):
        raise ValueError("태블릿 MCP structuredContent는 object 형식이어야 합니다.")
    rows = raw_result.get("data")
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
        content = _chunk_content(row)
        if not content:
            logger.info(
                "======== 태블릿 검색 문서 제외\n순번=%d\n사유=본문 없음",
                index,
            )
            continue
        documents.append(
            {
                "document_id": text(row.get("cnk_id"))
                or f"{execution.request_id}:tablet-document:{index}",
                "title": text(row.get("tit_nm")) or "태블릿유치 FAQ 문서",
                "source": execution.tool_name,
                "content": content,
                "metadata": {
                    "detail_scenario_code": TABLET_RAG_DETAIL_CODE,
                    "mcp_request_id": execution.request_id,
                    "doc_id": row.get("doc_id"),
                    "source_uri": row.get("orn_nm"),
                    "search_arguments": execution.arguments,
                },
            }
        )

    logger.info(
        "======== 태블릿 MCP 검색 결과 전처리 완료\n"
        "조회행=%d\n유효문서=%d\n본문총글자수=%d\n문서본문로그=생략",
        len(rows),
        len(documents),
        sum(len(document["content"]) for document in documents),
    )
    return documents


def _tablet_batch_query(context: ScenarioRagOutputContext) -> str:
    """마스터 질문과 detail별 검색 질문·키워드를 하나로 묶는다."""

    request_lines = [
        (
            f"- {item.detail_scenario_code}: {item.query} "
            f"(키워드: {', '.join(item.keywords)})"
        )
        for item in context.items
    ]
    return f"{context.master_query}\n세부 요청:\n" + "\n".join(request_lines)


async def tablet_document_rag_output(
    context: ScenarioRagOutputContext,
) -> ScenarioRagOutput:
    """태블릿 FAQ 검색 결과로 최종 답변을 정확히 한 번 만든다.

    doc 단위 검색으로 문서가 이미 한 건으로 확정되므로 검색 점수 임계값과
    Reranking을 적용하지 않는다.
    """

    if not context.items:
        raise ValueError("태블릿 RAG batch에는 하나 이상의 검색 결과가 필요합니다.")
    invalid_detail_codes = [
        item.detail_scenario_code
        for item in context.items
        if item.detail_scenario_code.strip().upper() != TABLET_RAG_DETAIL_CODE
    ]
    if invalid_detail_codes:
        raise ValueError(
            "TABLET RAG output handler에 등록되지 않은 세부 시나리오가 "
            f"전달되었습니다: detail_scenario_codes={invalid_detail_codes}"
        )

    documents: list[dict[str, Any]] = []
    for item in context.items:
        documents.extend(preprocess_tablet_documents(item.execution))

    if not documents:
        logger.info(
            "======== 태블릿 RAG 고정답변 선택\n사유=본문 있는 문서 없음",
        )
        return ScenarioRagOutput(
            answer=_NO_DOCUMENTS_ANSWER,
            metadata={"reason": "no_retrieval_documents"},
        )

    batch_query = _tablet_batch_query(context)
    if TABLET_ANSWERABILITY_CHECK_ENABLED:
        answerable = await context.answerability.is_answerable(
            query=batch_query,
            documents=documents,
        )
        if not answerable:
            logger.info(
                "======== 태블릿 RAG 고정답변 선택\n"
                "사유=통합 LLM 문서 답변 가능성 판별 false",
            )
            return ScenarioRagOutput(
                answer=_NOT_ANSWERABLE_ANSWER,
                metadata={"reason": "not_answerable"},
            )

    logger.info(
        "======== 태블릿 통합 RAG output 준비 완료\n"
        "최종문서개수=%d\n통합질문길이=%d",
        len(documents),
        len(batch_query),
    )
    return ScenarioRagOutput(
        answer=_stream_tablet_answer(context, documents),
        source_documents=documents,
        metadata={
            "detailScenarioCode": TABLET_RAG_DETAIL_CODE,
            "documentId": TABLET_FAQ_DOCUMENT_ID,
            "documentCount": len(documents),
        },
    )


async def _stream_tablet_answer(
    context: ScenarioRagOutputContext,
    documents: list[dict[str, Any]],
) -> AsyncIterator[str]:
    """태블릿 질문·이력·문서를 LLM에 전달하고 토큰을 그대로 중계한다."""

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
    human_prompt = (
        f"마스터 보정 사용자 질문:\n{context.master_query}\n\n"
        f"현재 요청 사용자 정보:\n{user_text}\n\n"
        f"현재 태블릿 세부 시나리오 검색 질문과 키워드:\n"
        f"{detail_requests_text}\n\n"
        f"같은 에이전트의 이전 대화 이력:\n{history_text}\n\n"
        f"태블릿유치 FAQ 문서:\n{document_text}"
    )
    if context.llm is None:
        fallback = (
            "테스트 RAG 답변입니다. 조회된 태블릿 FAQ 문서를 기반으로 안내합니다. "
            f"참고 문서: {document_text}"
        )
        for chunk in split_text(fallback):
            yield chunk
        return

    logger.info(
        "======== 태블릿 최종 답변 LLM 스트리밍 시작\n"
        "코드위치=app/mcp/scenarios/tablet.py:_stream_tablet_answer\n"
        "엔드포인트=%s\n모델=%s\n질문길이=%d\n문서개수=%d\n"
        "문서JSON길이=%d\n대화이력개수=%d",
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
                SystemMessage(content=context.system_prompt),
                HumanMessage(content=human_prompt),
            ]
        ):
            chunk_text = _message_content_text(getattr(chunk, "content", ""))
            if chunk_text:
                yield chunk_text
    except Exception as exc:
        log_failure_diagnostic(
            stage="태블릿 최종 RAG 답변 LLM 스트리밍",
            code_location="app/mcp/scenarios/tablet.py:_stream_tablet_answer",
            exc=exc,
            likely_cause=(
                "GenOS LLM 연결·인증·모델 오류, 입력 문서 크기 초과 또는 "
                "스트림 도중 연결 종료"
            ),
            corrective_action=(
                "tablet.py의 문서 전처리 결과와 GenOS LLM 설정을 확인하세요."
            ),
            retry_count=context.max_retries,
            context={
                "document_count": len(documents),
                "document_json_length": len(document_text),
            },
        )
        raise
    logger.info(
        "======== 태블릿 최종 답변 LLM 스트리밍 완료\n문서개수=%d",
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

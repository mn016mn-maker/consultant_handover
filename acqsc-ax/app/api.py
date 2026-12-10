"""FastAPI 엔드포인트와 애플리케이션 의존성을 구성하는 모듈."""

import asyncio
from copy import deepcopy
import hashlib
import json
import os
import re
from contextlib import aclosing, asynccontextmanager
from dataclasses import replace
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler
from starlette.exceptions import HTTPException as StarletteHTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import (
    HTMLResponse,
    JSONResponse,
    StreamingResponse,
)

from app.answers import AnswerService, create_answer_service
from app.classifier import IntentClassifier, create_classifier
from app.tester_debug import capture_tester_logs, capture_tester_error_logs
from app.config import Settings
from app.trace_headers import TraceHeadersMiddleware, create_model_http_client
from app.error_responses import build_safe_error_answer
from app.error_mail import (
    ErrorMailFastAPI, bootstrap_error_mailer, collect_error_mail,
    startup_error_mail, update_error_mail_context,
)
from app.employee_context import enrich_user_context
from app.graph import AGENT_DISPLAY_NAMES, MasterIntentGraph, MasterResult
from app.guardrail import (
    GuardrailClient,
    DisabledGuardrailClient,
    GuardrailContext,
    GuardrailDecision,
    GuardrailUnavailableError,
    create_guardrail_client,
)
from app.history import ChatHistoryStore, create_history_store
from app.hitl_store import (
    HitlStateNotFoundError,
    HitlStateStore,
    create_hitl_state_store,
)
from app.langfuse_query import create_langfuse_query_router
from app.models import StreamingChatRequest, StreamingUser
from app.mcp.client import McpToolExecutor, create_mcp_tool_executor
from app.mcp.scenarios import product_guide
from app.observability import (
    summarize_mcp_execution,
    configure_langfuse,
    configure_logging,
    developer_trace_context,
    error_code_for_exception,
    emit_developer_trace,
    finish_langfuse_trace,
    flush_langfuse,
    langfuse_request_trace,
    langfuse_status,
    log_context,
    log_failure_diagnostic,
    logger,
    record_langfuse_checkpoint,
    record_langfuse_error,
    capture_langfuse_error,
    bind_langfuse_error_context,
    LangfuseErrorMiddleware,
    timed,
)
from app.prompt_loader import PromptBundleLoader
from app.recommended_questions import (
    RecommendedQuestionRegistry,
    create_recommended_question_registry,
)
from app.subagents.router import SubagentRouter, create_subagent_router
from app.streaming import buffer_guardrail_segments, build_action_event, encode_sse, split_text


SAFE_INPUT_FALLBACK_MESSAGE = (
    "요청 입력 형식을 확인하지 못했습니다. 필수 입력값과 JSON 형식을 확인한 후 "
    "다시 질문해 주세요."
)
SAFE_PROCESSING_FALLBACK_MESSAGE = (
    "현재 요청을 처리하는 중 일시적인 문제가 발생했습니다. 잠시 후 같은 질문을 "
    "다시 입력해 주세요."
)
SAFE_HITL_FALLBACK_MESSAGE = (
    "이전 추가 입력 상태를 이어갈 수 없습니다. 처음 질문부터 다시 시작해 주세요."
)
SAFE_GUARDRAIL_BLOCK_MESSAGE = (
    "요청하신 내용은 보안 정책에 따라 답변을 제공할 수 없습니다."
)


SAFE_GUARDRAIL_ERROR_MESSAGE = (
    "보안 검사 서비스 오류로 요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요."
)


def _processing_failure_message(exc: BaseException) -> str:
    """Redis 등에서 래핑한 경우에도 정책 BLOCK과 검사 장애를 구분한다."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        if isinstance(current, GuardrailUnavailableError):
            return SAFE_GUARDRAIL_ERROR_MESSAGE
        current = current.__cause__ or current.__context__
    return SAFE_PROCESSING_FALLBACK_MESSAGE


def _original_text_if_guardrail_allowed(
    text: str,
    decision: GuardrailDecision,
) -> str | None:
    """일반 입출력은 판정만 사용하고 PASS/MASK이면 검사 전 원문을 유지한다."""

    return text if decision.allowed else None


async def _safe_error_fallback(
    message: str,
    *,
    guardrail_client: GuardrailClient,
    context: GuardrailContext,
) -> str:
    """오류 답변 가드레일까지 실패해도 마지막 고정문구를 보장한다."""

    try:
        guarded = await _guard_output_text(
            message,
            guardrail_client=guardrail_client,
            context=context,
        )
        if guarded is not None:
            return guarded
        return await _guard_block_message(
            guardrail_client=guardrail_client,
            context=context,
        )
    except GuardrailUnavailableError as exc:
        collect_error_mail(category="가드레일", subject="오류 안내문 검사 실패",
                           exc=exc, stage="answer.error_message.guardrail")
        capture_langfuse_error(exc, stage='app.api._safe_error_fallback')
        return SAFE_GUARDRAIL_ERROR_MESSAGE
    except Exception as exc:
        capture_langfuse_error(exc, stage='app.api._safe_error_fallback')
        logger.warning(
            "!!!!!!!! 오류 고정답변 가드레일 실패 | 오류유형=%s | "
            "최종고정문구반환=예",
            type(exc).__name__,
        )
        return str(message).strip() or SAFE_PROCESSING_FALLBACK_MESSAGE


def _mcp_result_data_count(execution: Any) -> int:
    """MCP 원문을 로그에 남기지 않고 대표 data 항목 개수만 계산한다."""

    for source in (
        getattr(execution, "formatted_result", None),
        getattr(execution, "result", None),
    ):
        if not isinstance(source, dict):
            continue
        data = source.get("data")
        if isinstance(data, (list, tuple, dict)):
            return len(data)
        for key in ("rows", "items", "records", "gridRows"):
            rows = source.get(key)
            if isinstance(rows, (list, tuple, dict)):
                return len(rows)
    return 0


def _langfuse_business_metadata(
    *,
    original_question: str,
    result: MasterResult | None,
    answer: str,
    source_documents: list[dict[str, Any]],
    stage_timings: list[dict[str, Any]],
) -> dict[str, Any]:
    """요청 단위로 조회하기 쉬운 Langfuse 업무 metadata를 구성한다."""

    agent_code = (
        result.classification.agent_code
        if result is not None
        else None
    )
    matches = (
        result.subagent.matches
        if result is not None and result.subagent is not None
        else []
    )
    executions = (
        result.mcp_workflow_results or result.mcp_results or []
        if result is not None
        else []
    )
    document_ids: list[str] = []
    for document in source_documents:
        if not isinstance(document, dict):
            continue
        metadata = document.get("metadata")
        candidates = (
            document.get("document_id"),
            document.get("documentId"),
            document.get("id"),
            metadata.get("document_id") if isinstance(metadata, dict) else None,
            metadata.get("documentId") if isinstance(metadata, dict) else None,
        )
        document_id = next(
            (str(value).strip() for value in candidates if str(value or "").strip()),
            "",
        )
        if document_id and document_id not in document_ids:
            document_ids.append(document_id)

    return {
        "originalQuestion": original_question,
        "refinedQuestion": (
            result.classification.refined_query if result is not None else ""
        ),
        "subagent": {
            "code": agent_code,
            "name": AGENT_DISPLAY_NAMES.get(agent_code or "", ""),
        },
        "scenarios": [
            {
                "scenarioCode": match.scenario_code,
                "scenarioName": match.scenario_name,
                "detailScenarioCode": match.detail_scenario_code,
                "detailScenarioName": match.detail_scenario_name,
            }
            for match in matches
        ],
        "mcpToolsAndPayloads": [
            {
                "toolName": execution.tool_name,
                "requestPayload": summarize_mcp_execution(execution)["arguments"],
            }
            for execution in executions
        ],
        "ragDocumentIds": document_ids,
        "finalAnswer": answer,
        "stageTimings": list(stage_timings),
        "monitoring": {
            "schemaVersion": 2,
            "mcpPayloadPolicy": "summary_only",
            "classification": result.classification if result is not None else None,
            "scenarios": matches,
            "mcpExecutions": [summarize_mcp_execution(execution) for execution in executions],
            "sourceDocumentCount": len(source_documents),
        },
    }


async def _guard_langfuse_business_metadata(
    metadata: dict[str, Any],
    *,
    guardrail_client: GuardrailClient,
    context: GuardrailContext,
) -> dict[str, Any]:
    """이전 호출부 호환용: Langfuse 저장에는 가드레일을 적용하지 않는다."""
    return dict(metadata)



def _recommended_questions_for_result(
    result: MasterResult,
    registry: RecommendedQuestionRegistry,
) -> list[dict[str, Any]]:
    """정상 결과에 해당하는 manifest 추천질문을 반환한다."""

    if result.status == "PASS":
        return registry.for_subagent(result.subagent)
    return []


@startup_error_mail
@timed("FastAPI 애플리케이션 초기화")
def create_app(
    *,
    settings: Settings | None = None,
    classifier: IntentClassifier | None = None,
    history_store: ChatHistoryStore | None = None,
    hitl_store: HitlStateStore | None = None,
    subagent_router: SubagentRouter | None = None,
    mcp_executor: McpToolExecutor | None = None,
    answer_service: AnswerService | None = None,
    recommended_question_registry: RecommendedQuestionRegistry | None = None,
    guardrail_client: GuardrailClient | None = None,
) -> FastAPI:
    """설정, 프롬프트, LLM, Redis, 그래프를 조립해 FastAPI 앱을 만든다.

    테스트에서는 가짜 분류기와 메모리 저장소를 주입할 수 있다. 운영 실행에서는
    실제 GenOS 분류기, Redis 대화 이력 저장소, 일반 Redis HITL 저장소가 생성된다.
    LangGraph Checkpointer는 생성하거나 연결하지 않는다.
    """

    configure_logging(os.getenv("LOG_LEVEL", "INFO"))
    error_mailer = bootstrap_error_mailer(settings)
    settings = settings or Settings.from_env(mail_settings=error_mailer.settings)
    model_http_client = None
    if settings.genos_bearer_token:
        model_http_client = create_model_http_client(settings.genos_openai_base_url)
        settings = replace(settings, llm_http_async_client=model_http_client)
    # SDK 4.14.0과 LANGFUSE_* 환경변수가 준비된 경우에만 실제 전송을
    # 활성화한다. 초기화 실패는 로깅만 남기고 전체 업무 기능은 계속 동작한다.
    configure_langfuse(
        enabled=settings.langfuse_enabled,
        host=settings.langfuse_host,
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key,
        auth_check_on_startup=settings.langfuse_auth_check_on_startup,
        project_code=settings.project_code,
    )
    prompt = PromptBundleLoader().load(settings.prompt_version)
    classifier = classifier or create_classifier(settings, prompt)
    history_store = history_store or create_history_store(settings)
    hitl_store = hitl_store or create_hitl_state_store(settings)
    subagent_router = subagent_router or create_subagent_router(settings)
    mcp_executor = mcp_executor or create_mcp_tool_executor(settings)
    answer_service = answer_service or create_answer_service(settings)
    # PRODUCT_GUIDE 카드명 확인필요 → 후보 제목 재조회 판정기. GenOS 토큰이 없으면
    # 등록하지 않아 재조회 없이 카드명후보로 되묻는다.
    product_guide.configure_card_name_candidate_selector(
        product_guide.create_card_name_candidate_selector(settings)
    )
    # PRODUCT_GUIDE 혜택 관련성 판정기. 혜택어로 찾은 혜택 중 질문한 혜택을 실제로 주는 것만
    # 답변 근거로 남긴다. GenOS 토큰이 없으면 등록하지 않아 거르지 않는다.
    product_guide.configure_benefit_relevance_judge(
        product_guide.create_benefit_relevance_judge(settings)
    )
    guardrail_client = guardrail_client or create_guardrail_client(settings)
    # Redis 이력/HITL은 저장소에 직접 기록한다. 저장 전 가드레일·마스킹은
    # 적용하지 않으며, 사용자 입력과 프론트 출력 검사는 별도로 유지한다.
    recommended_question_registry = (
        recommended_question_registry or create_recommended_question_registry()
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        """그래프 생성과 두 Redis 연결의 종료 수명주기를 관리한다."""

        # 그래프는 Checkpointer 없이 한 번 컴파일한다. HTTP 요청 사이에 유지할
        # HITL 상태는 그래프 내부가 아니라 일반 Redis 저장소가 직접 관리한다.
        app_instance.state.graph = MasterIntentGraph(
            classifier,
            history_store,
            hitl_store,
            settings.history_limit,
            subagent_router,
            mcp_executor,
        )
        logger.info(
            "FLOW 애플리케이션 시작 | 프로젝트=%s | 프롬프트버전=%s | "
            "이력저장소=%s | HITL저장소=%s | HITL활성=%s | "
            "서브에이전트=%s | MCP=%s | LLM자동재시도=%d회 | "
            "MCP자동재시도=%d회 | LangGraph노드재시도=0회 | "
            "Checkpointer=사용안함",
            settings.project_code,
            prompt.version,
            settings.history_backend,
            settings.hitl_state_backend,
            hitl_store.enabled,
            subagent_router.registered_codes(),
            settings.mcp_backend,
            settings.llm_max_retries,
            settings.mcp_max_retries,
        )
        try:
            yield
        finally:
            if model_http_client is not None:
                await model_http_client.aclose()
            # 두 저장소는 기본적으로 같은 Redis 서버를 사용하지만 연결 풀은
            # 각각 생성되므로 애플리케이션 종료 시 모두 닫아 준다.
            await history_store.aclose()
            await hitl_store.aclose()
            await mcp_executor.aclose()
            await answer_service.aclose()
            await guardrail_client.aclose()
            # 요청마다 flush하면 스트리밍 지연이 생기므로 프로세스 종료 직전에만
            # 백그라운드 전송 큐를 비운다.
            await asyncio.to_thread(flush_langfuse)
            logger.info("======== 애플리케이션 종료")

    app = ErrorMailFastAPI(
        title="Master Agent Chat API",
        version="0.4.0",
        description=(
            "WAS 사용자 정보와 간결한 SSE 출력을 사용하는 마스터·서브에이전트 "
            "및 일반 Redis HITL API"
        ),
        lifespan=lifespan,
    )
    app.state.error_mailer = error_mailer
    app.add_middleware(TraceHeadersMiddleware)

    # 연계 프론트의 도메인이 아직 확정되지 않았으므로 모든 Origin을 허용한다.
    # allow_origins=["*"]와 credentials를 조합하면 브라우저가 인증 응답을
    # 거절할 수 있어, 정규식으로 Origin을 반사해 Bearer/쿠키 요청도 허용한다.
    # 운영 도메인이 확정되면 반드시 명시적인 allow_origins 목록으로 제한한다.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[],
        allow_origin_regex=r".*",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(LangfuseErrorMiddleware)

    @app.exception_handler(StarletteHTTPException)
    @capture_tester_error_logs
    async def recorded_http_error(request: Request, exc: StarletteHTTPException):
        capture_langfuse_error(
            exc, stage="http.request_rejected", context={"statusCode": exc.status_code},
        )
        return await http_exception_handler(request, exc)

    @app.exception_handler(RequestValidationError)
    @capture_tester_error_logs
    async def request_validation_error_handler(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse | StreamingResponse:
        """그래프 진입 전 입력 계약 오류도 필드·위치·수정 방법을 기록한다."""

        request_id = str(request.headers.get("x-request-id") or "").strip()
        log_failure_diagnostic(
            stage="FastAPI 요청 본문 검증",
            code_location="app/api.py:request_validation_error_handler",
            exc=exc,
            likely_cause=(
                "필수 필드 누락, 타입·길이·패턴 오류 또는 null 허용 범위 위반"
            ),
            corrective_action=(
                "로그의 validation_errors loc 필드와 app/models.py의 "
                "요청 경로에 연결된 Pydantic 스키마와 비교해 호출 본문을 수정하세요."
            ),
            retry_count=0,
            context={
                "method": request.method,
                "path": request.url.path,
                "validation_errors": exc.errors(),
            },
        )
        if request.url.path in {"/chat", "/tester/chat"}:
            session_id = str(
                request.headers.get("x-genos-session-id") or ""
            ).strip()
            thread_id = str(uuid4())
            update_error_mail_context(thread_id=thread_id)
            user_message_id = str(uuid4())
            assistant_message_id = str(uuid4())
            validation_context = _guardrail_context(
                trace_id=request_id,
                session_id=session_id,
                user_id="validation",
                endpoint=settings.project_code,
                surface="output.validation_fallback",
                project_code=settings.project_code,
            )
            validation_summary = "; ".join(
                (
                    f"{'.'.join(str(item) for item in error.get('loc', ())) or 'body'}: "
                    f"{error.get('msg', '입력값 오류')}"
                )
                for error in exc.errors()
            )
            validation_error_answer = build_safe_error_answer(
                SAFE_INPUT_FALLBACK_MESSAGE,
                error_code="REQUEST_VALIDATION_ERROR",
                error_detail=validation_summary,
                include_details=settings.response_error_details_enabled,
            )
            guarded_fallback = await _safe_error_fallback(
                validation_error_answer,
                guardrail_client=guardrail_client,
                context=validation_context,
            )
            frames = _fallback_sse_frames(
                request_id=request_id,
                session_id=session_id,
                thread_id=thread_id,
                answer=guarded_fallback,
                duration_seconds=0.0,
            )
            return StreamingResponse(
                iter(frames),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache, no-transform",
                    "X-Accel-Buffering": "no",
                },
            )
        return JSONResponse(
            status_code=422,
            content=jsonable_encoder(
                {
                    "error": {
                        "code": "REQUEST_VALIDATION_ERROR",
                        "message": "요청 입력 형식이 올바르지 않습니다.",
                        "request_id": request_id,
                        "details": exc.errors(),
                    }
                }
            ),
        )

    @app.exception_handler(Exception)
    @capture_tester_error_logs
    async def unhandled_error_handler(
        request: Request,
        exc: Exception,
    ) -> JSONResponse | StreamingResponse:
        """스트림 시작 전의 예상하지 못한 오류도 사용자 고정답변으로 변환한다."""

        collect_error_mail(category="에이전트 오류", subject="요청 처리 실패",
                           exc=exc, stage="http.unhandled")
        request_id = str(request.headers.get("x-request-id") or "").strip()
        log_failure_diagnostic(
            stage="FastAPI 미처리 요청 오류",
            code_location="app/api.py:unhandled_error_handler",
            exc=exc,
            likely_cause="스트리밍 시작 전 외부 연계·가드레일·상태 저장소 오류",
            corrective_action="같은 request_id의 최초 실패 진단 로그를 확인하세요.",
            retry_count=0,
            context={"method": request.method, "path": request.url.path},
        )
        if request.url.path in {"/chat", "/tester/chat"}:
            session_id = str(
                request.headers.get("x-genos-session-id") or ""
            ).strip()
            thread_id = str(uuid4())
            update_error_mail_context(thread_id=thread_id)
            answer = _processing_failure_message(exc)
            frames = _fallback_sse_frames(
                request_id=request_id,
                session_id=session_id,
                thread_id=thread_id,
                answer=answer,
                duration_seconds=0.0,
            )
            return StreamingResponse(
                iter(frames),
                media_type="text/event-stream",
                headers={
                    "Cache-Control": "no-cache, no-transform",
                    "X-Accel-Buffering": "no",
                },
            )
        return JSONResponse(
            status_code=500,
            content={
                "error": {
                    "code": ("GUARDRAIL_ERROR" if _processing_failure_message(exc) == SAFE_GUARDRAIL_ERROR_MESSAGE else "INTERNAL_ERROR"),
                    "message": _processing_failure_message(exc),
                    "request_id": request_id,
                }
            },
        )

    app.include_router(create_langfuse_query_router(settings))

    @app.get("/tester", include_in_schema=False)
    @timed("의도분류 테스트 화면")
    async def intent_tester() -> HTMLResponse:
        """별도 metadata API 없이 설정이 주입된 테스트 화면을 반환한다."""

        html_path = (
            Path(__file__).resolve().parents[1] / "static" / "intent_tester.html"
        )
        logger.info(
            "======== 의도분류 테스트 화면 요청 | 파일=%s",
            html_path,
        )
        bootstrap = {
            "prompt_version": prompt.version,
            "agent_codes": list(prompt.agent_codes),
            "chat_history_store": settings.history_backend,
            "hitl_state_store": settings.hitl_state_backend,
            "subagent_codes": list(subagent_router.registered_codes()),
            "mcp_backend": settings.mcp_backend,
            "langfuse": langfuse_status(),
        }
        serialized_bootstrap = json.dumps(
            bootstrap,
            ensure_ascii=False,
            separators=(",", ":"),
        ).replace("<", "\\u003c")
        html = html_path.read_text(encoding="utf-8").replace(
            "__SC_AX_TESTER_BOOTSTRAP__",
            serialized_bootstrap,
        )
        return HTMLResponse(html)


    @app.get("/health")
    @timed("상태 확인 API")
    async def health() -> dict[str, Any]:
        """서버 상태, 프롬프트 버전, HITL 저장 방식을 반환한다."""

        logger.info("======== 상태 확인 요청")
        return {
            "status": "ok",
            "prompt_version": prompt.version,
            "chat_history_store": settings.history_backend,
            "hitl_state_store": settings.hitl_state_backend,
            "langgraph_checkpointer": "disabled",
            "mcp_backend": settings.mcp_backend,
            "llm_max_retries": str(settings.llm_max_retries),
            "mcp_max_retries": str(settings.mcp_max_retries),
            "ai_guardrail": (
                "enabled" if guardrail_client.enabled else "pass-through"
            ),
            "response_error_details_enabled": str(
                settings.response_error_details_enabled
            ).lower(),
            "langgraph_node_retries": "0",
            "langfuse": langfuse_status(),
        }

    @app.post("/tester/chat", include_in_schema=False)
    @app.post("/chat")
    @capture_tester_logs
    @timed("스트리밍 채팅 요청 접수")
    async def stream_chat(
        body: StreamingChatRequest,
        request: Request,
        x_request_id: str | None = Header(default=None, alias="X-Request-Id"),
        x_genos_session_id: str | None = Header(
            default=None,
            alias="X-Genos-Session-Id",
        ),
        x_genos_access_token: str | None = Header(
            default=None,
            alias="X-Genos-Access-Token",
        ),
    ) -> StreamingResponse:
        """최종 WAS 연계 요청을 받아 간결한 SSE 이벤트로 처리한다.

        외부 응답에는 프론트 동작에 필요한 식별자·메시지·답변·action만 보낸다.
        마스터/서브에이전트 분류, 시나리오, 파라미터와 MCP 세부 결과는 모두
        request_id 문맥이 붙은 서버 로그로 추적한다.
        """

        trace_started_at = perf_counter()
        previous_checkpoint_at = trace_started_at
        stage_timings: list[dict[str, Any]] = []
        # 입력 검증·인증·INPUT 가드레일은 StreamingResponse 생성 전에 끝난다.
        # 매뉴얼 원칙에 따라 Langfuse 루트는 실제 SSE generator 안에서 열되,
        # 그 이전 checkpoint는 잠시 보관했다가 루트의 첫 자식 event로 기록한다.
        pending_langfuse_checkpoints: list[dict[str, Any]] = []
        langfuse_pipeline_entered = False

        tester_trace = request.state.tester_trace

        def trace_sink(payload: dict[str, Any]) -> None:
            """내부 추적에서 Langfuse용 단계 정보를 수집한다. SSE로 전송하지 않는다."""

            _collect_stage_detail(stage_timings, payload)

        def trace_checkpoint(
            *,
            stage_code: str,
            stage: str,
            file: str,
            function: str,
            phase: str = "COMPLETED",
            details: dict[str, Any] | None = None,
            customization_hint: str | None = None,
            error: BaseException | None = None,
        ) -> None:
            nonlocal previous_checkpoint_at
            checkpoint_at = perf_counter()
            stage_elapsed_ms = round(
                (checkpoint_at - previous_checkpoint_at) * 1000,
                3,
            )
            previous_checkpoint_at = checkpoint_at
            payload: dict[str, Any] = {
                "kind": "checkpoint",
                "stageCode": stage_code,
                "stage": stage,
                "phase": phase,
                "source": {"file": file, "function": function, "line": None},
                "durationMs": round(
                    (checkpoint_at - trace_started_at) * 1000,
                    3,
                ),
                "stageElapsedMs": stage_elapsed_ms,
            }
            if stage_code not in {
                "OUTPUT_SENTENCE_APPROVED",
                "OUTPUT_FINAL_TAIL_APPROVED",
            }:
                stage_timings.append(
                    {
                        "stageCode": stage_code,
                        "stage": stage,
                        "phase": phase,
                        "elapsedSeconds": round(stage_elapsed_ms / 1000, 3),
                    }
                )
            if details is not None:
                payload["details"] = details
            if customization_hint:
                payload["customizationHint"] = customization_hint
            if error is not None:
                payload["error"] = {
                    "code": error_code_for_exception(error),
                    "type": type(error).__name__,
                    "message": str(error),
                }
            # 개발용 SSE trace 활성 여부와 무관하게, 실제 요청 trace가 열린
            # 구간의 주요 checkpoint는 Langfuse에 event로 기록한다. 원문 계열
            # 필드는 observability의 공통 비식별화 경계를 통과한다.
            if langfuse_pipeline_entered:
                record_langfuse_checkpoint(payload)
            else:
                pending_langfuse_checkpoints.append(dict(payload))
            trace_sink(payload)

        trace_checkpoint(
            stage_code="HTTP_REQUEST_VALIDATED",
            stage="HTTP 요청 본문 정규화 및 Pydantic 검증",
            file="app/models.py",
            function="StreamingChatRequest",
            details={
                "mode": "HITL_RESUME" if body.is_hitl_continuation else "NEW_CHAT",
                "messageLength": len(body.message),
                "humanInputCodes": [item.code for item in (body.human_input or [])],
                "hasSessionId": bool(str(x_genos_session_id or "").strip()),
                "sessionIdSource": "header",
                "requestIdPresent": bool(x_request_id),
                "hasThreadId": body.thread_id is not None,
                "accessTokenSource": "X-Genos-Access-Token",
            },
            customization_hint=(
                "입력 필드, 별칭, bytes/input envelope 파싱은 app/models.py의 "
                "StreamingChatRequest와 normalize_json_request_body를 수정하세요."
            ),
        )

        # 세 식별·인증 값은 WAS가 전달한 지정 헤더만 사용한다. Body 값이나
        # 서버 생성값으로 대체하지 않아 요청 추적 및 대화 범위가 달라지는 것을
        # 방지한다.
        request_id = str(x_request_id or "").strip()
        session_id = str(x_genos_session_id or "").strip()
        access_token = str(x_genos_access_token or "").strip()
        if not request_id:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "MISSING_REQUEST_ID",
                    "message": "X-Request-Id 헤더가 필요합니다.",
                },
            )
        if not session_id:
            raise HTTPException(
                status_code=400,
                detail={
                    "code": "MISSING_SESSION_ID",
                    "message": "X-Genos-Session-Id 헤더가 필요합니다.",
                },
            )
        if not access_token:
            raise HTTPException(
                status_code=401,
                detail={
                    "code": "INVALID_ACCESS_TOKEN",
                    "message": "X-Genos-Access-Token 헤더가 필요합니다.",
                },
            )
        trace_checkpoint(
            stage_code="AUTHORIZATION_VALIDATED",
            stage="Access Token 입력 검증",
            file="app/api.py",
            function="create_app.stream_chat",
            details={
                "source": "X-Genos-Access-Token",
                "tokenPresent": True,
            },
            customization_hint=(
                "X-Genos-Access-Token 처리는 app/api.py의 stream_chat 시작 "
                "부분을 수정하세요. 토큰 원문은 추적 화면에 "
                "표시하지 않습니다."
            ),
        )

        thread_id = body.thread_id or str(uuid4())
        # endpoint는 프론트가 전달한 서비스 별칭을 그대로 사용한다. 비어 있거나
        # null인 경우에만 PROJECT_CODE를 기본값으로 적용하며 허용 목록으로 제한하지
        # 않는다. 이 값은 요청 context와 Redis namespace에도 동일하게 전달된다.
        normalized_endpoint = str(
            body.endpoint or settings.project_code
        ).strip() or settings.project_code
        normalized_agent = (
            body.agent_code.upper() if body.agent_code is not None else None
        )
        if normalized_agent is not None and normalized_agent not in prompt.agent_codes:
            logger.warning(
                "!!!!!!!! 스트리밍 미등록 agent_code 무시 | 입력=%s | "
                "마스터자동분류=사용",
                normalized_agent,
            )
            normalized_agent = None

        trace_checkpoint(
            stage_code="REQUEST_CONTEXT_NORMALIZED",
            stage="요청 식별자·endpoint·에이전트 정규화",
            file="app/api.py",
            function="create_app.stream_chat",
            details={
                "sessionId": session_id,
                "threadId": thread_id,
                "endpoint": normalized_endpoint,
                "frontendAgentCode": normalized_agent,
            },
            customization_hint=(
                "요청 ID 전달, thread_id 생성, endpoint와 agent_code 보정 규칙은 app/api.py의 "
                "stream_chat 정규화 구간을 수정하세요."
            ),
        )
        employee_id = _resolve_employee_id(body.user, session_id)
        update_error_mail_context(
            request_id=request_id, session_id=session_id, thread_id=thread_id,
            employee_id=body.user.id if body.user is not None else None,
        )
        bind_langfuse_error_context(
            requestId=request_id, sessionId=session_id, threadId=thread_id,
            userId=employee_id, endpoint=normalized_endpoint, agentCode=normalized_agent,
        )
        rp_apartment_pending: dict[str, str] | None = None

        # RP 아파트 주소 입력 안내 뒤의 일반 message에는 thread_id가 오지 않는다.
        # 이 특이 케이스만 사원+세션의 최신 대기 포인터로 기존 상태를 찾는다.
        # 다른 action은 humanInput+thread_id 기반 기존 재진입 흐름을 그대로 쓴다.
        pending_thread_id: str | None = None
        pointer_lookup_used = False
        pending_entry = None
        pending_thread_id = body.thread_id
        if not pending_thread_id:
            # INPUT_ADDRESS 화면이 일반 채팅으로 전환되는 첫 요청에는 프론트가
            # 이전 humanInput을 함께 보낼 수 있다. humanInput 유무와 관계없이
            # body thread_id가 없으면 RP 주소 대기 포인터를 먼저 확인한다.
            pointer_lookup_used = True
            pending_thread_id = await hitl_store.get_rp_apartment_pending(
                employee_id=employee_id,
                session_id=session_id,
                project_code=normalized_endpoint,
            )
        if pending_thread_id:
            pending_entry = await hitl_store.get(
                pending_thread_id,
                project_code=normalized_endpoint,
            )
            # 프론트가 직전 action의 오래된 thread_id를 보내는 경우에도 세션에
            # 등록된 최신 RP 주소 대기 thread가 있으면 그것을 우선 사용한다.
            if pending_entry is None and not pointer_lookup_used:
                fallback_thread_id = await hitl_store.get_rp_apartment_pending(
                    employee_id=employee_id,
                    session_id=session_id,
                    project_code=normalized_endpoint,
                )
                if fallback_thread_id and fallback_thread_id != pending_thread_id:
                    pending_thread_id = fallback_thread_id
                    pointer_lookup_used = True
                    pending_entry = await hitl_store.get(
                        pending_thread_id,
                        project_code=normalized_endpoint,
                    )
            pending_context = (
                dict(pending_entry.interrupt.get("context", {}))
                if pending_entry is not None
                and isinstance(pending_entry.interrupt, dict)
                else {}
            )
            if (
                pending_entry is not None
                and pending_entry.graph_state.get("employee_id") == employee_id
                and pending_context.get("await_message_input") is True
                and pending_entry.interrupt.get("action_code") == "INPUT_ADDRESS"
                and str(pending_context.get("apartment_address_type", "")) in {"", "1", "2"}
            ):
                rp_apartment_pending = {
                    "address_type": str(pending_context.get("apartment_address_type", "")),
                }
                await hitl_store.delete(
                    pending_thread_id,
                    project_code=normalized_endpoint,
                )
                await hitl_store.clear_rp_apartment_pending(
                    employee_id=employee_id,
                    session_id=session_id,
                    project_code=normalized_endpoint,
                )
                previous_thread_id = pending_thread_id
                thread_id = str(uuid4())
                update_error_mail_context(thread_id=thread_id)
                logger.info(
                    "======== RP 아파트 주소 일반입력 전환 | 이전thread=%s | "
                    "새thread=%s | 주소구분=%s | 이전HITL삭제=예",
                    previous_thread_id,
                    thread_id,
                    pending_context.get("apartment_address_type", ""),
                )
            elif pointer_lookup_used:
                # TTL 경계 등으로 포인터만 남았으면 반복 조회하지 않도록 정리한다.
                await hitl_store.clear_rp_apartment_pending(
                    employee_id=employee_id,
                    session_id=session_id,
                    project_code=normalized_endpoint,
                )
        # HITL은 서비스 범위의 thread_id로 찾고 사원만 검증한다.
        # 방 전환으로 session_id가 달라져도 기존 HITL을 재개한다.
        hitl_state_matches_request = (
            pending_entry is not None
            and pending_entry.graph_state.get("employee_id") == employee_id
        )
        # RP 주소 일반 메시지로 확인된 요청은 humanInput이 함께 왔더라도 기존
        # HITL resume가 아니라 새 graph 실행으로 처리한다. 주소 구분 정보는
        # request_context.rp_apartment_pending으로 MCP 단계에 전달된다.
        is_hitl_resume = (
            body.is_hitl_continuation
            and rp_apartment_pending is None
            and hitl_state_matches_request
        )
        if body.is_hitl_continuation and not is_hitl_resume:
            if rp_apartment_pending is None:
                previous_thread_id = thread_id
                thread_id = str(uuid4())
                update_error_mail_context(thread_id=thread_id)
                logger.info(
                    "======== HITL 상태 없음 신규질문 전환 | 이전thread=%s | "
                    "새thread=%s | humanInput무시=예",
                    previous_thread_id,
                    thread_id,
                )
            else:
                logger.info(
                    "======== RP 주소 일반입력 신규질문 전환 | thread=%s | "
                    "humanInput무시=예",
                    thread_id,
                )
        # MCP에서 필요한 요청 정보를 한 객체로 전달한다. access_token은 그래프
        # 실행 중에만 사용하고 Redis HITL/대화이력에는 저장하지 않는다.
        request_context = {
            "access_token": access_token,
            "endpoint": normalized_endpoint,
            "recruitment_org_type_code": (
                _derive_recruitment_org_type_code(
                    body.user.id if body.user is not None else None
                )
            ),
            "user": (
                body.user.model_dump(mode="json")
                if body.user is not None
                else {
                    "id": None,
                    "name": None,
                    "deptcode": None,
                    "deptname": None,
                }
            ),
        }
        if rp_apartment_pending is not None:
            request_context["rp_apartment_pending"] = rp_apartment_pending

        # 실제 사번이 전달되면 본 업무 분류 전에 직원정보를 한 번 조회한다.
        # 조회 결과의 이름은 이 HTTP 요청 안에서만 유지되는 user.name에 넣는다.
        # AccessToken을 포함한 request_context는 Redis 대화이력/HITL에 저장하지 않는다.
        employee_lookup_started_at = perf_counter()
        with log_context(
            request_id=request_id,
            session_id=session_id,
            thread_id=thread_id,
            user_id=employee_id,
        ):
            request_context["user"] = await enrich_user_context(
                user=request_context["user"],
                employee_id=employee_id,
                session_id=session_id,
                thread_id=thread_id,
                request_context=request_context,
                executor=mcp_executor,
                settings=settings,
            )
        trace_checkpoint(
            stage_code="EMPLOYEE_CONTEXT_LOOKUP_COMPLETED",
            stage="사번 기준 직원정보 MCP 선조회",
            file="app/employee_context.py",
            function="enrich_user_context",
            details={
                "enabled": settings.employee_lookup_enabled,
                "employeeIdPresent": bool(
                    body.user is not None and body.user.id
                ),
                "employeeNameResolved": bool(
                    request_context["user"].get("name")
                ),
                "elapsedSeconds": round(
                    perf_counter() - employee_lookup_started_at,
                    3,
                ),
            },
            customization_hint=(
                "직원정보 MCP 도구·payload·이름 파싱은 app/employee_context.py와 "
                "app/config.py의 EMPLOYEE_LOOKUP_* 설정을 수정하세요."
            ),
        )

        def stream_guard_context(surface: str) -> GuardrailContext:
            return _guardrail_context(
                trace_id=request_id,
                session_id=session_id,
                user_id=employee_id,
                endpoint=normalized_endpoint,
                surface=surface,
                project_code=settings.project_code,
            )

        input_decision = await guardrail_client.process_text(
            body.message,
            role="user",
            process_type="INPUT",
            context=stream_guard_context("input.message"),
        )
        input_blocked = not input_decision.allowed
        # 일반 INPUT 가드레일은 BLOCK 여부만 판단한다. PASS/MASK이면 분류와
        # 업무 처리에는 가드레일 처리값이 아닌 사용자의 원문을 전달한다.
        guarded_message = (
            _original_text_if_guardrail_allowed(body.message, input_decision) or ""
        )
        trace_checkpoint(
            stage_code="INPUT_GUARDRAIL_COMPLETED",
            stage="사용자 메시지 INPUT 가드레일",
            file="app/guardrail.py",
            function="BastionGuardianClient.process_text",
            details={
                "enabled": guardrail_client.enabled,
                "action": input_decision.action,
                "allowed": input_decision.allowed,
                "originalLength": len(body.message),
                "processedLength": len(guarded_message),
            },
            customization_hint=(
                "가드레일 요청·응답 파싱과 PASS/MASK/BLOCK 정책은 "
                "app/guardrail.py를 수정하세요."
            ),
        )
        # 최초 질문 외의 HITL 추가 입력은 중간 단계이므로 재검사하지 않는다.
        guarded_hitl_value: dict[str, Any] = (
            body.to_hitl_value() if is_hitl_resume else {}
        )

        user_message_id = str(uuid4())
        assistant_message_id = str(uuid4())
        with log_context(
            request_id=request_id,
            session_id=session_id,
            thread_id=thread_id,
            user_id=employee_id,
        ):
            logger.info(
                "FLOW 요청 도착 | 유형=%s | endpoint=%s | "
                "선택에이전트=%s | 원본질문=%s | "
                "인증=확인완료 | 인증입력=%s",
                "HITL재진입" if is_hitl_resume else "신규질문",
                normalized_endpoint,
                normalized_agent,
                guarded_message,
                "X-Genos-Access-Token",
            )
            logger.info(
                "======== 사용자 문맥 확인 | 사용자식별자=로그컨텍스트해시사용 | "
                "유치조직구분코드=%s | 익명내부식별자=%s",
                request_context["recruitment_org_type_code"],
                body.user is None or body.user.id is None,
            )
            logger.info(
                "======== 사용자 질문 INPUT 가드레일 통과 | action=%s | "
                "허용=%s | 원문길이=%d | 처리길이=%d | 본문로그=생략",
                input_decision.action,
                input_decision.allowed,
                len(body.message),
                len(guarded_message),
            )
            logger.info(
                "======== 사용자 추가입력 | 개수=%d | 코드=%s",
                len(body.human_input or []),
                [item.code for item in (body.human_input or [])],
            )

        async def event_stream():
            nonlocal langfuse_pipeline_entered, thread_id, is_hitl_resume
            with developer_trace_context(
                trace_sink
            ), log_context(
                request_id=request_id,
                session_id=session_id,
                thread_id=thread_id,
                user_id=employee_id,
            ), langfuse_request_trace(
                request_id=request_id,
                session_id=session_id,
                thread_id=thread_id,
                user_id=employee_id,
                endpoint=normalized_endpoint,
                frontend_agent_code=normalized_agent,
                is_hitl_continuation=is_hitl_resume,
                input_guardrail_action=input_decision.action,
                input_length=len(guarded_message),
            ) as langfuse_trace:
                langfuse_pipeline_entered = True
                for pending_checkpoint in pending_langfuse_checkpoints:
                    record_langfuse_checkpoint(pending_checkpoint)
                pending_langfuse_checkpoints.clear()
                started_at = perf_counter()
                result: MasterResult | None = None
                full_answer = ""
                source_documents_for_trace: list[dict[str, Any]] = []
                logger.info("======== SSE 시작 | 이벤트=request_id")
                yield encode_sse("request_id", request_id)
                logger.info("======== SSE 식별자 전달 | 이벤트=session_id")
                yield encode_sse("session_id", session_id)
                # resume 직전 TTL 만료가 발생하면 아래에서 새 thread_id로 바뀔 수
                # 있다. 이때 프론트가 최종 식별자를 덮어쓸 수 있도록 thread_id
                # 이벤트를 한 번 더 전송한다.
                sent_thread_id = thread_id
                logger.info("======== SSE 식별자 전달 | 이벤트=thread_id")
                yield encode_sse("thread_id", thread_id)

                if input_blocked:
                    block_answer = await _guard_block_message(
                        guardrail_client=guardrail_client,
                        context=stream_guard_context("output.block_message"),
                    )
                    trace_checkpoint(
                        stage_code="INPUT_BLOCK_RESPONSE_READY",
                        stage="INPUT BLOCK 고정답변 준비 완료",
                        file="app/api.py",
                        function="_guard_block_message",
                        details={"responseStatus": "BLOCK"},
                    )
                    for chunk in split_text(block_answer):
                        yield encode_sse("token", chunk)
                    duration = round(perf_counter() - started_at, 3)
                    finish_langfuse_trace(
                        langfuse_trace,
                        user_info=request_context.get("user"),
                        status="BLOCK",
                        duration_seconds=duration,
                        answer_length=len(block_answer),
                        business_metadata=_langfuse_business_metadata(
                            original_question=body.message,
                            result=None,
                            answer=block_answer,
                            source_documents=[],
                            stage_timings=stage_timings,
                        ),
                    )
                    yield encode_sse("duration", {"seconds": duration})
                    yield encode_sse("token_usage", _request_token_usage(stage_timings))
                    yield encode_sse("end", "[DONE]")
                    return

                current_stage = (
                    "LANGGRAPH_HITL_RESUME"
                    if is_hitl_resume
                    else "LANGGRAPH_NEW_CHAT"
                )
                answer_delivered = False
                hitl_pending = False
                try:
                    graph: MasterIntentGraph = app.state.graph

                    async def invoke_graph() -> MasterResult:
                        """유효한 HITL만 재개하고 상태 소실은 신규 실행으로 복구한다."""

                        nonlocal thread_id, is_hitl_resume, current_stage
                        if not is_hitl_resume:
                            logger.info(
                                "======== LangGraph 호출 | 모드=신규질문 | "
                                "프론트에이전트=%s",
                                normalized_agent,
                            )
                            return await graph.start(
                                thread_id=thread_id,
                                employee_id=employee_id,
                                session_id=session_id,
                                message=guarded_message,
                                frontend_agent_code=normalized_agent,
                                request_context=request_context,
                            )

                        logger.info(
                            "======== LangGraph 호출 | 모드=HITL재진입 | 입력코드=%s",
                            sorted(body.to_hitl_value()),
                        )
                        try:
                            return await graph.resume(
                                thread_id=thread_id,
                                value=guarded_hitl_value,
                                expected_employee_id=employee_id,
                                session_id=session_id,
                                request_context=request_context,
                            )
                        except HitlStateNotFoundError as exc:
                            # 사전 get 이후 resume 사이에 TTL이 만료되거나 다른
                            # 요청이 먼저 상태를 소비한 경쟁 상황도 사용자 오류로
                            # 내보내지 않고 현재 message를 신규 질문으로 처리한다.
                            capture_langfuse_error(exc, stage='app.api.create_app.stream_chat.event_stream.invoke_graph')
                            previous_thread_id = thread_id
                            thread_id = str(uuid4())
                            update_error_mail_context(thread_id=thread_id)
                            is_hitl_resume = False
                            current_stage = "LANGGRAPH_NEW_CHAT_FALLBACK"
                            logger.warning(
                                "!!!!!!!! HITL 상태 실행직전 소실 신규질문 전환 | "
                                "이전thread=%s | 새thread=%s | humanInput무시=예",
                                previous_thread_id,
                                thread_id,
                            )
                            return await graph.start(
                                thread_id=thread_id,
                                employee_id=employee_id,
                                session_id=session_id,
                                message=guarded_message,
                                frontend_agent_code=normalized_agent,
                                request_context=request_context,
                            )

                    trace_checkpoint(
                        stage_code="LANGGRAPH_EXECUTION_STARTED",
                        stage="LangGraph 업무 처리 시작",
                        file="app/graph.py",
                        function=(
                            "MasterIntentGraph.resume"
                            if is_hitl_resume
                            else "MasterIntentGraph.start"
                        ),
                        phase="STARTED",
                        details={
                            "entryMode": (
                                "HITL_RESUME"
                            if is_hitl_resume
                                else "NEW_CHAT"
                            ),
                            "threadId": thread_id,
                        },
                        customization_hint=(
                            "전체 노드 연결과 분기 조건은 app/graph.py의 "
                            "MasterIntentGraph.__init__에서 수정하세요."
                        ),
                    )
                    graph_task = asyncio.create_task(invoke_graph())
                    result = await graph_task
                    if thread_id != sent_thread_id:
                        logger.info(
                            "======== SSE 신규 식별자 재전달 | 이벤트=thread_id | "
                            "이전thread=%s | 새thread=%s",
                            sent_thread_id,
                            thread_id,
                        )
                        yield encode_sse("thread_id", thread_id)

                    # 분류된 의도는 전환 승인 대기/거절 여부와 관계없이
                    # SWITCH_AGENT를 포함한 action 이벤트보다 먼저 전달한다.
                    if result.classification.agent_code:
                        yield encode_sse(
                            "intent",
                            {"intent": result.classification.agent_code},
                        )

                    # 프론트 미선택 자동분류, 기존 선택과 일치, SWITCH_AGENT=yes
                    # 완료 시 최종 에이전트 화면으로 이동할 수 있도록 운영 SSE로
                    # 전달한다. 불일치 확인 대기 중과 no 취소 응답에서는 화면을
                    # 먼저 바꾸거나 잘못 바꾸지 않도록 전송하지 않는다.
                    is_agent_mismatch_waiting = (
                        result.status == "INPUT_REQUIRED"
                        and isinstance(result.interrupt, dict)
                        and result.interrupt.get("type") == "AGENT_CODE_MISMATCH"
                    )
                    if (
                        result.classification.agent_code
                        and not is_agent_mismatch_waiting
                        and not result.agent_switch_cancelled
                    ):
                        logger.info(
                            "======== 최종 에이전트 코드 전달 | "
                            "이벤트=agent_code | 에이전트=%s",
                            result.classification.agent_code,
                        )
                        yield encode_sse(
                            "agent_code",
                            result.classification.agent_code,
                        )

                    trace_checkpoint(
                        stage_code="LANGGRAPH_RESULT_READY",
                        stage="LangGraph 결과 변환 완료",
                        file="app/graph.py",
                        function="MasterIntentGraph._to_result",
                        details={
                            "status": result.status,
                            "classificationType": (
                                result.classification.classification_type.value
                            ),
                            "agentCode": result.classification.agent_code,
                            "scenarioCount": (
                                len(result.subagent.matches)
                                if result.subagent is not None
                                else 0
                            ),
                            "detailScenarioCodes": (
                                [
                                    match.detail_scenario_code
                                    for match in result.subagent.matches
                                ]
                                if result.subagent is not None
                                else []
                            ),
                            "mcpWorkflowResults": [
                                {
                                    "stepCode": item.workflow_step_code,
                                    "executionMode": item.workflow_execution_mode,
                                    "isAggregate": item.workflow_is_aggregate,
                                    "handlerCode": item.workflow_handler_code,
                                    "toolName": item.tool_name,
                                    "requestId": item.request_id,
                                    "succeeded": item.succeeded,
                                    "outcome": item.outcome,
                                    "dataCount": _mcp_result_data_count(item),
                                }
                                for item in (result.mcp_workflow_results or [])
                            ],
                            "mcpResults": [
                                {
                                    "toolName": item.tool_name,
                                    "requestId": item.request_id,
                                    "succeeded": item.succeeded,
                                    "outcome": item.outcome,
                                    "resultFormat": item.result_format,
                                    "dataCount": _mcp_result_data_count(item),
                                }
                                for item in (result.mcp_results or [])
                            ],
                        },
                        customization_hint=(
                            "마스터 분류는 app/classifier.py, 시나리오는 "
                            "app/subagents/router.py, MCP 업무 호출은 "
                            "app/mcp/scenarios의 handler 함수, 공통 전송은 "
                            "app/mcp/client.py를 수정하세요."
                        ),
                    )

                    logger.info(
                        "======== 마스터 분류 결과 | 상태=%s | 분류유형=%s | "
                        "에이전트=%s | 보정질문길이=%d | 보정질문로그=생략",
                        result.status,
                        result.classification.classification_type.value,
                        result.classification.agent_code,
                        len(result.classification.refined_query),
                    )
                    logger.info(
                        "======== 서브에이전트 분류 결과 | 에이전트=%s | "
                        "매칭개수=%d | 세부시나리오=%s | 파라미터로그=생략",
                        result.subagent.agent_code if result.subagent else None,
                        len(result.subagent.matches) if result.subagent else 0,
                        (
                            [
                                match.detail_scenario_code
                                for match in result.subagent.matches
                            ]
                            if result.subagent
                            else []
                        ),
                    )
                    logger.info(
                        "======== MCP 내부 결과 준비 완료 | 개수=%d | "
                        "결과형식=dict배열 | 프론트MCP결과전송=안함 | "
                        "사용처=최종답변생성 | 성공개수=%d | 무데이터개수=%d | "
                        "오류개수=%d | 조회내용로그=생략",
                        len(result.mcp_results or []),
                        sum(
                            item.succeeded and item.outcome == "SUCCESS"
                            for item in (result.mcp_results or [])
                        ),
                        sum(
                            item.outcome == "NO_DATA"
                            for item in (result.mcp_results or [])
                        ),
                        sum(
                            not item.succeeded or item.outcome == "ERROR"
                            for item in (result.mcp_results or [])
                        ),
                    )

                    response_status = result.status
                    if result.status == "INPUT_REQUIRED":
                        current_stage = "SSE_ACTION"
                        actions = build_action_event(thread_id, result.interrupt)
                        action_message = (
                            actions.get("message") if actions else ""
                        )
                        guarded_action_message = await _guard_output_text(
                            action_message if isinstance(action_message, str) else "",
                            guardrail_client=guardrail_client,
                            context=stream_guard_context("output.action"),
                        )
                        trace_checkpoint(
                            stage_code="ACTION_GUARDRAIL_COMPLETED",
                            stage="HITL action 안내문 OUTPUT 가드레일 완료",
                            file="app/api.py",
                            function="_guard_output_text",
                            details={
                                "actionCode": (
                                    actions.get("code") if actions else None
                                ),
                                "allowed": guarded_action_message is not None,
                                "inputCount": len(actions.get("inputs", [actions])) if actions else 0,
                            },
                            customization_hint=(
                                "action 외부 형식은 app/streaming.py의 "
                                "build_action_event, 입력 검증은 app/hitl.py를 "
                                "수정하세요."
                            ),
                        )
                        if guarded_action_message is None:
                            response_status = "BLOCK"
                            fixed_answer = await _guard_block_message(
                                guardrail_client=guardrail_client,
                                context=stream_guard_context("output.block_message"),
                            )
                            for chunk in split_text(fixed_answer):
                                yield encode_sse("token", chunk)
                            answer_delivered = True
                        else:
                            actions["message"] = guarded_action_message
                            logger.info(
                                "======== 사용자 입력 요청 | 이벤트=action | "
                                "action코드=%s | 입력필드개수=%d | "
                                "안내문길이=%d | 안내문로그=생략",
                                actions.get("code") if actions else None,
                                len(actions.get("inputs", [actions])) if actions else 0,
                                len(guarded_action_message),
                            )
                            # 프론트 선택 에이전트가 없으면 안내 token 없이 action만 보낸다.
                            # 일반 채팅 입력 모드보다 먼저 적용한다.
                            if normalized_agent is None:
                                yield encode_sse("action", actions)
                            elif actions.get("inputMode") == "message":
                                # 코드가 있는 기존 주소 입력 대기는 안내 token만 유지한다.
                                for chunk in split_text(guarded_action_message):
                                    yield encode_sse("token", chunk)
                                answer_delivered = True
                            else:
                                # 프론트가 action 안내문도 일반 답변 token과 같은
                                # 흐름으로 관리할 수 있도록 action보다 먼저 보낸다.
                                # action payload의 message는 입력 UI 표시를 위해
                                # 그대로 유지한다.
                                for chunk in split_text(guarded_action_message):
                                    yield encode_sse("token", chunk)
                                yield encode_sse("action", actions)
                            hitl_pending = bool(actions)
                    else:
                        current_stage = "ANSWER_PREPARE"
                        trace_checkpoint(
                            stage_code="ANSWER_PREPARATION_STARTED",
                            stage="최종 답변·표·출처 구성 시작",
                            file="app/answers.py",
                            function="DefaultAnswerService.prepare",
                            phase="STARTED",
                            details={"graphStatus": result.status},
                            customization_hint=(
                                "고정답변/RAG 선택과 MCP 결과의 화면 데이터 변환은 "
                                "app/answers.py의 DefaultAnswerService.prepare를 "
                                "수정하세요."
                            ),
                        )
                        prepare_task = asyncio.create_task(
                            answer_service.prepare(result)
                        )
                        prepared = await prepare_task
                        source_documents_for_trace = list(
                            prepared.source_documents
                        )
                        trace_checkpoint(
                            stage_code="ANSWER_PREPARATION_COMPLETED",
                            stage="최종 답변·표·출처 구성 완료",
                            file="app/answers.py",
                            function="DefaultAnswerService.prepare",
                            details={
                                "mode": prepared.mode,
                                "streamGuardrailPolicy": (
                                    prepared.stream_guardrail_policy
                                ),
                                "sourceDocumentCount": len(
                                    prepared.source_documents
                                ),
                                "renderableCount": len(prepared.renderables),
                                "renderableTypes": [
                                    item.get("type")
                                    for item in prepared.renderables
                                    if isinstance(item, dict)
                                ],
                            },
                            customization_hint=(
                                "본문 형식은 app/answers.py, 표/카드 구조는 "
                                "app/renderables.py와 app/mcp/result_adapters.py를 "
                                "확인하세요."
                            ),
                        )
                        logger.info(
                            "======== 최종 답변 생성 시작 | 모드=%s | 출처문서개수=%d",
                            prepared.mode,
                            len(prepared.source_documents),
                        )
                        # 별도 테이블 데이터는 복사하고, 답변 텍스트는 아래 정책으로 검사한다.
                        guarded_renderables = deepcopy(prepared.renderables)
                        output_blocked = False
                        current_stage = "ANSWER_STREAM"
                        token_count = 0
                        raw_answer_parts: list[str] = []
                        answer_parts: list[str] = []
                        if (
                            prepared.stream_guardrail_policy
                            == "guard_each_chunk"
                        ):
                            # 정책 코드는 유지하되 LLM 청크를 문장/줄/최대 길이 단위로 모은다.
                            # 각 단위를 검사한 뒤 허용된 원문만 전송한다.
                            async with aclosing(buffer_guardrail_segments(
                                _timed_answer_tokens(prepared.tokens)
                            )) as segments:
                                async for token in segments:
                                    if token is None:
                                        continue
                                    token_text = (
                                        token
                                        if isinstance(token, str)
                                        else str(token)
                                    )
                                    if not token_text:
                                        continue
                                    guarded_token = await _guard_output_text(
                                        token_text,
                                        guardrail_client=guardrail_client,
                                        context=stream_guard_context(
                                            "output.rag_sentence"
                                        ),
                                    )
                                    if guarded_token is None:
                                        output_blocked = True
                                        break
                                    raw_answer_parts.append(token_text)
                                    token_count += 1
                                    yield encode_sse("token", token_text)

                            if output_blocked:
                                close_stream = getattr(
                                    prepared.tokens,
                                    "aclose",
                                    None,
                                )
                                if close_stream is not None:
                                    await close_stream()
                            elif raw_answer_parts:
                                answer_parts = [
                                    "".join(raw_answer_parts).strip()
                                ]
                            else:
                                empty_answer = (
                                    "조회 결과가 없습니다. "
                                    "잠시 후 다시 시도해 주세요."
                                )
                                guarded_empty_answer = await _guard_output_text(
                                    empty_answer,
                                    guardrail_client=guardrail_client,
                                    context=stream_guard_context(
                                        "output.rag_empty_answer"
                                    ),
                                )
                                if guarded_empty_answer is None:
                                    output_blocked = True
                                else:
                                    answer_parts = [empty_answer]
                                    for chunk in split_text(empty_answer):
                                        token_count += 1
                                        yield encode_sse("token", chunk)
                        else:
                            # 조회형·고정형 답변은 기존처럼 전체 답변을 완성한 뒤
                            # 한 번 검사하고, 통과한 답변만 SSE chunk로 나눈다.
                            async for token in _timed_answer_tokens(prepared.tokens):
                                if token is not None:
                                    raw_answer_parts.append(
                                        token
                                        if isinstance(token, str)
                                        else str(token)
                                    )
                            raw_answer = "".join(raw_answer_parts).strip() or (
                                "조회 결과가 없습니다. 잠시 후 다시 시도해 주세요."
                            )
                            guarded_answer = await _guard_output_text(
                                raw_answer,
                                guardrail_client=guardrail_client,
                                context=stream_guard_context(
                                    "output.final_answer"
                                ),
                            )
                            if guarded_answer is None:
                                output_blocked = True
                            else:
                                answer_parts = [guarded_answer]
                                for chunk in split_text(guarded_answer):
                                    token_count += 1
                                    yield encode_sse("token", chunk)

                        if output_blocked:
                            if prepared.stream_guardrail_policy == "guard_each_chunk":
                                # 차단 안내 자체의 검사 실패와 무관하게 이미 전송한 접두부를 보존한다.
                                await _save_blocked_answer_prefix(
                                    history_store,
                                    content="".join(raw_answer_parts),
                                    employee_id=employee_id, session_id=session_id,
                                    agent_code=result.classification.agent_code,
                                    message_id=assistant_message_id, project_code=normalized_endpoint,
                                )
                            response_status = "BLOCK"
                            guarded_renderables = []
                            full_answer = await _guard_block_message(
                                guardrail_client=guardrail_client,
                                context=stream_guard_context("output.block_message"),
                            )
                            for chunk in split_text(full_answer):
                                token_count += 1
                                yield encode_sse("token", chunk)
                            recommended_questions = []
                        else:
                            full_answer = "".join(answer_parts).strip()
                            try:
                                recommended_questions = (
                                    _recommended_questions_for_result(
                                        result,
                                        recommended_question_registry,
                                    )
                                )
                            except Exception as exc:
                                capture_langfuse_error(exc, stage='response.recommended_questions')
                                collect_error_mail(category="에이전트 오류", subject="추천질문 생성·처리 실패",
                                                   exc=exc, stage="answer.recommended_questions")
                                trace_checkpoint(
                                    stage_code="ASSISTANT_HISTORY_SAVE_FAILED",
                                    stage="최종 답변 대화이력 저장 실패",
                                    file="app/history.py",
                                    function="ChatHistoryStore.append_message",
                                    phase="FAILED",
                                    details={"answerDeliveryContinues": True},
                                    customization_hint=(
                                        "Redis/메모리 이력 저장 구현과 장애 정책은 "
                                        "app/history.py를 수정하세요."
                                    ),
                                    error=exc,
                                )
                                logger.warning(
                                    "!!!!!!!! 추천질문 출력 변환 실패 | "
                                    "답변반환계속=예 | 오류유형=%s",
                                    type(exc).__name__,
                                )
                                recommended_questions = []
                        trace_checkpoint(
                            stage_code="FINAL_OUTPUT_ASSEMBLED",
                            stage="최종 사용자 출력 조립 완료",
                            file="app/api.py",
                            function="create_app.stream_chat.event_stream",
                            details={
                                "responseStatus": response_status,
                                "answerLength": len(full_answer),
                                "tokenEventCount": token_count,
                                "renderableCount": len(guarded_renderables),
                                "recommendedQuestionCount": len(
                                    recommended_questions
                                ),
                            },
                            customization_hint=(
                                "최종 messages/token/recommendedQuestions 조립은 "
                                "app/api.py의 event_stream 후반부를 수정하세요."
                            ),
                        )
                        logger.info(
                            "FLOW 최종 답변 완료 | OUTPUT가드레일=%s | "
                            "검사정책=%s | "
                            "응답상태=%s | SSE토큰이벤트개수=%d | 답변길이=%d | "
                            "답변본문로그=생략",
                            "차단" if output_blocked else "통과",
                            prepared.stream_guardrail_policy,
                            response_status,
                            token_count,
                            len(full_answer),
                        )

                        logger.info(
                            "======== SSE token 답변 전달 완료 | "
                            "답변길이=%d | 확장데이터개수=%d | 메시지ID=%s",
                            len(full_answer),
                            len(guarded_renderables),
                            assistant_message_id,
                        )
                        answer_delivered = True
                        if (
                            not output_blocked
                            and isinstance(result.post_answer_interrupt, dict)
                        ):
                            post_actions = build_action_event(
                                thread_id,
                                result.post_answer_interrupt,
                            )
                            if post_actions:
                                guarded_post_message = await _guard_output_text(
                                    str(post_actions.get("message") or ""),
                                    guardrail_client=guardrail_client,
                                    context=stream_guard_context("output.post_action"),
                                )
                                if guarded_post_message is not None:
                                    post_actions["message"] = guarded_post_message
                                    logger.info(
                                        "======== 답변 후 action 전달 | action=%s | thread=%s",
                                        post_actions.get("code"),
                                        thread_id,
                                    )
                                    # 답변 후 action도 안내 message를 token으로 먼저
                                    # 전달한 다음 action 이벤트를 보낸다. 기존 답변·표와
                                    # 붙지 않도록 token에만 앞 개행을 추가한다.
                                    if normalized_agent is not None:
                                        post_message_token = f"\n{guarded_post_message}"
                                        for chunk in split_text(post_message_token):
                                            yield encode_sse("token", chunk)
                                    if normalized_agent is None or post_actions.get("inputMode") != "message":
                                        yield encode_sse("action", post_actions)
                                    hitl_pending = True
                        if recommended_questions:
                            logger.info(
                                "======== SSE 추천질문 전달 | "
                                "이벤트=recommendedQuestions | 개수=%d | "
                                "세부시나리오=%s",
                                len(recommended_questions),
                                [
                                    item["detailScenarioCode"]
                                    for item in recommended_questions
                                ],
                            )
                            yield encode_sse(
                                "recommendedQuestions",
                                recommended_questions,
                            )

                        # 정상 답변만 여기서 저장한다. BLOCK 접두부는 차단 직후 저장했다.
                        if (
                            response_status == "PASS"
                            and result.classification.agent_code is not None
                            and not result.agent_switch_cancelled
                            and full_answer
                        ):
                            current_stage = "REDIS_ASSISTANT_HISTORY_SAVE"
                            try:
                                saved = await history_store.append_message(
                                    employee_id=employee_id,
                                    session_id=session_id,
                                    agent_code=result.classification.agent_code,
                                    role="assistant",
                                    content=full_answer,
                                    message_id=assistant_message_id,
                                    metadata={
                                        "renderables": guarded_renderables,
                                        "recommendedQuestions": recommended_questions,
                                    },
                                    project_code=normalized_endpoint,
                                )
                                logger.info(
                                    "======== 최종 답변 Redis 저장 결과 | 저장=%s | "
                                    "에이전트=%s | 답변길이=%d",
                                    saved,
                                    result.classification.agent_code,
                                    len(full_answer),
                                )
                            except Exception as exc:
                                capture_langfuse_error(exc, stage='history.assistant.append')
                                collect_error_mail(category="Redis", subject="답변 이력 저장 실패",
                                                   exc=exc, stage="history.assistant.write")
                                logger.warning(
                                    "!!!!!!!! 최종 답변 이력 저장 실패 | "
                                    "답변반환계속=예 | 오류유형=%s",
                                    type(exc).__name__,
                                )
                        else:
                            logger.info(
                                "======== 최종 답변 Redis 저장 생략 | 상태=%s | "
                                "에이전트=%s | 답변존재=%s",
                                result.status,
                                result.classification.agent_code,
                                bool(full_answer),
                            )

                    trace_checkpoint(
                        stage_code="SSE_RESPONSE_COMPLETED",
                        stage="SSE 응답 최종 이벤트 준비 완료",
                        file="app/api.py",
                        function="create_app.stream_chat.event_stream",
                        details={
                            "status": response_status,
                            "answerDelivered": answer_delivered,
                            "nextEvents": ["duration", "end"],
                        },
                        customization_hint=(
                            "SSE 이벤트명과 전송 순서는 app/api.py의 event_stream, "
                            "직렬화 봉투는 app/streaming.py의 encode_sse를 "
                            "수정하세요."
                        ),
                    )

                    duration = round(perf_counter() - started_at, 3)
                    current_stage = "SSE_COMPLETE"
                    logger.info(
                        "FLOW 요청 처리 종료 | 상태=%s | 총소요시간=%.3f초",
                        response_status,
                        duration,
                    )
                    yield encode_sse("duration", {"seconds": duration})
                    logger.info(
                        "======== 정상 종료 전달 | 이벤트=end | 상태=%s",
                        response_status,
                    )
                    finish_langfuse_trace(
                        langfuse_trace,
                        user_info=request_context.get("user"),
                        status=response_status,
                        duration_seconds=duration,
                        agent_code=(
                            result.classification.agent_code if result else None
                        ),
                        scenario_codes=(
                            [
                                match.detail_scenario_code
                                for match in result.subagent.matches
                            ]
                            if result is not None and result.subagent is not None
                            else []
                        ),
                        answer_length=len(full_answer),
                        business_metadata=_langfuse_business_metadata(
                            original_question=body.message,
                            result=result,
                            answer=full_answer,
                            source_documents=source_documents_for_trace,
                            stage_timings=stage_timings,
                        ),
                    )
                    # 별도 가드레일 검사 없이 최종 trace를 갱신한 뒤 end를 전송한다.
                    # 식별자와 입력 요청은 앞선 thread_id/action 이벤트로 전달한다.
                    # 모든 SSE 종료 이벤트는 동일한 완료 문자열을 사용한다.
                    yield encode_sse("token_usage", _request_token_usage(stage_timings))
                    yield encode_sse("end", "[DONE]")
                    logger.info(
                        "======== 요청 처리 전체 완료 | 상태=%s | 소요시간=%.3f초",
                        response_status,
                        duration,
                    )
                except asyncio.CancelledError:
                    cancelled_duration = perf_counter() - started_at
                    finish_langfuse_trace(
                        langfuse_trace,
                        user_info=request_context.get("user"),
                        status="STOPPED",
                        duration_seconds=cancelled_duration,
                        agent_code=(
                            result.classification.agent_code if result else None
                        ),
                        answer_length=len(full_answer),
                        business_metadata=_langfuse_business_metadata(
                            original_question=body.message,
                            result=result,
                            answer=full_answer,
                            source_documents=source_documents_for_trace,
                            stage_timings=stage_timings,
                        ),
                    )
                    logger.info(
                        "======== 사용자 연결 중단 | 현재까지소요시간=%.3f초",
                        cancelled_duration,
                    )
                    raise
                except HitlStateNotFoundError as exc:
                    collect_error_mail(category="Redis", subject="HITL 상태 조회·재개 실패",
                                       exc=exc, stage="hitl.resume.unavailable")
                    record_langfuse_error(
                        langfuse_trace, exc=exc, stage=current_stage,
                    )
                    duration = round(perf_counter() - started_at, 3)
                    finish_langfuse_trace(
                        langfuse_trace,
                        user_info=request_context.get("user"),
                        status="ERROR",
                        exc=exc,
                        error_stage=current_stage,
                        duration_seconds=duration,
                        answer_length=0,
                        business_metadata=_langfuse_business_metadata(
                            original_question=body.message,
                            result=result,
                            answer="",
                            source_documents=source_documents_for_trace,
                            stage_timings=stage_timings,
                        ),
                    )
                    trace_checkpoint(
                        stage_code="HITL_STATE_NOT_FOUND",
                        stage="HITL 재진입 상태 조회 실패",
                        file="app/graph.py",
                        function="MasterIntentGraph.resume",
                        phase="FAILED",
                        details={
                            "currentStage": current_stage,
                            "threadId": thread_id,
                            "fallbackAnswerWillBeSent": True,
                        },
                        customization_hint=(
                            "thread/session 전달값과 app/hitl_store.py의 키·TTL·범위 "
                            "검증을 확인하세요. 개발 중 Redis가 없으면 "
                            "HITL_STATE_BACKEND=memory를 사용하세요."
                        ),
                        error=exc,
                    )
                    logger.warning(
                        "!!!!!!!! 처리 중단 진단 | 실패단계=%s | "
                        "코드위치=app/api.py:event_stream -> "
                        "app/graph.py:MasterIntentGraph.resume | "
                        "오류코드=HITL_STATE_NOT_FOUND | 가능한원인=thread_id 만료, "
                        "이미 완료·삭제된 상태, 사원/session 범위 불일치 | "
                        "확인및수정=Redis HITL 키 TTL과 프론트 thread_id/session_id를 "
                        "확인 | 자동재시도횟수=0 | 소요시간=%.3f초",
                        current_stage,
                        duration,
                    )
                    hitl_error_answer = build_safe_error_answer(
                        SAFE_HITL_FALLBACK_MESSAGE,
                        error_code="HITL_STATE_NOT_FOUND",
                        error_detail=str(exc),
                        include_details=settings.response_error_details_enabled,
                    )
                    hitl_fallback = await _safe_error_fallback(
                        hitl_error_answer,
                        guardrail_client=guardrail_client,
                        context=stream_guard_context("output.hitl_fallback"),
                    )
                    finish_langfuse_trace(
                        langfuse_trace,
                        user_info=request_context.get("user"),
                        status="ERROR",
                        exc=exc,
                        error_stage=current_stage,
                        duration_seconds=duration,
                        answer_length=len(hitl_fallback),
                        business_metadata=_langfuse_business_metadata(
                            original_question=body.message,
                            result=result,
                            answer=hitl_fallback,
                            source_documents=source_documents_for_trace,
                            stage_timings=stage_timings,
                        ),
                    )
                    for frame in _fallback_answer_frames(
                        answer=hitl_fallback,
                        duration_seconds=duration,
                        token_usage=_request_token_usage(stage_timings),
                    ):
                        yield frame
                except Exception as exc:
                    collect_error_mail(category="에이전트 오류", subject="답변 스트리밍 처리 실패",
                                       exc=exc, stage=f"sse.{current_stage}")
                    record_langfuse_error(
                        langfuse_trace, exc=exc, stage=current_stage,
                    )
                    duration = round(perf_counter() - started_at, 3)
                    finish_langfuse_trace(
                        langfuse_trace,
                        user_info=request_context.get("user"),
                        status="ERROR",
                        exc=exc,
                        error_stage=current_stage,
                        duration_seconds=duration,
                        agent_code=(
                            result.classification.agent_code if result else None
                        ),
                        answer_length=len(full_answer),
                        business_metadata=_langfuse_business_metadata(
                            original_question=body.message,
                            result=result,
                            answer=full_answer,
                            source_documents=source_documents_for_trace,
                            stage_timings=stage_timings,
                        ),
                    )
                    trace_checkpoint(
                        stage_code="REQUEST_PROCESSING_FAILED",
                        stage=f"요청 처리 실패/{current_stage}",
                        file="app/api.py",
                        function="create_app.stream_chat.event_stream",
                        phase="FAILED",
                        details={
                            "currentStage": current_stage,
                            "answerAlreadyDelivered": answer_delivered,
                            "fallbackAnswerWillBeSent": not answer_delivered,
                        },
                        customization_hint=(
                            "바로 앞 FAILED trace의 source.file/function과 같은 "
                            "request_id의 서버 실패 진단 로그를 먼저 확인하세요."
                        ),
                        error=exc,
                    )
                    log_failure_diagnostic(
                        stage=f"SSE 요청 처리/{current_stage}",
                        code_location="app/api.py:create_app.event_stream",
                        exc=exc,
                        likely_cause=(
                            "현재단계 또는 직전 LangGraph 노드의 외부 호출·상태 "
                            "변환·답변 스트리밍 오류"
                        ),
                        corrective_action=(
                            "같은 request_id의 가장 먼저 출력된 '실패 진단' 로그에서 "
                            "코드위치와 확인및수정 항목을 확인하세요. 이 요청은 "
                            "자동 재시도하지 않았습니다."
                        ),
                        retry_count=0,
                        context={
                            "current_stage": current_stage,
                            "endpoint": normalized_endpoint,
                            "frontend_agent_code": normalized_agent,
                            "is_hitl_continuation": is_hitl_resume,
                            "duration_seconds": duration,
                        },
                    )
                    # URL, 토큰, 스택과 내부 분류 결과는 프론트로 노출하지 않는다.
                    # 답변을 이미 보낸 뒤 이력 저장 등 부가 단계가 실패한 경우에는
                    # 기존 답변을 덮지 않고 종료 이벤트만 보낸다.
                    if answer_delivered:
                        yield encode_sse("duration", {"seconds": duration})
                        yield encode_sse("token_usage", _request_token_usage(stage_timings))
                        yield encode_sse("end", "[DONE]")
                    else:
                        processing_error_answer = build_safe_error_answer(
                            _processing_failure_message(exc),
                            error_code=error_code_for_exception(exc),
                            error_detail=str(exc),
                            include_details=(
                                settings.response_error_details_enabled
                            ),
                        )
                        processing_fallback = await _safe_error_fallback(
                            processing_error_answer,
                            guardrail_client=guardrail_client,
                            context=stream_guard_context("output.error_fallback"),
                        )
                        finish_langfuse_trace(
                            langfuse_trace,
                            user_info=request_context.get("user"),
                            status="ERROR",
                            exc=exc,
                            error_stage=current_stage,
                            duration_seconds=duration,
                            agent_code=(
                                result.classification.agent_code
                                if result
                                else None
                            ),
                            answer_length=len(processing_fallback),
                            business_metadata=_langfuse_business_metadata(
                                original_question=body.message,
                                result=result,
                                answer=processing_fallback,
                                source_documents=source_documents_for_trace,
                                stage_timings=stage_timings,
                            ),
                        )
                        for frame in _fallback_answer_frames(
                            answer=processing_fallback,
                            duration_seconds=duration,
                            token_usage=_request_token_usage(stage_timings),
                        ):
                            yield frame


        return StreamingResponse(
            tester_trace.stream(event_stream()),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache, no-transform",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    return app


def _guardrail_context(
    *,
    trace_id: str,
    session_id: str,
    user_id: str,
    endpoint: str,
    surface: str,
    project_code: str,
) -> GuardrailContext:
    """한 요청 안에서 입력·문장·테이블을 구분할 추적 문맥을 만든다."""

    return GuardrailContext(
        trace_id=trace_id,
        session_id=session_id,
        user_id=user_id,
        metadata={"endpoint": endpoint, "surface": surface},
        tags=(project_code, endpoint, surface),
    )


@timed("BLOCK 이전 허용 답변 대화이력 저장")
async def _save_blocked_answer_prefix(history_store, *, content, agent_code, **kwargs) -> bool:
    """검사 후 전송된 청크 버퍼만 받는다. 차단/미검사 청크는 호출자가 포함하지 않는다."""
    if not content or agent_code is None:
        return False
    try:
        return await history_store.append_message(
            content=content, agent_code=agent_code, role="assistant",
            metadata={"partial": True, "terminationReason": "OUTPUT_BLOCK"}, **kwargs,
        )
    except Exception as exc:
        capture_langfuse_error(exc, stage='app.api._save_blocked_answer_prefix')
        collect_error_mail(category="Redis", subject="차단 전 답변 이력 저장 실패",
                           exc=exc, stage="history.blocked_prefix.write")
        logger.warning("!!!!!!!! BLOCK 이전 답변 저장 실패 | 오류유형=%s", type(exc).__name__)
        return False


def _collect_stage_detail(stages: list[dict[str, Any]], payload: dict[str, Any]) -> None:
    """디버그 SSE 여부와 무관하게 세부 시간/토큰을 모은다. 본문은 수집하지 않는다.

    중첩 함수 시간은 inclusive다. 합산해 전체 요청 시간으로 해석하지 않는다.
    반복되는 청크 검사는 단계/결과별 누적하여 metadata 크기를 제한한다.
    """
    kind = payload.get("kind")
    phase = payload.get("phase")
    if kind not in {"generation", "python_function", "guardrail", "answer_stream"} or phase == "STARTED":
        return
    seconds = payload.get("durationSeconds")
    if seconds is None and payload.get("durationMs") is not None:
        seconds = payload["durationMs"] / 1000
    row = {
        "kind": kind, "stageCode": payload.get("stageCode", payload.get("stage")),
        "stage": payload.get("stage"), "phase": phase,
        "elapsedSeconds": round(seconds, 6) if seconds is not None else None,
        "timingScope": "inclusive", "callCount": 1,
    }
    if kind == "generation":
        usage = payload.get("usage", {})
        row.update(model=payload.get("model"), inputTokens=usage.get("input"),
                   outputTokens=usage.get("output"), totalTokens=usage.get("total"))
        stages.append(row)
        return
    if kind == "guardrail":
        row.update(action=payload.get("action"), enabled=payload.get("enabled"))
    for existing in stages:
        if all(existing.get(key) == row.get(key) for key in ("kind", "stageCode", "phase")):
            existing["callCount"] += 1
            existing["elapsedSeconds"] = round((existing["elapsedSeconds"] or 0) + (row["elapsedSeconds"] or 0), 6)
            return
    stages.append(row)


async def _timed_answer_tokens(tokens):
    """다음 답변 청크 생성 대기만 측정하여 가드레일/SSE 전송 시간을 분리한다."""
    iterator = aiter(tokens)
    while True:
        started = perf_counter()
        phase = "COMPLETED"
        try:
            token = await anext(iterator)
        except StopAsyncIteration:
            return
        except BaseException:
            phase = "FAILED"
            raise
        finally:
            emit_developer_trace({
                "kind": "answer_stream", "stage": "sse.answer_generation_wait",
                "phase": phase, "durationSeconds": perf_counter() - started,
            })
        yield token


@timed("OUTPUT 텍스트 가드레일")
async def _guard_output_text(
    text: str,
    *,
    guardrail_client: GuardrailClient,
    context: GuardrailContext,
) -> str | None:
    """최종 출력의 BLOCK 여부만 검사하고 허용 시 원문을 반환한다."""

    started = perf_counter()
    phase = "FAILED"
    action = None
    try:
        decision = await guardrail_client.process_text(
            text,
            role="assistant",
            process_type="OUTPUT",
            context=context,
        )
        action = decision.action
        phase = "COMPLETED" if decision.allowed else "BLOCKED"
        return _original_text_if_guardrail_allowed(text, decision)
    finally:
        emit_developer_trace({
            "kind": "guardrail", "stage": str(context.metadata.get("surface", "output.text")),
            "phase": phase, "action": action, "enabled": guardrail_client.enabled,
            "durationSeconds": perf_counter() - started,
        })


@timed("BLOCK 고정답변 가드레일")
async def _guard_block_message(
    *,
    guardrail_client: GuardrailClient,
    context: GuardrailContext,
) -> str:
    """BLOCK 고정 문구도 OUTPUT 검사를 통과한 값만 반환한다."""

    guarded = await _guard_output_text(
        SAFE_GUARDRAIL_BLOCK_MESSAGE,
        guardrail_client=guardrail_client,
        context=context,
    )
    # 고정 차단 문구까지 BLOCK되면 미검사 대체 문구를 노출하지 않는다.
    return guarded or ""


def _resolve_employee_id(
    user: StreamingUser | None,
    session_id: str,
) -> str:
    """Redis 범위에 사용할 사번 또는 세션별 익명 식별자를 반환한다.

    최종 연계 명세는 user와 user.id의 null을 허용한다. null을 공통 문자열로
    저장하면 서로 다른 사용자의 이력이 섞일 수 있으므로 session_id 해시를 붙인
    내부 값으로 격리한다. 실제 사번이 들어오면 변환 없이 그대로 사용한다.
    """

    if user is not None and user.id is not None:
        return user.id
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:24]
    return f"anonymous_{digest}"


def _derive_recruitment_org_type_code(
    employee_id: str | None,
) -> str | None:
    """사원번호 형식으로 유치조직구분코드를 계산한다.

    - 일반(11): S + 숫자 6자리
    - 제휴(12): K + 숫자 7자리
    - 복합(13): U + 숫자 6자리

    규칙에 맞지 않는 사원번호는 임의 분류하지 않고 None을 반환한다.
    """

    if employee_id is None:
        return None
    normalized = employee_id.strip().upper()
    patterns = (
        (r"S\d{6}", "11"),
        (r"K\d{7}", "12"),
        (r"U\d{6}", "13"),
    )
    for pattern, code in patterns:
        if re.fullmatch(pattern, normalized):
            return code
    return None


def _request_token_usage(stages: list[dict[str, Any]]) -> dict[str, int]:
    """Sum provider-reported usage once per generation, scoped to this HTTP request."""
    totals = {"input_tokens": 0, "output_tokens": 0}
    for stage in stages:
        if stage.get("kind") != "generation":
            continue
        for target, source in (("input_tokens", "inputTokens"), ("output_tokens", "outputTokens")):
            value = stage.get(source)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                totals[target] += value
    return totals


def _fallback_answer_frames(
    *,
    answer: str,
    duration_seconds: float,
    token_usage: dict[str, int] | None = None,
) -> tuple[str, ...]:
    """처리 예외를 token과 종료 정보만으로 구성한 SSE 프레임으로 만든다."""

    return (
        *(encode_sse("token", chunk) for chunk in split_text(answer)),
        encode_sse("duration", {"seconds": duration_seconds}),
        encode_sse("token_usage", token_usage if token_usage is not None else _request_token_usage([])),
        encode_sse("end", "[DONE]"),
    )


def _fallback_sse_frames(
    *,
    request_id: str,
    session_id: str,
    thread_id: str,
    answer: str,
    duration_seconds: float,
) -> tuple[str, ...]:
    """그래프 진입 전 입력 오류도 운영 SSE 계약의 답변으로 변환한다."""

    return (
        encode_sse("request_id", request_id),
        encode_sse("session_id", session_id),
        encode_sse("thread_id", thread_id),
        *_fallback_answer_frames(
            answer=answer,
            duration_seconds=duration_seconds,
        ),
    )

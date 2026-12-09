"""Redis에 기록되는 업무 payload의 가드레일 경계."""

import json
from typing import Any, Literal

from app.guardrail import DisabledGuardrailClient, GuardrailClient, GuardrailContext
from app.history import ChatHistoryStore
from app.hitl_store import (
    HitlStateEntry,
    HitlStateStore,
    HitlStateStoreUnavailableError,
)
from app.observability import capture_langfuse_error, logger, timed


async def _guard_json(
    value: dict[str, Any],
    *,
    guardrail_client: GuardrailClient,
    context: GuardrailContext,
    role: Literal["user", "assistant"],
    process_type: Literal["INPUT", "OUTPUT"],
    preserve_original: bool = False,
) -> dict[str, Any]:
    """JSON을 검사한다. HITL은 허용 판정만 사용하고 원본을 유지한다."""

    serialized = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
    if isinstance(guardrail_client, DisabledGuardrailClient):
        return json.loads(serialized)
    masked_context = GuardrailContext(
        trace_id=context.trace_id,
        session_id=context.session_id,
        user_id=context.user_id,
        metadata={**context.metadata, "retain_masked_content": True},
        tags=(*context.tags, "redis-storage"),
        additional_data=dict(context.additional_data),
    )
    decision = await guardrail_client.process_text(
        serialized,
        role=role,
        process_type=process_type,
        context=masked_context,
    )
    if not decision.applied or not decision.allowed:
        raise ValueError(decision.reason or decision.action)
    # HITL 파라미터에 [ADDRESS_1] 등이 유입되지 않도록 검사 전 JSON을 사용한다.
    parsed = json.loads(serialized if preserve_original else str(decision.processed_content or ""))
    if not isinstance(parsed, dict):
        raise ValueError("Redis 가드레일 결과가 JSON object가 아닙니다.")
    return parsed


class GuardedRedisChatHistoryStore:
    """대화 내용과 metadata를 마스킹한 뒤 실제 Redis 저장소에 위임한다."""

    def __init__(self, delegate: ChatHistoryStore, client: GuardrailClient) -> None:
        self._delegate = delegate
        self._client = client

    async def get_recent(self, *args, **kwargs):
        return await self._delegate.get_recent(*args, **kwargs)

    async def get_recent_for_session(self, *args, **kwargs):
        return await self._delegate.get_recent_for_session(*args, **kwargs)

    @timed("Redis 대화이력 저장 전 가드레일")
    async def append_message(
        self,
        *,
        employee_id: str,
        session_id: str,
        agent_code: str,
        role: Literal["user", "assistant"],
        content: str,
        message_id: str,
        metadata: dict[str, Any] | None = None,
        project_code: str | None = None,
    ) -> bool:
        try:
            guarded = await _guard_json(
                {"content": content, "metadata": dict(metadata or {})},
                guardrail_client=self._client,
                context=GuardrailContext(
                    trace_id=message_id,
                    session_id=session_id,
                    user_id=employee_id,
                    metadata={"surface": "redis.chat_history"},
                    tags=(str(project_code or ""), "redis", "chat-history"),
                ),
                role=role,
                process_type="INPUT" if role == "user" else "OUTPUT",
            )
        except Exception as exc:
            capture_langfuse_error(exc, stage="redis.chat_history.guardrail")
            logger.warning(
                "!!!!!!!! Redis 대화이력 가드레일 실패 | 원문저장=안함 | 오류유형=%s",
                type(exc).__name__,
            )
            return False
        guarded_content = guarded.get("content")
        guarded_metadata = guarded.get("metadata")
        if not isinstance(guarded_content, str) or not isinstance(guarded_metadata, dict):
            capture_langfuse_error(
                ValueError("Redis 대화이력 가드레일 결과의 content 또는 metadata 형식이 잘못되었습니다."),
                stage="redis.chat_history.guardrail_schema",
            )
            logger.warning("!!!!!!!! Redis 대화이력 가드레일 구조 오류 | 원문저장=안함")
            return False
        return await self._delegate.append_message(
            employee_id=employee_id,
            session_id=session_id,
            agent_code=agent_code,
            role=role,
            content=guarded_content,
            message_id=message_id,
            metadata=guarded_metadata,
            project_code=project_code,
        )

    async def append_approved_prefix(self, **kwargs) -> bool:
        """OUTPUT 검사를 통과해 이미 전송된 BLOCK 직전 접두부만 저장한다.

        API의 청크 누적 버퍼 전용이다. 차단 청크/미검사 후속 내용/임의 metadata를
        합쳐 재검사하지 않는다. 이 메서드는 외부 요청의 플래그로 선택하지 않는다.
        """
        if kwargs.get("role") != "assistant" or not kwargs.get("content"):
            raise ValueError("이미 허용된 assistant 접두부가 필요합니다.")
        kwargs["metadata"] = {"partial": True, "terminationReason": "OUTPUT_BLOCK"}
        return await self._delegate.append_message(**kwargs)

    async def aclose(self) -> None:
        await self._delegate.aclose()


class GuardedRedisHitlStateStore:
    """HITL 상태를 검사한 뒤 PASS/MASK이면 원본 상태를 저장한다."""

    def __init__(self, delegate: HitlStateStore, client: GuardrailClient) -> None:
        self._delegate = delegate
        self._client = client

    @property
    def enabled(self) -> bool:
        return self._delegate.enabled

    @timed("Redis HITL 저장 전 가드레일")
    async def save(
        self,
        *,
        thread_id: str,
        hitl_type: str,
        graph_state: dict[str, Any],
        interrupt: dict[str, Any],
        project_code: str | None = None,
    ) -> None:
        try:
            guarded = await _guard_json(
                {"graph_state": graph_state, "interrupt": interrupt},
                guardrail_client=self._client,
                context=GuardrailContext(
                    trace_id=str(graph_state.get("message_id") or thread_id),
                    session_id=str(graph_state.get("session_id") or ""),
                    user_id=str(graph_state.get("employee_id") or ""),
                    metadata={"surface": "redis.hitl_state"},
                    tags=(str(project_code or ""), "redis", "hitl"),
                ),
                role="assistant",
                process_type="OUTPUT",
                preserve_original=True,
            )
        except Exception as exc:
            logger.warning(
                "!!!!!!!! Redis HITL 가드레일 실패 | 원문저장=안함 | 오류유형=%s",
                type(exc).__name__,
            )
            raise HitlStateStoreUnavailableError(
                "가드레일을 통과한 HITL 상태를 Redis에 저장할 수 없습니다."
            ) from exc

        guarded_state = guarded.get("graph_state")
        guarded_interrupt = guarded.get("interrupt")
        if not isinstance(guarded_state, dict) or not isinstance(guarded_interrupt, dict):
            raise HitlStateStoreUnavailableError(
                "Redis HITL 가드레일 결과 구조가 올바르지 않습니다."
            )

        await self._delegate.save(
            thread_id=thread_id,
            hitl_type=hitl_type,
            graph_state=guarded_state,
            interrupt=guarded_interrupt,
            project_code=project_code,
        )

    async def get(self, *args, **kwargs) -> HitlStateEntry | None:
        return await self._delegate.get(*args, **kwargs)

    async def delete(self, *args, **kwargs) -> None:
        await self._delegate.delete(*args, **kwargs)

    async def set_rp_apartment_pending(self, **kwargs) -> None:
        await self._delegate.set_rp_apartment_pending(**kwargs)

    async def get_rp_apartment_pending(self, **kwargs) -> str | None:
        return await self._delegate.get_rp_apartment_pending(**kwargs)

    async def clear_rp_apartment_pending(self, **kwargs) -> None:
        await self._delegate.clear_rp_apartment_pending(**kwargs)

    async def aclose(self) -> None:
        await self._delegate.aclose()

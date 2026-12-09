"""Bastion Guardian AI 가드레일 호출과 문장 단위 출력 정규화."""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol

import httpx

from app.config import Settings
from app.observability import capture_langfuse_error, logger, timed


class GuardrailUnavailableError(RuntimeError):
    """정책 차단이 아니라 가드레일 호출 또는 응답 처리 실패."""


GuardrailAction = Literal["PASS", "MASK", "BLOCK"]
GuardrailProcessType = Literal["INPUT", "OUTPUT"]
GuardrailRole = Literal["user", "assistant", "system"]

# Guardian이 생성하는 일반적인 마스크 토큰 형식이다. 실제 복원은 API 응답의
# detected_items에 원문 매핑이 존재하고 호출 문맥에서 복원을 허용한 경우에만 한다.
_GUARDRAIL_MASK_WORD = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,99}", re.IGNORECASE)


@dataclass(frozen=True)
class GuardrailContext:
    """고객사 API의 option/additionalData 추적 문맥."""

    trace_id: str
    session_id: str
    user_id: str
    metadata: dict[str, Any] = field(default_factory=dict)
    tags: tuple[str, ...] = ()
    additional_data: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GuardrailDecision:
    """가드레일 판정과 실제로 사용해야 하는 처리 결과."""

    action: GuardrailAction
    processed_content: str | None
    applied: bool
    reason: str | None = None
    # 가드레일 검사 후 최종 OUTPUT 예외 정책으로 복원한 토큰 발생 횟수다.
    # 원문 자체는 로그나 메타데이터에 넣지 않는다.
    restored_person_name_count: int = 0
    restored_bank_account_count: int = 0
    restored_address_count: int = 0
    restored_mask_count: int = 0

    @property
    def allowed(self) -> bool:
        return self.action in {"PASS", "MASK"} and self.processed_content is not None


class GuardrailClient(Protocol):
    @property
    def enabled(self) -> bool: ...

    async def process_text(
        self,
        content: str,
        *,
        role: GuardrailRole,
        process_type: GuardrailProcessType,
        context: GuardrailContext,
    ) -> GuardrailDecision: ...

    async def aclose(self) -> None: ...


class BastionGuardianClient:
    """필수 API 키를 검증한 뒤 실제 가드레일 검사를 수행한다."""

    def __init__(
        self,
        *,
        base_url: str,
        endpoint_path: str,
        api_key: str | None,
        timeout_seconds: float,
        fail_open: bool,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        if not self._api_key:
            raise ValueError(
                "AI_GUARDRAIL_API_KEY가 필요합니다. 가드레일 키가 없으면 시작할 수 없습니다."
            )
        self._url = f"{base_url.rstrip('/')}/{endpoint_path.strip('/')}"
        self._fail_open = fail_open
        self._owns_http_client = http_client is None
        self._http_client = http_client or httpx.AsyncClient(timeout=timeout_seconds)

    @property
    def enabled(self) -> bool:
        return self._api_key is not None

    @timed("Bastion Guardian 텍스트 검사")
    async def process_text(
        self,
        content: str,
        *,
        role: GuardrailRole,
        process_type: GuardrailProcessType,
        context: GuardrailContext,
    ) -> GuardrailDecision:
        normalized_role = str(role).strip().casefold()
        normalized_process = str(process_type).strip().upper()
        if normalized_role not in {"user", "assistant", "system"}:
            raise ValueError("가드레일 role은 user, assistant, system이어야 합니다.")
        if normalized_process not in {"INPUT", "OUTPUT"}:
            raise ValueError("가드레일 processType은 INPUT 또는 OUTPUT이어야 합니다.")

        # 고객사 규칙상 system은 검사에서 제외한다. API 키는 생성 시 필수 검증한다.
        if normalized_role == "system":
            return GuardrailDecision(
                action="PASS",
                processed_content=content,
                applied=False,
                reason="SYSTEM_EXCLUDED",
            )

        payload = {
            "messages": [
                {
                    "role": normalized_role,
                    "content": [{"type": "text", "text": content}],
                }
            ],
            "processType": normalized_process,
            "additionalData": dict(context.additional_data),
            "option": {
                "trace_id": context.trace_id,
                "session_id": context.session_id,
                "user_id": context.user_id,
                "metadata": dict(context.metadata),
                "tags": list(context.tags),
            },
        }
        try:
            response = await self._http_client.post(
                self._url,
                headers={
                    "X-Starfort-Guard-Api-Key": self._api_key,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            response_payload = response.json()
            decision = parse_guardrail_response(response_payload, original=content)
            restore_categories = context.metadata.get("restore_masked_categories")
            if (
                decision.action == "MASK"
                and decision.processed_content is not None
                and not bool(context.metadata.get("retain_masked_content"))
                and restore_categories
            ):
                allowed_categories = (
                    None
                    if restore_categories == "*"
                    or restore_categories == ["*"]
                    or restore_categories == ("*",)
                    else frozenset(
                        str(category).strip().upper()
                        for category in restore_categories
                        if str(category).strip()
                    )
                )
                restored_content, restored_counts = restore_guardrail_masks(
                    decision.processed_content,
                    response_payload,
                    allowed_categories=allowed_categories,
                )
                decision = replace(
                    decision,
                    processed_content=restored_content,
                    restored_person_name_count=restored_counts.get("PERSON_NAME", 0),
                    restored_bank_account_count=restored_counts.get("BANK_ACCOUNT", 0),
                    restored_address_count=restored_counts.get("ADDRESS", 0),
                    restored_mask_count=sum(restored_counts.values()),
                )
            logger.info(
                "======== AI 가드레일 완료 | processType=%s | role=%s | "
                "action=%s | 원문길이=%d | 처리길이=%d | "
                "전체복원개수=%d | 이름복원개수=%d | "
                "계좌복원개수=%d | 주소복원개수=%d",
                normalized_process,
                normalized_role,
                decision.action,
                len(content),
                len(decision.processed_content or ""),
                decision.restored_mask_count,
                decision.restored_person_name_count,
                decision.restored_bank_account_count,
                decision.restored_address_count,
            )
            return decision
        except Exception as exc:
            if not self._fail_open:
                from app.error_mail import collect_error_mail
                collect_error_mail(category="가드레일", subject="가드레일 검사 실패로 요청 차단",
                                   exc=exc, stage=f"guardrail.{normalized_process}")
            capture_langfuse_error(exc, stage=f"guardrail.{normalized_process}.{context.metadata.get('surface', 'text')}")
            logger.warning(
                "!!!!!!!! AI 가드레일 실패 | processType=%s | role=%s | "
                "정책=%s | 오류유형=%s",
                normalized_process,
                normalized_role,
                "fail-open" if self._fail_open else "fail-closed",
                type(exc).__name__,
            )
            if self._fail_open:
                return GuardrailDecision(
                    action="PASS",
                    processed_content=content,
                    applied=False,
                    reason="ERROR_FAIL_OPEN",
                )
            raise GuardrailUnavailableError(
                "가드레일 검사를 완료하지 못했습니다. 잠시 후 다시 시도해 주세요."
            ) from exc

    async def aclose(self) -> None:
        if self._owns_http_client:
            await self._http_client.aclose()


def parse_guardrail_response(payload: Any, *, original: str) -> GuardrailDecision:
    """PASS/MASK/BLOCK 및 공통 오류 봉투를 엄격하게 해석한다."""

    if not isinstance(payload, Mapping):
        raise ValueError("가드레일 응답이 JSON object가 아닙니다.")
    if payload.get("ok") is False or isinstance(payload.get("error"), Mapping):
        error = payload.get("error")
        code = error.get("code") if isinstance(error, Mapping) else "UNKNOWN"
        raise ValueError(f"가드레일 오류 응답: {code}")

    items = _result_items(payload)
    raw_action = payload.get("action")
    if raw_action is None and items:
        raw_action = items[0].get("action")
    action = str(raw_action or "").strip().upper()
    if action == "PASS":
        return GuardrailDecision("PASS", original, True)
    if action == "BLOCK":
        return GuardrailDecision("BLOCK", None, True)
    if action != "MASK":
        raise ValueError("가드레일 action은 PASS, MASK, BLOCK이어야 합니다.")

    for item in items:
        processed = item.get("processed_content")
        if isinstance(processed, str):
            return GuardrailDecision("MASK", processed, True)
    raise ValueError("MASK 응답에 processed_content가 없습니다.")


def restore_guardrail_masks(
    processed_content: str,
    payload: Mapping[str, Any],
    *,
    allowed_categories: frozenset[str] | None,
) -> tuple[str, dict[str, int]]:
    """가드레일 결과에서 문맥상 허용된 마스크만 원문으로 복원한다.

    ``allowed_categories=None``이면 detected_items에 포함된 모든 마스크를,
    집합이면 해당 접두사(예: ADDRESS)만 복원한다. 동일 토큰의 원문이 충돌하면
    해당 토큰은 복원하지 않는다.
    """

    replacements: dict[str, str] = {}
    categories: dict[str, str] = {}
    conflicts: set[str] = set()
    for result_item in _result_items(payload):
        policy_results = result_item.get("results")
        if not isinstance(policy_results, list):
            continue
        for policy_result in policy_results:
            if not isinstance(policy_result, Mapping):
                continue
            if str(policy_result.get("action") or "").strip().upper() != "MASK":
                continue
            detected_items = policy_result.get("detected_items")
            if not isinstance(detected_items, list):
                continue
            for detected in detected_items:
                if not isinstance(detected, Mapping):
                    continue
                mask_word = str(detected.get("mask_word") or "").strip().strip("[]")
                if _GUARDRAIL_MASK_WORD.fullmatch(mask_word) is None:
                    continue
                matched_text = detected.get("matched_text")
                if not isinstance(matched_text, str) or not matched_text:
                    continue
                normalized_mask = mask_word.upper()
                category = normalized_mask.rsplit("_", 1)[0]
                if allowed_categories is not None and not any(
                    normalized_mask.startswith(f"{allowed_category}_")
                    for allowed_category in allowed_categories
                ):
                    continue
                if len(matched_text) > 2000 or any(
                    character in matched_text for character in ("\r", "\n", "\x00")
                ):
                    continue
                previous = replacements.get(normalized_mask)
                if previous is not None and previous != matched_text:
                    conflicts.add(normalized_mask)
                    continue
                replacements[normalized_mask] = matched_text
                categories[normalized_mask] = category

    for conflict in conflicts:
        replacements.pop(conflict, None)

    restored = processed_content
    restored_counts: dict[str, int] = {}
    # 숫자 자릿수가 다른 토큰이 생겨도 긴 토큰부터 처리해 부분 일치를 막는다.
    for mask_word in sorted(replacements, key=len, reverse=True):
        token_pattern = re.compile(
            rf"(?<![A-Za-z0-9_])(?:\[{re.escape(mask_word)}\]|"
            rf"{re.escape(mask_word)})(?![A-Za-z0-9_])",
            re.IGNORECASE,
        )
        restored, count = token_pattern.subn(
            lambda _match, value=replacements[mask_word]: value,
            restored,
        )
        category = categories[mask_word]
        restored_counts[category] = restored_counts.get(category, 0) + count
    return restored, restored_counts


def restore_output_sensitive_values(
    processed_content: str,
    payload: Mapping[str, Any],
    *,
    allowed_categories: frozenset[str] = frozenset(
        {"PERSON_NAME", "BANK_ACCOUNT", "ADDRESS"}
    ),
) -> tuple[str, dict[str, int]]:
    """기존 호출부 호환용 제한 복원 함수다."""

    restored, counts = restore_guardrail_masks(
        processed_content,
        payload,
        allowed_categories=allowed_categories,
    )
    return restored, {
        category: counts.get(category, 0)
        for category in ("PERSON_NAME", "BANK_ACCOUNT", "ADDRESS")
    }


def restore_output_person_names(
    processed_content: str,
    payload: Mapping[str, Any],
) -> tuple[str, int]:
    """기존 호출부 호환용 이름 복원 함수다.

    신규 최종 OUTPUT 처리에는 :func:`restore_output_sensitive_values`를 사용한다.
    """

    restored, counts = restore_output_sensitive_values(
        processed_content,
        payload,
        allowed_categories=frozenset({"PERSON_NAME"}),
    )
    return restored, counts["PERSON_NAME"]


def _result_items(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    for key in ("input_results", "output_results", "results"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, Mapping)]
    return []


class DisabledGuardrailClient:
    """운영 설정으로 명시적으로 비활성화한 경우에만 사용하는 무호출 클라이언트."""

    enabled = False

    async def process_text(self, content, *, role, process_type, context):
        return GuardrailDecision("PASS", content, False, reason="DISABLED")

    async def aclose(self) -> None:
        pass


def create_guardrail_client(settings: Settings) -> GuardrailClient:
    if not settings.guardrail_enabled:
        logger.info("======== AI 가드레일 비활성 | 외부호출=없음")
        return DisabledGuardrailClient()
    client = BastionGuardianClient(
        base_url=settings.guardrail_base_url,
        endpoint_path=settings.guardrail_endpoint_path,
        api_key=settings.guardrail_api_key,
        timeout_seconds=settings.guardrail_timeout_seconds,
        fail_open=settings.guardrail_fail_open,
    )
    logger.info(
        "======== AI 가드레일 준비 | 상태=%s | endpoint=%s | 장애정책=%s",
        "활성",
        settings.guardrail_endpoint_path,
        "fail-open" if settings.guardrail_fail_open else "fail-closed",
    )
    return client

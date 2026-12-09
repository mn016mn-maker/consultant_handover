"""오류 알림 호출 시 즉시 메일 API로 전송한다."""

from __future__ import annotations

import asyncio
import logging
import sys
import traceback
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import wraps
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI

from app.error_mail_settings import ErrorMailSettings
from app.observability import sanitize_log_text

if TYPE_CHECKING:
    from app.config import Settings


_LOGGER = logging.getLogger(__name__)
_CURRENT: ContextVar[RequestErrors | None] = ContextVar("request_error_mail", default=None)
_BOOTSTRAP: ContextVar[ErrorMailer | None] = ContextVar("bootstrap_error_mail", default=None)
_NOTIFY_ACTIVE: ContextVar[bool] = ContextVar("bootstrap_error_mail_active", default=False)
_MAX_LOGS = 100
_MAX_CONTENT = 60000

# 메일 본문 문구와 배치는 아래 두 템플릿에서 수정한다.
MAIL_TEMPLATE = "발생시각: {occurred_at}\n요청정보:\n{request_info}\n\n{errors}"
ERROR_TEMPLATE = (
    "발생위치: {pathname}\n함수: {function}\n라인: {line}\n"
    "traceback 에러로그:\n{error_log}"
)


def _now() -> str:
    return datetime.now(timezone(timedelta(hours=9))).isoformat(timespec="seconds")


def _format_error(exc: BaseException | str | None, subject: str, content: str) -> str:
    pathname, line, function = _error_location()
    if isinstance(exc, BaseException):
        error_log = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    else:
        error_log = exc or subject
    if content:
        error_log += "\n" + content
    return ERROR_TEMPLATE.format(
        pathname=pathname, function=function, line=line, error_log=error_log.rstrip(),
    )


def _error_location() -> tuple[str, int, str]:
    """logger의 stacklevel처럼 메일 수집을 호출한 코드 위치를 반환한다.

    예외의 원래 발생 위치는 traceback에 남긴다. 여기서는 라이브러리 내부의
    raise 위치 대신 메일 모듈 밖에서 오류를 기록한 호출 위치를 사용한다.
    """
    frame = sys._getframe(1)
    try:
        while frame is not None and frame.f_globals.get("__name__") == __name__:
            frame = frame.f_back
        if frame is None:
            return "알 수 없음", 0, "알 수 없음"
        return frame.f_code.co_filename, frame.f_lineno, frame.f_code.co_name
    finally:
        del frame



@dataclass
class RequestErrors:
    owner: ErrorMailer
    identifiers: dict[str, str]
    seen: dict[tuple[str, int], BaseException] = field(default_factory=dict)
    closed: bool = False


def update_error_mail_context(**values: object) -> None:
    """요청 원문을 읽지 않고 API가 확정한 식별자만 명시적으로 전달받는다."""
    state = _CURRENT.get()
    if state is None or state.closed:
        return
    for key in ("request_id", "session_id", "thread_id", "employee_id"):
        value = values.get(key)
        if value is not None:
            if key == "thread_id" and not state.identifiers.get("initial_thread_id"):
                state.identifiers["initial_thread_id"] = str(value)
            state.identifiers[key] = str(value)


def notify_error(
    *, category: str, subject: str, exc: BaseException | str | None = None,
    stage: str = "", content: str = "", level: int = logging.ERROR,
    mailer: ErrorMailer | None = None, request_info: dict[str, str] | None = None,
) -> bool:
    """즉시 동기 전송하고 메일 API 성공 여부를 반환한다. 자동 재시도하지 않는다.

    요청 안에서는 현재 메일러·식별자를 사용하고, 요청 밖에서는 환경설정을 읽는다.
    exc가 문자열이면 traceback 없이 오류 설명으로 기록한다.
    전송 실패는 원래 return/raise를 바꾸지 않는다. 동일 요청의 같은 예외·단계는
    중복 발송하지 않는다. 응답 대기에는 httpx의 10초 타임아웃을 적용한다.
    """
    state = _CURRENT.get()
    if level < logging.ERROR:
        return False
    try:
        owner = mailer if mailer is not None else (
            state.owner if state is not None else ErrorMailer(ErrorMailSettings.from_env())
        )
        if not owner.enabled:
            _LOGGER.warning("오류 메일 전송 생략 | 사유=메일 설정 비활성")
            return False
        if isinstance(exc, BaseException) and state is not None:
            key = (stage or subject, id(exc))
            if key in state.seen:
                return False
            if len(state.seen) < _MAX_LOGS:
                state.seen[key] = exc
        identifiers = dict(state.identifiers) if state is not None else {}
        identifiers.update(request_info or {})
        info = "\n".join(
            f"{key}: {str(value or '미제공').replace(chr(13), ' ').replace(chr(10), ' ')}"
            for key, value in identifiers.items()
        ) or "미제공"
        title = f"[{logging.getLevelName(level)}][{category}] {subject}"
        body = owner.redact(MAIL_TEMPLATE.format(
            occurred_at=_now(), request_info=info, errors=_format_error(exc, subject, content),
        ))
        if len(body) > _MAX_CONTENT:
            body = body[:_MAX_CONTENT] + "\n[본문 크기 제한으로 일부 생략]"
        payload = {
            "subject": owner.redact(title).replace("\r", " ").replace("\n", " ")[:250],
            "content": body,
            "user_id": owner.settings.error_mail_user_id,
            "sender_email": owner.settings.error_mail_sender_email,
            "recipients": list(owner.settings.error_mail_recipients),
        }
        with httpx.Client(timeout=10, follow_redirects=False) as client:
            response = client.post(
                owner.settings.error_mail_api_url,
                headers={"Authorization": owner._authorization}, json=payload,
            )
            response.raise_for_status()
        return True
    except Exception as mail_exc:
        _LOGGER.warning("오류 메일 API 전송 실패 | 오류유형=%s", type(mail_exc).__name__)
        return False


# 기존 호출부도 요청 종료를 기다리지 않고 즉시 전송한다.
collect_error_mail = notify_error


class ErrorMailer:
    def __init__(self, settings: Settings | ErrorMailSettings):
        self.settings = settings
        configured = (settings.error_mail_api_url, settings.error_mail_token,
                      settings.error_mail_user_id, settings.error_mail_sender_email,
                      settings.error_mail_recipients)
        self.enabled = all(configured)
        if any(configured) and not self.enabled:
            raise ValueError("ERROR_MAIL_* 환경변수 다섯 항목을 모두 설정해야 합니다.")
        if self.enabled:
            url = urlsplit(settings.error_mail_api_url)
            if url.scheme not in {"https", "http"} or not url.hostname or url.username or url.password:
                raise ValueError("ERROR_MAIL_API_URL은 인증정보 없는 HTTP(S) 주소여야 합니다.")
            if any(c in settings.error_mail_token for c in "\r\n"):
                raise ValueError("ERROR_MAIL_TOKEN에 개행을 넣을 수 없습니다.")
        bare_token = settings.error_mail_token.strip()
        while bare_token.lower().startswith("bearer "):
            bare_token = bare_token[7:].strip()
        if self.enabled and (not bare_token or bare_token.lower() == "bearer"
                             or any(char.isspace() for char in bare_token)):
            raise ValueError("메일 인증 토큰 형식이 올바르지 않습니다.")
        self._authorization = f"Bearer {bare_token}" if bare_token else ""
        self._startup_reported = False

    def notify_startup_failure(
        self,
        exc: Exception,
        *,
        subject: str = "서비스 필수 초기화 실패",
        content: str = "",
    ) -> None:
        """제목·설명을 지정하여 기동 시도당 한 번 직접 발송한다."""
        if self._startup_reported:
            return
        self._startup_reported = True
        safe_subject = self.redact(subject).replace("\r", " ").replace("\n", " ").strip()[:200]
        safe_subject = safe_subject or "서비스 필수 초기화 실패"
        startup_logger = logging.getLogger("app.startup")
        startup_logger.critical(
            "장애 | 단계=service.startup | 상황=%s | 오류유형=%s",
            safe_subject, type(exc).__name__,
        )
        if not self.enabled:
            return
        try:
            logs = self.redact(_format_error(exc, safe_subject, content))
            payload = {
                "subject": f"[CRITICAL][배포및설정] {safe_subject}",
                "content": MAIL_TEMPLATE.format(
                    occurred_at=_now(), request_info="기동 단계로 해당 없음", errors=logs,
                ),
                "user_id": self.settings.error_mail_user_id,
                "sender_email": self.settings.error_mail_sender_email,
                "recipients": list(self.settings.error_mail_recipients),
            }
            # 기동 실패 직후 프로세스가 종료될 수 있으므로 메모리 큐를 사용하지 않는다.
            # 원래 오류를 보존하고 중복 가능성을 피하기 위해 재시도하지 않는다.
            with httpx.Client(timeout=10, follow_redirects=False) as client:
                response = client.post(
                    self.settings.error_mail_api_url,
                    headers={"Authorization": self._authorization},
                    json=payload,
                )
                response.raise_for_status()
        except Exception as mail_exc:
            _LOGGER.warning("기동 실패 메일 전송 실패 | 오류유형=%s", type(mail_exc).__name__)

    def redact(self, text: str) -> str:
        for token in (self.settings.error_mail_token, self._authorization,
                      self._authorization.removeprefix("Bearer ")):
            if token:
                text = text.replace(token, "***")
        return sanitize_log_text(text, truncate=False)

    @contextmanager
    def request_scope(self, scope):
        headers = dict(scope.get("headers", []))
        state = RequestErrors(self, {
            "request_id": headers.get(b"x-request-id", b"").decode("latin-1"),
            "session_id": headers.get(b"x-genos-session-id", b"").decode("latin-1"),
        })
        token = _CURRENT.set(state)
        try:
            yield
        finally:
            state.closed = True
            _CURRENT.reset(token)


class ErrorMailFastAPI(FastAPI):
    """요청 식별자를 바인딩하고 처리되지 않은 오류를 즉시 알리는 경계."""

    async def __call__(self, scope, receive, send):
        mailer = self.state.error_mailer
        if scope["type"] == "lifespan":
            startup_complete = False

            async def lifespan_send(message):
                nonlocal startup_complete
                if message["type"] == "lifespan.startup.complete":
                    startup_complete = True
                await send(message)

            try:
                await super().__call__(scope, receive, lifespan_send)
            except Exception as exc:
                if not startup_complete:
                    await asyncio.to_thread(mailer.notify_startup_failure, exc)
                raise
            return
        if scope["type"] != "http" or not mailer.enabled:
            await super().__call__(scope, receive, send)
            return
        with mailer.request_scope(scope):
            try:
                await super().__call__(scope, receive, send)
            except Exception as exc:
                collect_error_mail(category="에이전트 오류", subject="서버 요청·응답 처리 실패",
                                   exc=exc, stage="asgi.unhandled")
                logging.getLogger("app.request_failure").exception(
                    "장애 | 단계=asgi.unhandled", extra={"stage": "asgi.unhandled"}
                )
                raise


def notify_bootstrap_error(
    exc: Exception,
    *,
    subject: str = "서비스 필수 초기화 실패",
    content: str = "",
    mailer: ErrorMailer | None = None,
) -> None:
    """기동 except에서 사용한다. 명시한 메일러 또는 현재 기동 메일러를 재사용한다."""
    if _NOTIFY_ACTIVE.get():
        _LOGGER.warning("기동 오류 알림 재진입 생략")
        return
    token = _NOTIFY_ACTIVE.set(True)
    try:
        prepared = mailer if mailer is not None else _BOOTSTRAP.get()
        if prepared is None:
            prepared = ErrorMailer(ErrorMailSettings.from_env())
        prepared.notify_startup_failure(exc, subject=subject, content=content)
    except Exception as mail_exc:
        # 메일 설정·처리 실패로 원래 except의 return/raise가 바뀌지 않게 한다.
        _LOGGER.warning("기동 오류 알림 처리 실패 | 오류유형=%s", type(mail_exc).__name__)
    finally:
        _NOTIFY_ACTIVE.reset(token)


def startup_error_mail(func):
    """업무 Settings 생성보다 먼저 메일러를 준비하고 앱 생성 예외를 수집한다."""
    @wraps(func)
    def wrapped(*args, **kwargs):
        supplied_settings = kwargs.get("settings")
        mailer = ErrorMailer(
            supplied_settings if supplied_settings is not None else ErrorMailSettings.from_env()
        )
        token = _BOOTSTRAP.set(mailer)
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            mailer.notify_startup_failure(exc)
            raise
        finally:
            _BOOTSTRAP.reset(token)
    return wrapped


def bootstrap_error_mailer(settings: Settings | None = None) -> ErrorMailer:
    """앱 생성 경계에서 미리 만든 메일러를 요청 처리에도 그대로 사용한다."""
    prepared = _BOOTSTRAP.get()
    return prepared if prepared is not None else ErrorMailer(
        settings if settings is not None else ErrorMailSettings.from_env()
    )

"""Tester 전용 진단 SSE. 운영 /chat 계약과 관측 데이터 보호 정책은 유지한다."""

import asyncio
import copy
import logging
import json
from contextlib import suppress
from contextvars import ContextVar
from datetime import datetime
from functools import wraps
from time import perf_counter
from zoneinfo import ZoneInfo
from starlette.responses import JSONResponse, StreamingResponse

from app.observability import monitoring_snapshot, sanitize_log_text
from app.streaming import encode_sse

_LOG_SINK = ContextVar("tester_request_log_sink", default=None)


class _TesterLogHandler(logging.Handler):
    @staticmethod
    def _server_formatter(record):
        """해당 로거에서 실제 전파되는 출력 핸들러의 현재 포맷터를 사용한다."""
        current = logging.getLogger(record.name)
        candidates = []
        while current is not None:
            candidates.extend(h for h in current.handlers
                              if not isinstance(h, _TesterLogHandler)
                              and h.formatter is not None and record.levelno >= h.level)
            if not current.propagate:
                break
            current = current.parent
        # 터미널 출력 형식을 우선한다. 없으면 파일 등 다른 출력 형식을 사용한다.
        handler = next((h for h in candidates if isinstance(h, logging.StreamHandler)
                        and not isinstance(h, logging.FileHandler)), None)
        handler = handler or next(iter(candidates), None)
        return handler.formatter if handler else logging.Formatter("%(message)s")

    def emit(self, record):
        sink = _LOG_SINK.get()
        if sink is None or not sink.enabled:
            return
        try:
            try:
                text = self._server_formatter(record).format(copy.copy(record))
            except Exception as exc:
                # 사용자 포맷터의 추가 필드가 없더라도 앞단계 로그를 조용히 버리지 않는다.
                text = logging.Formatter("%(levelname)s %(name)s %(module)s.%(funcName)s:%(lineno)d %(message)s").format(copy.copy(record))
                text += f"\n[Tester: 서버 로그 포맷터 적용 실패 — {type(exc).__name__}]"
            sink.record_log({
                "time": datetime.fromtimestamp(record.created, ZoneInfo("Asia/Seoul")).isoformat(timespec="milliseconds"),
                "level": record.levelname,
                "logger": record.name,
                "message": sanitize_log_text(text, truncate=False),
                "source": f"{record.module}.{record.funcName}:{record.lineno}",
            })
        except Exception:
            # 진단 핸들러 자체에서 로그를 남기면 재귀가 발생할 수 있다.
            pass


def _request_trace(request):
    trace = getattr(request.state, "tester_trace", None)
    if trace is None:
        trace = TesterTrace(
            request.url.path.endswith("/tester/chat")
            and request.headers.get("X-Debug-Trace", "").lower() == "true"
        )
        request.state.tester_trace = trace
    if trace.enabled:
        root = logging.getLogger()
        if not any(isinstance(h, _TesterLogHandler) for h in root.handlers):
            root.addHandler(_TesterLogHandler())
    return trace


def capture_tester_logs(func):
    """HTTP 처리 시작과 SSE 생성기 양쪽에서 요청별 로그만 수집한다."""
    @wraps(func)
    async def wrapped(*args, **kwargs):
        request = kwargs.get("request")
        if request is None:
            return await func(*args, **kwargs)
        trace = _request_trace(request)
        token = _LOG_SINK.set(trace if trace.enabled else None)
        try:
            return await func(*args, **kwargs)
        finally:
            _LOG_SINK.reset(token)
    return wrapped


def capture_tester_error_logs(func):
    """SSE 시작 전 실패해도 누적 로그와 예외 핸들러 로그를 응답으로 전달한다."""
    @wraps(func)
    async def wrapped(request, exc):
        trace = _request_trace(request)
        if not trace.enabled:
            return await func(request, exc)
        token = _LOG_SINK.set(trace)
        try:
            response = await func(request, exc)
            if isinstance(response, StreamingResponse):
                response.body_iterator = trace.stream(response.body_iterator)
            elif isinstance(response, JSONResponse):
                payload = json.loads(response.body)
                if isinstance(payload, dict):
                    payload["tester_logs"] = trace.pending_logs()
                    response = JSONResponse(payload, status_code=response.status_code,
                                            headers={k: v for k, v in response.headers.items()
                                                     if k.lower() != "content-length"})
            return response
        finally:
            _LOG_SINK.reset(token)
    return wrapped


class TesterTrace:
    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled
        self.queue = asyncio.Queue(maxsize=512)
        self.started = perf_counter()
        self.sequence = 0
        self.dropped = 0
        self.closed = False
        self.loop = asyncio.get_running_loop()

    def record(self, payload: dict, event: str = "trace") -> None:
        try:
            same_loop = asyncio.get_running_loop() is self.loop
        except RuntimeError:
            same_loop = False
        if not same_loop:
            if not self.loop.is_closed():
                self.loop.call_soon_threadsafe(self.record, payload, event)
            return
        if not self.enabled or self.closed:
            return
        self.sequence += 1
        # 로그本文은 로그의 보호 경계를 이미 통과했다. 상세 trace와 구분한다.
        record = dict(payload) if event == "log" else monitoring_snapshot(payload)
        record.update(sequence=self.sequence, offsetMs=round((perf_counter() - self.started) * 1000, 3))
        try:
            self.queue.put_nowait(("frame", encode_sse(event, record)))
        except asyncio.QueueFull:
            self.dropped += 1

    def record_log(self, payload: dict) -> None:
        self.record(payload, event="log")

    def pending_logs(self):
        logs = []
        while not self.queue.empty():
            kind, frame = self.queue.get_nowait()
            if kind == "frame":
                event = json.loads(frame.removeprefix("data: "))
                if event.get("event") == "log":
                    logs.append(event["data"])
        self.closed = True
        return logs

    async def stream(self, source):
        if not self.enabled:
            async for frame in source:
                yield frame
            return

        async def produce():
            log_token = _LOG_SINK.set(self)
            try:
                async for frame in source:
                    # end는 항상 마지막 이벤트로 유지한다. 종료 직후 생긴 진단은 버린다.
                    if '"event":"end"' in frame:
                        self.closed = True
                        if self.dropped:
                            await self.queue.put(("frame", encode_sse("log", {
                                "level": "WARNING", "logger": "tester",
                                "message": f"수신 지연으로 진단 로그 {self.dropped}개가 생략되었습니다.",
                                "dropped": self.dropped,
                            })))
                    await self.queue.put(("frame", frame))
            except Exception as exc:
                await self.queue.put(("error", exc))
            finally:
                _LOG_SINK.reset(log_token)
                if not asyncio.current_task().cancelling():
                    await self.queue.put(("done", None))

        task = asyncio.create_task(produce())
        try:
            while True:
                kind, value = await self.queue.get()
                if kind == "done":
                    break
                if kind == "error":
                    raise value
                yield value
        finally:
            self.closed = True
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

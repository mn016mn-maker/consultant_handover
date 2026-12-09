"""운영 도구용 Langfuse trace 조회 API. SDK 대신 기존 traces REST API를 사용한다."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

from app.observability import capture_langfuse_error
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import JSONResponse, HTMLResponse

from app.config import Settings


def create_langfuse_query_router(settings: Settings) -> APIRouter:
    router = APIRouter(prefix="/langfuse", tags=["Langfuse"])

    @router.get("/monitor", response_class=HTMLResponse, include_in_schema=False)
    async def monitor() -> HTMLResponse:
        return HTMLResponse(
            (Path(__file__).resolve().parents[1] / "static" / "langfuse_monitor.html").read_text(encoding="utf-8"),
            headers={"Cache-Control": "no-store"},
        )

    @router.get("/traces")
    async def list_traces(
        user_id: str = Query(..., alias="userId", min_length=1, max_length=200),
        session_id: str | None = Query(None, alias="sessionId", max_length=200),
        from_timestamp: datetime | None = Query(None, alias="fromTimestamp"),
        to_timestamp: datetime | None = Query(None, alias="toTimestamp"),
        page: int = Query(1, ge=1),
        limit: int = Query(100, ge=1, le=100),
        trace_id: str | None = Query(None, alias="traceId", min_length=1, max_length=200, pattern=r"^[A-Za-z0-9_-]+$"),
    ) -> JSONResponse:
        """사번 원문으로 조회한다. 시간은 시간대가 있는 ISO 8601이며 기본 최근 24시간."""
        user_id = user_id.strip()
        if not user_id:
            raise HTTPException(422, "userId(사번)는 필수입니다.")
        if (from_timestamp is None) != (to_timestamp is None):
            raise HTTPException(422, "fromTimestamp와 toTimestamp는 함께 입력하세요.")
        if from_timestamp is None:
            to_timestamp = datetime.now(timezone.utc)
            from_timestamp = to_timestamp - timedelta(hours=24)
        assert to_timestamp is not None
        if from_timestamp.utcoffset() is None or to_timestamp.utcoffset() is None:
            raise HTTPException(422, "조회 시간에 시간대(+09:00 또는 Z)가 필요합니다.")
        if from_timestamp >= to_timestamp:
            raise HTTPException(422, "시작 시간은 종료 시간보다 이전이어야 합니다.")
        if not settings.langfuse_public_key or not settings.langfuse_secret_key:
            raise HTTPException(503, "Langfuse 프로젝트 API 키가 설정되지 않았습니다.")

        params = {
            "userId": user_id,
            "fromTimestamp": from_timestamp.astimezone(timezone.utc).isoformat(),
            "toTimestamp": to_timestamp.astimezone(timezone.utc).isoformat(),
            "orderBy": "timestamp.desc",
            "page": page,
            "limit": limit,
        }
        if session_id and session_id.strip():
            params["sessionId"] = session_id.strip()
        try:
            async with httpx.AsyncClient(
                auth=(settings.langfuse_public_key, settings.langfuse_secret_key),
                timeout=30,
            ) as client:
                response = await client.get(
                    f"{settings.langfuse_host.rstrip('/')}/api/public/traces"
                    + (f"/{quote(trace_id, safe='')}" if trace_id else ""),
                    params=None if trace_id else params,
                )
            if trace_id and response.status_code == 404:
                raise HTTPException(404, "조회할 trace를 찾을 수 없습니다.")
            response.raise_for_status()
            result = response.json()
            if trace_id:
                if not isinstance(result, dict) or result.get("id") != trace_id:
                    raise ValueError("Invalid trace detail response")
                if result.get("userId") != user_id or (
                    session_id and session_id.strip() and result.get("sessionId") != session_id.strip()
                ):
                    raise HTTPException(404, "조회 조건에 해당하는 trace를 찾을 수 없습니다.")
            elif (
                not isinstance(result, dict)
                or not isinstance(result.get("data"), list)
                or not isinstance(result.get("meta"), dict)
            ):
                raise ValueError("Invalid trace list response")
        except httpx.TimeoutException as exc:
            from app.error_mail import collect_error_mail
            collect_error_mail(category="에이전트 오류", subject="Langfuse 조회 실패",
                               exc=exc, stage="langfuse.query")
            capture_langfuse_error(exc, stage='app.langfuse_query.create_langfuse_query_router.list_traces')
            raise HTTPException(504, "Langfuse 조회 시간이 초과되었습니다.") from exc
        except httpx.HTTPStatusError as exc:
            from app.error_mail import collect_error_mail
            collect_error_mail(category="에이전트 오류", subject="Langfuse 조회 실패",
                               exc=exc, stage="langfuse.query")
            capture_langfuse_error(exc, stage='app.langfuse_query.create_langfuse_query_router.list_traces')
            raise HTTPException(502, {
                "message": "Langfuse 조회 요청이 실패했습니다.",
                "upstreamStatus": exc.response.status_code,
            }) from exc
        except (httpx.RequestError, ValueError) as exc:
            from app.error_mail import collect_error_mail
            collect_error_mail(category="에이전트 오류", subject="Langfuse 조회 실패",
                               exc=exc, stage="langfuse.query")
            capture_langfuse_error(exc, stage='app.langfuse_query.create_langfuse_query_router.list_traces')
            raise HTTPException(502, "Langfuse 연결 또는 응답 형식 오류입니다.") from exc

        # 조회 본문이나 Langfuse 프로젝트 키를 로그에 남기지 않는다.
        return JSONResponse(content=result, headers={"Cache-Control": "no-store"})

    return router

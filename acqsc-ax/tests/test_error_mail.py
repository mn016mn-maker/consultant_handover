"""실제 메일을 전송하지 않고 즉시 오류 알림과 HTTP 계약을 검증한다."""

import asyncio
import json
import logging
import os
import sys
import unittest
from dataclasses import replace
from contextlib import asynccontextmanager
from unittest.mock import patch

import httpx
from fastapi.responses import StreamingResponse

from app.config import Settings
from app.error_mail import (
    ErrorMailer, ErrorMailFastAPI, startup_error_mail, bootstrap_error_mailer, collect_error_mail,
    notify_bootstrap_error,
    notify_error,
    update_error_mail_context,
)
from app.error_mail_settings import ErrorMailSettings


def settings(**overrides):
    base = Settings(
        genos_url="https://example.test", genos_serving_id=1, genos_model="test",
        genos_bearer_token=None, prompt_version=None, history_backend="memory",
        redis_url="redis://localhost", redis_history_key_prefix="history", history_limit=10,
        redis_dedupe_ttl_seconds=60,
        error_mail_api_url="https://mail.example.test/send", error_mail_token="Bearer mail-secret",
        error_mail_user_id="service-user", error_mail_sender_email="sender@example.test",
        error_mail_recipients=("ops@example.test", "dev@example.test"),
    )
    return replace(base, **overrides)


class ErrorMailTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.mailer = ErrorMailer(settings())
        self.log = logging.getLogger("test.error_mail.requests")
        self.sent = asyncio.Queue()
        self.requests = []
        self.response_status = 200
        factory = httpx.Client
        def respond(request):
            self.requests.append(request)
            self.sent.put_nowait(json.loads(request.content))
            return httpx.Response(self.response_status)
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(respond), **kwargs)
        self.client_patch = patch("app.error_mail.httpx.Client", side_effect=client)
        self.client_patch.start()
        self.addCleanup(self.client_patch.stop)

    def scope(self, session="room"):
        return {"type": "http", "headers": [(b"x-genos-session-id", session.encode())]}

    def collect(self, subject="MCP 호출·응답 처리 실패", **kwargs):
        return collect_error_mail(category="MCP 호출", subject=subject, **kwargs)

    async def test_string_error_sends_without_traceback_or_exception_deduplication(self):
        reason = "MCP 응답 업무코드가 실패를 나타냅니다."
        with self.mailer.request_scope(self.scope()):
            for _ in range(2):
                self.assertTrue(notify_error(
                    category="MCP 호출", subject="MCP 업무 응답 실패",
                    stage="mcp.result", exc=reason, content="업무코드=9001",
                ))
        self.assertEqual(self.sent.qsize(), 2)
        body = self.sent.get_nowait()["content"]
        self.assertIn(f"{reason}\n업무코드=9001", body)
        self.assertNotIn("Traceback (most recent call last)", body)

    async def test_body_contains_only_simple_fields(self):
        scope = self.scope()
        scope["headers"].append((b"x-request-id", b"req-123"))
        with self.mailer.request_scope(scope):
            update_error_mail_context(employee_id="emp-123")
            with patch("app.error_mail._now", return_value="2026-11-12T10:00:00+09:00"):
                self.collect(content="failure detail")
        content = self.sent.get_nowait()["content"]
        self.assertTrue(content.startswith("발생시각: 2026-11-12T10:00:00+09:00\n요청정보:\n"))
        for value in ("session_id: room", "employee_id: emp-123", "request_id: req-123"):
            self.assertIn(value, content)
        fields = ["발생시각:", "요청정보:", "발생위치:", "함수:", "라인:", "traceback 에러로그:"]
        offsets = [content.index(value) for value in fields]
        self.assertEqual(offsets, sorted(offsets))
        self.assertNotIn("(예외 발생)", content)
        self.assertNotIn("단계=", content)
        self.assertTrue(content.endswith("failure detail"))

    async def test_each_error_is_sent_before_request_ends(self):
        with self.mailer.request_scope(self.scope()):
            update_error_mail_context(employee_id="emp-1", thread_id="thread-1")
            self.collect(stage="mcp.execute", content="first detail")
            self.assertEqual(self.sent.qsize(), 1)
            update_error_mail_context(thread_id="thread-2")
            self.collect("후속 치명적 오류", stage="service.startup", level=logging.CRITICAL)
            self.assertEqual(self.sent.qsize(), 2)
        self.assertEqual(self.sent.qsize(), 2)
        payload = self.sent.get_nowait()
        self.assertEqual(payload["subject"], "[ERROR][MCP 호출] MCP 호출·응답 처리 실패")
        for value in ("first detail", "room", "emp-1", "thread-1"):
            self.assertIn(value, payload["content"])
        self.assertEqual(payload["user_id"], "service-user")
        self.assertEqual(payload["recipients"], ["ops@example.test", "dev@example.test"])
        second = self.sent.get_nowait()
        self.assertEqual(second["subject"], "[CRITICAL][MCP 호출] 후속 치명적 오류")
        self.assertIn("thread-2", second["content"])

    async def test_plain_logging_and_warning_do_not_send(self):
        with self.mailer.request_scope(self.scope()):
            self.log.error("plain logging is not an email")
            self.log.critical("plain critical is not an email")
            self.assertFalse(self.collect(level=logging.WARNING))
        self.assertTrue(self.sent.empty())

    async def test_outside_request_sends_immediately_without_startup_once_limit(self):
        with patch("app.error_mail.ErrorMailSettings.from_env", return_value=settings()):
            for _ in range(2):
                self.assertTrue(notify_error(category="배치", subject="실패", request_info={"employee_id": "emp-1"}))
        self.assertEqual(self.sent.qsize(), 2)
        self.assertIn("employee_id: emp-1", self.sent.get_nowait()["content"])

    async def test_disabled_mail_settings_do_not_send(self):
        with patch("app.error_mail.ErrorMailSettings.from_env", return_value=ErrorMailSettings()):
            self.assertFalse(notify_error(category="배치", subject="실패"))
        self.assertTrue(self.sent.empty())

    async def test_exception_location_is_collector_and_traceback_keeps_origin(self):
        def fail():
            raise ValueError("origin failure")

        with self.mailer.request_scope(self.scope()):
            try:
                fail()
            except ValueError as exc:
                line = sys._getframe().f_lineno + 1
                collect_error_mail(category="MCP 호출", subject="실패", exc=exc, content="x" * 9000)
        content = self.sent.get_nowait()["content"]
        self.assertIn("발생위치:", content)
        self.assertIn(__file__, content)
        self.assertIn("함수: test_exception_location_is_collector_and_traceback_keeps_origin", content)
        self.assertIn(f"라인: {line}\n", content)
        self.assertIn(f"line {fail.__code__.co_firstlineno + 1}, in fail", content)
        self.assertIn("ValueError: origin failure", content)

    async def test_without_traceback_location_is_collection_call(self):
        for exc in (None, ValueError("not raised")):
            with self.mailer.request_scope(self.scope()):
                line = sys._getframe().f_lineno + 1
                collect_error_mail(category="MCP 호출", subject="실패 상태", exc=exc)
            content = self.sent.get_nowait()["content"]
            self.assertIn("발생위치:", content)
            self.assertIn(__file__, content)
            self.assertIn("함수: test_without_traceback_location_is_collection_call", content)
            self.assertIn(f"라인: {line}", content)

    async def test_critical_custom_title(self):
        with self.mailer.request_scope(self.scope()):
            collect_error_mail(category="배포및설정", subject="커스텀 제목",
                               stage="custom.stage", level=logging.CRITICAL)
        self.assertEqual(self.sent.get_nowait()["subject"],
                         "[CRITICAL][배포및설정] 커스텀 제목")

    async def test_concurrent_requests_without_request_id_are_isolated(self):
        async def run(session):
            with self.mailer.request_scope(self.scope(session)):
                self.collect(content=session)
                await asyncio.sleep(0)
                self.collect(content=session)
        await asyncio.gather(run("alpha-room"), run("beta-room"))
        self.assertEqual(self.sent.qsize(), 4)
        for _ in range(4):
            content = self.sent.get_nowait()["content"]
            self.assertNotEqual("alpha-room" in content, "beta-room" in content)

    async def test_exception_and_custom_content_are_sanitized(self):
        with self.mailer.request_scope(self.scope()):
            try:
                raise ValueError("Bearer mail-secret 900101-1234567")
            except ValueError as exc:
                self.collect(exc=exc, content="Authorization=Bearer mail-secret")
        content = self.sent.get_nowait()["content"]
        self.assertIn("Traceback", content)
        self.assertNotIn("mail-secret", content)
        self.assertNotIn("900101-1234567", content)

    async def test_same_exception_and_stage_are_not_duplicated(self):
        exc = ValueError("test")
        with self.mailer.request_scope(self.scope()):
            self.assertTrue(self.collect(exc=exc, stage="first"))
            self.assertFalse(self.collect(exc=exc, stage="first"))
            self.assertTrue(self.collect(exc=exc, stage="upper"))
        self.assertEqual(self.sent.qsize(), 2)
        for _ in range(2):
            self.assertIn("ValueError: test", self.sent.get_nowait()["content"])

    async def test_late_child_sends_immediately_with_inherited_identifiers(self):
        ready = asyncio.Event()
        async def late():
            await ready.wait()
            self.assertTrue(self.collect("late child"))
        with self.mailer.request_scope(self.scope()):
            self.collect()
            task = asyncio.create_task(late())
        ready.set()
        await task
        self.assertEqual(self.sent.qsize(), 2)

    async def test_sse_sends_before_first_yield_and_unhandled_exception_sends(self):
        app = ErrorMailFastAPI()
        app.state.error_mailer = self.mailer

        @app.get("/stream")
        async def stream():
            async def chunks():
                self.collect(stage="stream.first")
                self.assertEqual(self.sent.qsize(), 1)
                yield "data: first\n\n"
                self.collect(stage="stream.last")
                self.assertEqual(self.sent.qsize(), 2)
                yield "data: last\n\n"
            return StreamingResponse(chunks(), media_type="text/event-stream")

        @app.get("/fail")
        async def fail():
            self.collect(stage="mcp.execute")
            raise ValueError("failure")

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
        ) as client:
            response = await client.get("/stream")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(self.sent.qsize(), 2)
            self.sent.get_nowait()
            self.sent.get_nowait()
            response = await client.get("/fail")
            self.assertEqual(response.status_code, 500)
            self.assertEqual(self.sent.qsize(), 2)
            content = self.sent.get_nowait()["content"]
            self.assertIn("MCP 호출·응답 처리 실패", content)
            content = self.sent.get_nowait()["content"]
            self.assertIn("ValueError: failure", content)

    async def test_send_api_contract_and_no_retry_on_failure(self):
        self.response_status = 503
        with self.mailer.request_scope(self.scope()):
            self.assertFalse(self.collect(stage="mcp.execute"))
            self.assertEqual(len(self.requests), 1)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0].headers["Authorization"], "Bearer mail-secret")
        self.assertEqual(set(json.loads(self.requests[0].content)),
                         {"subject", "content", "user_id", "sender_email", "recipients"})

    async def test_transport_failure_preserves_original_exception(self):
        original = ValueError("business failure")
        with patch("app.error_mail.httpx.Client", side_effect=httpx.ConnectError("mail unavailable")):
            with self.assertRaises(ValueError) as caught:
                with self.mailer.request_scope(self.scope()):
                    try:
                        raise original
                    except ValueError as exc:
                        self.assertFalse(self.collect(exc=exc))
                        raise
        self.assertIs(caught.exception, original)

    async def test_employee_failed_return_is_explicitly_collected(self):
        from app.employee_context import enrich_user_context
        from unittest.mock import AsyncMock
        executor = AsyncMock()
        executor.execute.return_value = None
        with self.mailer.request_scope(self.scope()):
            with self.assertRaises(RuntimeError):
                await enrich_user_context(
                    user={"id": "employee-1"}, employee_id="employee-1",
                    session_id="room", thread_id="thread", request_context={},
                    executor=executor, settings=settings(),
                )
        payload = self.sent.get_nowait()
        self.assertIn("직원정보 조회 실패", payload["subject"])
        self.assertIn("RuntimeError:", payload["content"])
        self.assertIn("함수: enrich_user_context", payload["content"])

    async def test_real_mcp_executor_failure_sends_before_return(self):
        from app.mcp.client import GenosMcpToolExecutor
        from app.subagents.models import SubagentResult
        subagent = SubagentResult(
            agent_code="RP", prompt_version="test", scenario_code="S", scenario_name="테스트",
            detail_scenario_code="D", detail_scenario_name="테스트", parameters={},
        )
        for mode in ("rpc", "connection"):
            with self.subTest(mode=mode):
                def respond(request):
                    if mode == "connection":
                        raise httpx.ConnectError("test connection failure", request=request)
                    return httpx.Response(200, json={"jsonrpc": "2.0", "id": "1",
                                                    "error": {"code": -32000, "message": "failed"}})
                executor = GenosMcpToolExecutor(settings(
                    mcp_backend="http", mcp_id=1, mcp_bearer_token="mcp-secret"
                ))
                await executor._http_client.aclose()
                executor._http_client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
                try:
                    with self.mailer.request_scope(self.scope()):
                        result = await executor.execute(
                            subagent=subagent, employee_id="employee", session_id="room",
                            thread_id="thread", tool_name="tool", arguments={},
                        )
                    self.assertFalse(result.succeeded)
                    self.assertEqual(result.outcome, "ERROR")
                    self.assertGreaterEqual(self.sent.qsize(), 1)
                    while not self.sent.empty():
                        payload = self.sent.get_nowait()
                        self.assertIn("MCP 호출·응답 처리 실패", payload["subject"])
                        self.assertIn("traceback 에러로그:", payload["content"])
                finally:
                    await executor.aclose()


class ErrorMailSettingsTests(unittest.TestCase):
    def test_encrypted_mail_token_uses_independent_decryptor(self):
        with patch.dict(os.environ, {
            "ERROR_MAIL_TOKEN_CIPHER": "cipher-value", "DAMO_DECRYPT_URL": "https://decrypt.test/api",
        }, clear=True):
            with patch("app.error_mail_settings.decrypt_secret", return_value="decrypted-token") as decrypt:
                loaded = ErrorMailSettings.from_env()
        self.assertEqual(loaded.error_mail_token, "decrypted-token")
        decrypt.assert_called_once_with("https://decrypt.test/api", "cipher-value")

    def test_mail_decryption_failure_does_not_send_or_reenter(self):
        with patch.dict(os.environ, {"ERROR_MAIL_TOKEN_CIPHER": "cipher-value"}, clear=True):
            with patch("app.error_mail_settings.decrypt_secret", side_effect=ValueError("secret")) as decrypt:
                with patch("app.error_mail.notify_bootstrap_error") as notify:
                    with patch("app.error_mail.httpx.Client") as client:
                        with self.assertRaisesRegex(ValueError, "메일 인증 토큰 복호화"):
                            ErrorMailSettings.from_env()
        decrypt.assert_called_once()
        notify.assert_not_called()
        client.assert_not_called()

    def test_mail_token_plain_and_cipher_are_mutually_exclusive(self):
        with patch.dict(os.environ, {"ERROR_MAIL_TOKEN": "plain", "ERROR_MAIL_TOKEN_CIPHER": "cipher"}, clear=True):
            with patch("app.error_mail_settings.decrypt_secret") as decrypt:
                with self.assertRaises(ValueError):
                    ErrorMailSettings.from_env()
        decrypt.assert_not_called()

    def test_bearer_is_added_once_for_plain_or_prefixed_token(self):
        for raw in ("token", "Bearer token", "bearer token", "Bearer Bearer token"):
            with self.subTest(token=raw):
                self.assertEqual(ErrorMailer(settings(error_mail_token=raw))._authorization, "Bearer token")

    def test_five_environment_variables(self):
        with patch.dict(os.environ, {
            "MCP_BACKEND": "mock", "ERROR_MAIL_API_URL": "https://mail.example.test/send",
            "ERROR_MAIL_TOKEN": "Bearer env-secret", "ERROR_MAIL_USER_ID": "mail-user",
            "ERROR_MAIL_SENDER_EMAIL": "sender@example.test",
            "ERROR_MAIL_RECIPIENTS": "ops@example.test, dev@example.test",
        }, clear=True):
            loaded = Settings.from_env()
        self.assertEqual(loaded.error_mail_recipients, ("ops@example.test", "dev@example.test"))
        self.assertTrue(ErrorMailer(loaded).enabled)
        self.assertNotIn("env-secret", repr(loaded))

    def test_missing_configuration_disables_and_partial_configuration_is_rejected(self):
        disabled = settings(error_mail_api_url="", error_mail_token="", error_mail_user_id="",
                            error_mail_sender_email="", error_mail_recipients=())
        self.assertFalse(ErrorMailer(disabled).enabled)
        with self.assertRaises(ValueError):
            ErrorMailer(settings(error_mail_token=""))


class StartupErrorMailTests(unittest.IsolatedAsyncioTestCase):
    async def test_mail_cipher_is_decrypted_once_during_app_bootstrap(self):
        from app.api import create_app
        env = self.mail_env()
        env.pop("ERROR_MAIL_TOKEN")
        env["ERROR_MAIL_TOKEN_CIPHER"] = "encrypted-mail-token"
        env["DAMO_DECRYPT_URL"] = "https://decrypt.test/api"
        calls = []
        factory = httpx.Client
        def respond(request):
            calls.append(request)
            return httpx.Response(200)
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(respond), **kwargs)
        with patch.dict(os.environ, env, clear=True):
            with patch("app.error_mail_settings.decrypt_secret", return_value="decrypted-token") as decrypt:
                with patch("app.error_mail.httpx.Client", side_effect=client):
                    with self.assertRaisesRegex(ValueError, "MCP_ID"):
                        create_app()
        decrypt.assert_called_once()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].headers["Authorization"], "Bearer decrypted-token")

    async def test_bootstrap_notification_reentry_is_skipped(self):
        calls = 0
        def reenter():
            nonlocal calls
            calls += 1
            notify_bootstrap_error(ValueError("nested"))
            raise ValueError("mail settings failed")
        with patch("app.error_mail.ErrorMailSettings.from_env", side_effect=reenter):
            notify_bootstrap_error(ValueError("initial"))
        self.assertEqual(calls, 1)

    async def test_custom_bootstrap_subject_content_and_explicit_mailer(self):
        calls = []
        factory = httpx.Client
        def respond(request):
            calls.append(request)
            return httpx.Response(200)
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(respond), **kwargs)
        mailer = ErrorMailer(settings())
        with patch("app.error_mail.httpx.Client", side_effect=client):
            notify_bootstrap_error(
                ValueError("test failure"), mailer=mailer,
                subject="복호화 실패\n알림",
                content="토큰 복호화 단계 실패. Authorization=Bearer mail-secret",
            )
            mailer.notify_startup_failure(RuntimeError("later startup failure"))
        self.assertEqual(len(calls), 1)
        payload = json.loads(calls[0].content)
        self.assertEqual(payload["subject"], "[CRITICAL][배포및설정] 복호화 실패 알림")
        self.assertIn("토큰 복호화 단계 실패", payload["content"])
        self.assertNotIn("mail-secret", payload["content"])

    async def test_decrypt_fallback_and_later_startup_failure_send_one_custom_mail(self):
        from app.config import decrypt_key
        original = RuntimeError("later initialization failed")
        @startup_error_mail
        def initialize():
            self.assertEqual(decrypt_key("", "cipher-sensitive"), "cipher-sensitive")
            raise original
        calls = []
        factory = httpx.Client
        def respond(request):
            calls.append(request)
            return httpx.Response(200)
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(respond), **kwargs)
        with patch.dict(os.environ, self.mail_env(), clear=True):
            with patch("app.error_mail.httpx.Client", side_effect=client):
                with self.assertRaises(RuntimeError) as caught:
                    initialize()
        self.assertIs(caught.exception, original)
        self.assertEqual(len(calls), 1)
        payload = json.loads(calls[0].content)
        self.assertEqual(payload["subject"], "[CRITICAL][배포및설정] 필수 설정값 복호화 실패")
        self.assertIn("GenOS 인증 토큰 복호화", payload["content"])
        self.assertNotIn("cipher-sensitive", payload["content"])

    async def test_invalid_mail_configuration_preserves_decrypt_fallback(self):
        from app.config import decrypt_key
        with patch.dict(os.environ, {"ERROR_MAIL_TOKEN": "only-one-setting"}, clear=True):
            self.assertEqual(decrypt_key("", "original-value"), "original-value")

    def mail_env(self):
        return {
            "ERROR_MAIL_API_URL": "https://mail.example.test/send",
            "ERROR_MAIL_TOKEN": "Bearer startup-secret", "ERROR_MAIL_USER_ID": "mail-user",
            "ERROR_MAIL_SENDER_EMAIL": "sender@example.test",
            "ERROR_MAIL_RECIPIENTS": "ops@example.test",
        }

    async def test_missing_required_business_environment_still_sends_one_mail(self):
        from app.api import create_app
        requests = []
        def respond(request):
            requests.append(request)
            return httpx.Response(200)
        factory = httpx.Client
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(respond), **kwargs)
        with patch.dict(os.environ, self.mail_env(), clear=True):
            # 메일 설정만 읽으므로 업무용 MCP_ID가 없어도 메일러를 생성한다.
            self.assertTrue(ErrorMailer(ErrorMailSettings.from_env()).enabled)
            with patch("app.error_mail.httpx.Client", side_effect=client):
                with self.assertRaisesRegex(ValueError, "MCP_ID"):
                    create_app()
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0].headers["Authorization"], "Bearer startup-secret")
        payload = json.loads(requests[0].content)
        self.assertEqual(payload["subject"], "[CRITICAL][배포및설정] 서비스 필수 초기화 실패")
        self.assertNotIn("startup-secret", payload["content"])

    async def test_failed_notification_does_not_replace_original_error_or_retry(self):
        original = ValueError("business configuration failure")
        @startup_error_mail
        def fail():
            raise original
        calls = []
        factory = httpx.Client
        def respond(request):
            calls.append(request)
            return httpx.Response(503)
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(respond), **kwargs)
        with patch.dict(os.environ, self.mail_env(), clear=True):
            with patch("app.error_mail.httpx.Client", side_effect=client):
                with self.assertRaises(ValueError) as caught:
                    line = sys._getframe().f_lineno + 1
                    fail()
        self.assertIs(caught.exception, original)
        self.assertEqual(len(calls), 1)
        content = json.loads(calls[0].content)["content"]
        self.assertIn("발생위치:", content)
        self.assertIn(__file__, content)
        self.assertIn("함수: test_failed_notification_does_not_replace_original_error_or_retry", content)
        self.assertIn(f"라인: {line}\n", content)
        self.assertIn("in fail", content)

    async def test_successful_bootstrap_reuses_mailer_and_does_not_notify(self):
        @startup_error_mail
        def build(*, settings):
            return bootstrap_error_mailer(settings)
        with patch("app.error_mail.httpx.Client") as client:
            mailer = build(settings=settings())
        self.assertTrue(mailer.enabled)
        client.assert_not_called()

    async def test_lifespan_startup_failure_sends_once(self):
        @asynccontextmanager
        async def lifespan(app):
            raise RuntimeError("graph init failed")
            yield
        app = ErrorMailFastAPI(lifespan=lifespan)
        mailer = ErrorMailer(settings())
        app.state.error_mailer = mailer
        calls = []
        factory = httpx.Client
        def respond(request):
            calls.append(request)
            return httpx.Response(200)
        def client(**kwargs):
            return factory(transport=httpx.MockTransport(respond), **kwargs)
        async def receive():
            return {"type": "lifespan.startup"}
        async def send(message):
            pass
        with patch("app.error_mail.httpx.Client", side_effect=client):
            with self.assertRaises(RuntimeError):
                await app({"type": "lifespan"}, receive, send)
            await asyncio.to_thread(mailer.notify_startup_failure, RuntimeError("duplicate"))
        self.assertEqual(len(calls), 1)

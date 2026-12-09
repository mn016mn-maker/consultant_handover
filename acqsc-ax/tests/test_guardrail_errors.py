"""정책 차단과 검사 장애의 분리 및 fail-closed 동작 검증."""
import unittest
import httpx
from app.guardrail import BastionGuardianClient, GuardrailContext, GuardrailUnavailableError
from app.api import (
    SAFE_GUARDRAIL_ERROR_MESSAGE, _processing_failure_message,
    _safe_error_fallback, _guard_output_text,
)

CONTEXT = GuardrailContext(trace_id="t", session_id="s", user_id="u")

class GuardrailErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_transport_and_bad_responses_are_errors_not_blocks(self):
        for kind in ("timeout", "http", "json", "schema"):
            with self.subTest(kind=kind):
                async def handler(request):
                    if kind == "timeout":
                        raise httpx.ReadTimeout("timeout", request=request)
                    if kind == "http":
                        return httpx.Response(503)
                    if kind == "json":
                        return httpx.Response(200, text="not-json")
                    return httpx.Response(200, json={"action": "UNKNOWN"})
                async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
                    client = BastionGuardianClient(base_url="https://example.test", endpoint_path="guard",
                        api_key="test", timeout_seconds=1, fail_open=False, http_client=http)
                    with self.assertRaises(GuardrailUnavailableError):
                        await client.process_text("input", role="user", process_type="INPUT", context=CONTEXT)
                    with self.assertRaises(GuardrailUnavailableError):
                        await _guard_output_text("unverified answer", guardrail_client=client, context=CONTEXT)
                    fallback = await _safe_error_fallback("generic", guardrail_client=client, context=CONTEXT)
                    self.assertEqual(fallback, SAFE_GUARDRAIL_ERROR_MESSAGE)

    async def test_real_block_and_explicit_fail_open_keep_their_contract(self):
        async def blocked(request):
            return httpx.Response(200, json={"action": "BLOCK"})
        async def failure(request):
            raise httpx.ReadTimeout("timeout", request=request)
        for handler, fail_open in ((blocked, False), (failure, True)):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
                client = BastionGuardianClient(base_url="https://example.test", endpoint_path="guard",
                    api_key="test", timeout_seconds=1, fail_open=fail_open, http_client=http)
                decision = await client.process_text("input", role="user", process_type="INPUT", context=CONTEXT)
                self.assertEqual(decision.allowed, fail_open)
                self.assertEqual(decision.action, "PASS" if fail_open else "BLOCK")

    def test_wrapped_storage_failure_is_identified_as_guardrail_error(self):
        try:
            try:
                raise GuardrailUnavailableError("unavailable")
            except GuardrailUnavailableError as cause:
                raise RuntimeError("Redis wrapper") from cause
        except RuntimeError as exc:
            self.assertEqual(_processing_failure_message(exc), SAFE_GUARDRAIL_ERROR_MESSAGE)

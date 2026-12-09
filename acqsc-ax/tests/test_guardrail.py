"""Bastion Guardian 계약과 출력 스트리밍 보안 경계 테스트."""

import json
import unittest

import httpx

from app.api import (
    _guard_langfuse_business_metadata,
    _original_text_if_guardrail_allowed,
)
from app.guardrail import (
    BastionGuardianClient,
    GuardrailContext,
    GuardrailDecision,
    GuardrailUnavailableError,
    parse_guardrail_response,
    restore_output_person_names,
    restore_output_sensitive_values,
)


class GuardrailResponseTests(unittest.TestCase):
    def test_regular_input_and_output_use_original_text_when_mask_is_allowed(self) -> None:
        decision = GuardrailDecision("MASK", "[PERSON_NAME_1]", True)

        self.assertEqual(
            _original_text_if_guardrail_allowed("홍길동", decision),
            "홍길동",
        )

    def test_regular_input_and_output_drop_original_text_when_blocked(self) -> None:
        decision = GuardrailDecision("BLOCK", None, True)

        self.assertIsNone(
            _original_text_if_guardrail_allowed("차단할 원문", decision)
        )

    def test_pass_uses_original_content(self) -> None:
        decision = parse_guardrail_response(
            {"action": "PASS", "input_results": []},
            original="원문",
        )
        self.assertEqual(decision.action, "PASS")
        self.assertEqual(decision.processed_content, "원문")

    def test_mask_uses_processed_content(self) -> None:
        decision = parse_guardrail_response(
            {
                "action": "MASK",
                "input_results": [
                    {
                        "index": 0,
                        "type": "text",
                        "action": "MASK",
                        "processed_content": "[PHONE_NUMBER_1]",
                    }
                ],
            },
            original="010-1234-5678",
        )
        self.assertEqual(decision.action, "MASK")
        self.assertEqual(decision.processed_content, "[PHONE_NUMBER_1]")

    def test_block_never_returns_original_content(self) -> None:
        decision = parse_guardrail_response(
            {"action": "BLOCK", "input_results": [None]},
            original="차단 대상",
        )
        self.assertEqual(decision.action, "BLOCK")
        self.assertIsNone(decision.processed_content)

    def test_common_error_envelope_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "BAD_REQUEST"):
            parse_guardrail_response(
                {
                    "ok": False,
                    "error": {
                        "code": "BAD_REQUEST",
                        "message": "잘못된 요청",
                        "details": "상세",
                    },
                },
                original="원문",
            )

    def test_only_person_name_masks_are_restored(self) -> None:
        payload = _person_name_mask_payload()

        restored, count = restore_output_person_names(
            "이름은 [PERSON_NAME_1], 담당자는 PERSON_NAME_2, "
            "전화는 [PHONE_NUMBER_1]입니다.",
            payload,
        )

        self.assertEqual(
            restored,
            "이름은 황재식, 담당자는 김민경, 전화는 [PHONE_NUMBER_1]입니다.",
        )
        self.assertEqual(count, 2)

    def test_conflicting_person_name_mapping_is_not_restored(self) -> None:
        payload = _person_name_mask_payload()
        duplicated = payload["input_results"][0]["results"][0]["detected_items"]
        duplicated.append(
            {
                "rule_type": "ner",
                "rule_id": 0,
                "rule_name": "개인 이름 (한국)",
                "mask_word": "PERSON_NAME_1",
                "matched_text": "다른이름",
            }
        )

        restored, count = restore_output_person_names("[PERSON_NAME_1]", payload)

        self.assertEqual(restored, "[PERSON_NAME_1]")
        self.assertEqual(count, 0)

    def test_output_restores_name_bank_account_and_address_only(self) -> None:
        payload = _person_name_mask_payload()
        detected_items = payload["input_results"][0]["results"][0]["detected_items"]
        detected_items.extend(
            [
                {
                    "rule_type": "regex",
                    "rule_name": "계좌번호",
                    "mask_word": "BANK_ACCOUNT_1",
                    "matched_text": "123-456-789012",
                },
                {
                    "rule_type": "ner",
                    "rule_name": "주소",
                    "mask_word": "ADDRESS_1",
                    "matched_text": "서울특별시 중구 세종대로 110",
                },
            ]
        )

        restored, counts = restore_output_sensitive_values(
            "[PERSON_NAME_1] [BANK_ACCOUNT_1] [ADDRESS_1] [PHONE_NUMBER_1]",
            payload,
        )

        self.assertEqual(
            restored,
            "황재식 123-456-789012 서울특별시 중구 세종대로 110 [PHONE_NUMBER_1]",
        )
        self.assertEqual(
            counts,
            {"PERSON_NAME": 1, "BANK_ACCOUNT": 1, "ADDRESS": 1},
        )


class BastionGuardianClientTests(unittest.IsolatedAsyncioTestCase):
    def test_missing_api_key_rejects_client_before_http_initialization(self) -> None:
        from unittest.mock import patch

        for api_key in (None, "", "   ", "\t\n"):
            for fail_open in (False, True):
                with self.subTest(api_key=repr(api_key), fail_open=fail_open):
                    with patch("app.guardrail.httpx.AsyncClient") as http_client:
                        with self.assertRaisesRegex(ValueError, "AI_GUARDRAIL_API_KEY"):
                            BastionGuardianClient(
                                base_url="https://example.test",
                                endpoint_path="/v1/huard/api",
                                api_key=api_key,
                                timeout_seconds=1,
                                fail_open=fail_open,
                            )
                        http_client.assert_not_called()

    async def test_api_request_contract_and_mask_response(self) -> None:
        captured: dict = {}

        async def handler(request: httpx.Request) -> httpx.Response:
            captured["header"] = request.headers.get(
                "X-Starfort-Guard-Api-Key"
            )
            captured["payload"] = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "action": "MASK",
                    "input_results": [
                        {"index": 0, "processed_content": "마스킹 결과"}
                    ],
                },
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = BastionGuardianClient(
                base_url="https://example.test",
                endpoint_path="/v1/huard/api",
                api_key="secret-key",
                timeout_seconds=1,
                fail_open=False,
                http_client=http_client,
            )
            decision = await client.process_text(
                "원문",
                role="assistant",
                process_type="OUTPUT",
                context=_context(),
            )

        self.assertEqual(captured["header"], "secret-key")
        self.assertEqual(captured["payload"]["processType"], "OUTPUT")
        self.assertEqual(captured["payload"]["messages"][0]["role"], "assistant")
        self.assertEqual(
            captured["payload"]["messages"][0]["content"],
            [{"type": "text", "text": "원문"}],
        )
        self.assertEqual(decision.processed_content, "마스킹 결과")

    async def test_error_envelope_is_fail_closed(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"ok": False, "error": {"code": "BAD_REQUEST"}},
            )

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = BastionGuardianClient(
                base_url="https://example.test",
                endpoint_path="/v1/huard/api",
                api_key="secret-key",
                timeout_seconds=1,
                fail_open=False,
                http_client=http_client,
            )
            with self.assertRaises(GuardrailUnavailableError) as raised:
                await client.process_text(
                    "노출하면 안 되는 원문",
                    role="assistant",
                    process_type="OUTPUT",
                    context=_context(),
                )
            self.assertIsInstance(raised.exception.__cause__, ValueError)

    async def test_final_output_restores_all_masks(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_person_name_mask_payload())

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = BastionGuardianClient(
                base_url="https://example.test",
                endpoint_path="/v1/huard/api",
                api_key="secret-key",
                timeout_seconds=1,
                fail_open=False,
                http_client=http_client,
            )
            decision = await client.process_text(
                "내 이름은 황재식이고 연락처는 010-1234-5678입니다.",
                role="assistant",
                process_type="OUTPUT",
                context=_context(restore_masked_categories=["*"]),
            )

        self.assertEqual(decision.action, "MASK")
        self.assertEqual(
            decision.processed_content,
            "내 이름은 황재식 입니다. 내 이름은 김민경 입니다. "
            "연락처는 010-1234-5678입니다.",
        )
        self.assertEqual(decision.restored_person_name_count, 2)
        self.assertEqual(decision.restored_mask_count, 3)

    async def test_langfuse_metadata_output_keeps_person_names_masked(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=_person_name_mask_payload())

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = BastionGuardianClient(
                base_url="https://example.test",
                endpoint_path="/v1/huard/api",
                api_key="secret-key",
                timeout_seconds=1,
                fail_open=False,
                http_client=http_client,
            )
            decision = await client.process_text(
                '{"finalAnswer":"황재식님의 답변"}',
                role="assistant",
                process_type="OUTPUT",
                context=GuardrailContext(
                    trace_id="trace",
                    session_id="session",
                    user_id="user",
                    metadata={"retain_masked_content": True},
                ),
            )

        self.assertEqual(decision.action, "MASK")
        self.assertIn("[PERSON_NAME_1]", decision.processed_content or "")
        self.assertNotIn("황재식", decision.processed_content or "")
        self.assertEqual(decision.restored_person_name_count, 0)

    async def test_langfuse_metadata_skips_guardrail_even_when_enabled(self) -> None:
        class PassThroughClient:
            enabled = True

            async def process_text(self, content, **kwargs):
                raise AssertionError("Langfuse 저장용 가드레일을 호출하면 안 됩니다.")

        guarded = await _guard_langfuse_business_metadata(
            {"originalQuestion": "보호해야 할 원문"},
            guardrail_client=PassThroughClient(),
            context=_context(),
        )

        self.assertEqual(guarded, {"originalQuestion": "보호해야 할 원문"})

    async def test_initial_input_restores_address_only(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            payload = _person_name_mask_payload()
            payload["input_results"][0]["processed_content"] = (
                "[PERSON_NAME_1] [ADDRESS_1] [PHONE_NUMBER_1]"
            )
            payload["input_results"][0]["results"][0]["detected_items"].append(
                {
                    "rule_type": "ner",
                    "rule_name": "주소",
                    "mask_word": "ADDRESS_1",
                    "matched_text": "서울특별시 중구 세종대로 110",
                }
            )
            return httpx.Response(200, json=payload)

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler)
        ) as http_client:
            client = BastionGuardianClient(
                base_url="https://example.test",
                endpoint_path="/v1/huard/api",
                api_key="secret-key",
                timeout_seconds=1,
                fail_open=False,
                http_client=http_client,
            )
            decision = await client.process_text(
                "황재식의 서울특별시 중구 주소와 전화번호",
                role="user",
                process_type="INPUT",
                context=_context(restore_masked_categories=["ADDRESS"]),
            )

        self.assertIn("[PERSON_NAME_1]", decision.processed_content or "")
        self.assertIn("서울특별시 중구 세종대로 110", decision.processed_content or "")
        self.assertIn("[PHONE_NUMBER_1]", decision.processed_content or "")
        self.assertEqual(decision.restored_person_name_count, 0)


def _context(
    surface: str = "test",
    *,
    restore_masked_categories: list[str] | None = None,
) -> GuardrailContext:
    metadata = {"surface": surface}
    if restore_masked_categories is not None:
        metadata["restore_masked_categories"] = restore_masked_categories
    return GuardrailContext(
        trace_id="trace-1",
        session_id="session-1",
        user_id="user-1",
        metadata=metadata,
        tags=("test",),
    )


def _person_name_mask_payload() -> dict:
    """이름과 전화번호가 함께 MASK된 고객사 응답 예시."""

    return {
        "action": "MASK",
        "input_results": [
            {
                "index": 0,
                "type": "text",
                "action": "MASK",
                "processed_content": (
                    "내 이름은 [PERSON_NAME_1] 입니다. "
                    "내 이름은 [PERSON_NAME_2] 입니다. "
                    "연락처는 [PHONE_NUMBER_1]입니다."
                ),
                "results": [
                    {
                        "policy_name": "PII_Default",
                        "policy_type": "PII",
                        "action": "MASK",
                        "detected_items": [
                            {
                                "rule_type": "ner",
                                "rule_id": 0,
                                "rule_name": "개인 이름 (한국)",
                                "mask_word": "PERSON_NAME_1",
                                "matched_text": "황재식",
                            },
                            {
                                "rule_type": "ner",
                                "rule_id": 0,
                                "rule_name": "개인 이름 (한국)",
                                "mask_word": "PERSON_NAME_2",
                                "matched_text": "김민경",
                            },
                            {
                                "rule_type": "regex",
                                "rule_id": 1,
                                "rule_name": "전화번호",
                                "mask_word": "PHONE_NUMBER_1",
                                "matched_text": "010-1234-5678",
                            },
                        ],
                    }
                ],
            }
        ],
    }


if __name__ == "__main__":
    unittest.main()

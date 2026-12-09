"""개발 목업용 함수 추적 이벤트의 보안 경계와 오류 정보를 검증한다."""

import unittest

from app.observability import (
    developer_trace_context,
    error_code_for_exception,
    timed,
)


@timed("테스트 성공 단계")
async def _successful_step() -> str:
    return "ok"


@timed("테스트 실패 단계")
async def _failing_step() -> None:
    raise ValueError("잘못된 테스트 입력")


class DeveloperTraceTests(unittest.IsolatedAsyncioTestCase):
    def test_error_code_preserves_acronym_as_one_word(self) -> None:
        api_connection_error_type = type("APIConnectionError", (Exception,), {})
        self.assertEqual(
            error_code_for_exception(api_connection_error_type()),
            "API_CONNECTION_ERROR",
        )

    async def test_trace_context_records_function_source_and_phases(self) -> None:
        records: list[dict] = []

        with developer_trace_context(records.append):
            result = await _successful_step()

        self.assertEqual(result, "ok")
        self.assertEqual([item["phase"] for item in records], ["STARTED", "COMPLETED"])
        self.assertEqual(records[0]["stage"], "테스트 성공 단계")
        self.assertEqual(records[0]["source"]["function"], "_successful_step")
        self.assertTrue(records[0]["source"]["file"].endswith("test_developer_trace.py"))

    async def test_failed_trace_contains_stable_error_code_and_hint(self) -> None:
        records: list[dict] = []

        with developer_trace_context(records.append):
            with self.assertRaisesRegex(ValueError, "잘못된 테스트 입력"):
                await _failing_step()

        failed = records[-1]
        self.assertEqual(failed["phase"], "FAILED")
        self.assertEqual(failed["error"]["code"], "VALUE_ERROR")
        self.assertEqual(failed["error"]["type"], "ValueError")
        self.assertIn("test_developer_trace.py", failed["customizationHint"])

    async def test_trace_is_disabled_without_explicit_context(self) -> None:
        self.assertEqual(await _successful_step(), "ok")



if __name__ == "__main__":
    unittest.main()

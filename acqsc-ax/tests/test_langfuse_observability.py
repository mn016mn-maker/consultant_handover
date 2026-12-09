"""Langfuse 4.14.0 no-op 래퍼의 계층·비식별화·종료 계약을 검증한다."""

from contextlib import contextmanager
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from app import observability


class _FakeObservation:
    def __init__(self, kind: str, values: dict) -> None:
        self.kind = kind
        self.values = values
        self.updates: list[dict] = []
        self.ended = False

    def update(self, **values) -> None:
        self.updates.append(values)

    def end(self) -> None:
        self.ended = True


class _FakeObservationContext:
    def __init__(self, observation: _FakeObservation) -> None:
        self.observation = observation

    def __enter__(self) -> _FakeObservation:
        return self.observation

    def __exit__(self, exc_type, exc, tb) -> None:
        del exc_type, exc, tb
        self.observation.end()


class _FakeLangfuseClient:
    def __init__(self) -> None:
        self.current: list[_FakeObservation] = []
        self.manual: list[_FakeObservation] = []
        self.events: list[_FakeObservation] = []

    def start_as_current_observation(self, **values):
        observation = _FakeObservation("current", values)
        self.current.append(observation)
        return _FakeObservationContext(observation)

    def start_observation(self, **values):
        observation = _FakeObservation("manual", values)
        self.manual.append(observation)
        return observation

    def create_event(self, **values):
        observation = _FakeObservation("event", values)
        observation.end()
        self.events.append(observation)
        return observation

    def auth_check(self) -> bool:
        return True


@contextmanager
def _fake_propagate_attributes(**values):
    yield values


class LangfuseObservabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = _FakeLangfuseClient()
        self.propagate = Mock(side_effect=_fake_propagate_attributes)
        self.patchers = [
            patch.object(observability, "_LANGFUSE_CLIENT", self.client),
            patch.object(observability, "_LANGFUSE_ENABLED", True),
            patch.object(
                observability,
                "_LANGFUSE_PROPAGATE_ATTRIBUTES",
                self.propagate,
            ),
            patch.object(observability, "_LANGFUSE_PROJECT_CODE", "acqsc"),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()

    def test_requirement_pins_exact_sdk_version(self) -> None:
        requirements = Path("requirements.txt").read_text(encoding="utf-8")
        self.assertIn("langfuse==4.14.0", requirements.splitlines())

    def test_configure_langfuse_accepts_only_documented_sdk_version(self) -> None:
        fake_module = SimpleNamespace(
            Langfuse=lambda **kwargs: self.client,
            propagate_attributes=_fake_propagate_attributes,
        )
        with patch.dict(
            sys.modules,
            {"langfuse": fake_module},
        ), patch.object(
            observability.importlib.metadata,
            "version",
            return_value="4.14.0",
        ):
            status = observability.configure_langfuse(
                enabled=True,
                host="http://langfuse.internal:3000",
                public_key="pk-lf-test",
                secret_key="sk-lf-test",
                auth_check_on_startup=True,
                project_code="acqsc",
            )

        self.assertTrue(status["enabled"])
        self.assertEqual(status["requiredSdkVersion"], "4.14.0")

    def test_request_trace_propagates_raw_user_id_without_question_content(self) -> None:
        with observability.langfuse_request_trace(
            request_id="acqsc:req-1",
            session_id="session-1",
            thread_id="thread-1",
            user_id="K3003980",
            endpoint="acqsc",
            frontend_agent_code="RP",
            is_hitl_continuation=False,
            input_guardrail_action="MASK",
            input_length=27,
        ) as trace:
            observability.finish_langfuse_trace(
                trace,
                status="PASS",
                duration_seconds=1.23456,
                agent_code="RP",
                scenario_codes=["CITY_GAS_AUTOPAY_GUIDE"],
                answer_length=55,
            )

        self.assertEqual(self.propagate.call_args.kwargs["user_id"], "K3003980")
        self.assertEqual(len(self.client.current), 1)
        root = self.client.current[0]
        self.assertEqual(root.values["name"], "acqsc.chat")
        self.assertEqual(root.values["input"]["messageLength"], 27)
        serialized = repr((root.values, root.updates))
        self.assertNotIn("K3003980", serialized)
        self.assertNotIn("사용자 질문 원문", serialized)
        self.assertTrue(root.ended)

    def test_final_trace_records_requested_business_metadata(self) -> None:
        with observability.langfuse_request_trace(
            request_id="req-business",
            session_id="session-business",
            thread_id="thread-business",
            user_id="employee-business",
            endpoint="acqsc",
            frontend_agent_code=None,
            is_hitl_continuation=False,
            input_guardrail_action="PASS",
            input_length=8,
        ) as trace:
            observability.finish_langfuse_trace(
                trace,
                status="PASS",
                duration_seconds=0.25,
                business_metadata={
                    "originalQuestion": "이번달 실적",
                    "refinedQuestion": "2026년 9월 실적",
                    "subagent": {"code": "PERFORMANCE_FEE", "name": "실적·수수료"},
                    "scenarios": [{"detailScenarioCode": "PERFORMANCE_SUMMARY_TOTAL"}],
                    "mcpToolsAndPayloads": [
                        {"toolName": "performance", "requestPayload": {"month": "202609"}}
                    ],
                    "ragDocumentIds": ["doc-1"],
                    "finalAnswer": "2026년 9월 실적입니다.",
                    "stageTimings": [{"stageCode": "MASTER", "elapsedSeconds": 0.012}],
                },
            )

        metadata = self.client.current[0].updates[-1]["metadata"]
        self.assertEqual(metadata["originalQuestion"], "이번달 실적")
        self.assertEqual(metadata["refinedQuestion"], "2026년 9월 실적")
        self.assertEqual(metadata["subagent"]["name"], "실적·수수료")
        self.assertEqual(
            metadata["mcpToolsAndPayloads"][0]["requestPayload"]["month"],
            "202609",
        )
        self.assertEqual(metadata["ragDocumentIds"], ["doc-1"])
        self.assertEqual(metadata["finalAnswer"], "2026년 9월 실적입니다.")

    def test_user_info_is_raw_but_other_metadata_and_secrets_stay_protected(self) -> None:
        trace = _FakeObservation("current", {})
        user = {
            "id": "S123456", "name": "홍길동",
            "deptcode": "D01", "deptname": "영업부",
            "access_token": "must-not-store", "password": "must-not-store",
        }
        observability.finish_langfuse_trace(
            trace, status="PASS", duration_seconds=1.2,
            user_info=user,
            business_metadata={
                "originalQuestion": "S123456 실적",
                "access_token": "must-not-store",
                "stageTimings": [{"elapsedSeconds": 1.2}],
            },
        )
        metadata = trace.updates[-1]["metadata"]
        self.assertEqual(metadata["userInfo"], {
            "id": "S123456", "name": "홍길동",
            "deptcode": "D01", "deptname": "영업부",
        })
        self.assertNotIn("S123456", metadata["originalQuestion"])
        self.assertNotIn("must-not-store", repr(trace.updates))
        self.assertEqual(metadata["stageTimings"][0]["elapsedSeconds"], 1.2)
        self.assertEqual(user["access_token"], "must-not-store")

    def test_timed_function_becomes_child_stage_and_checkpoint_event(self) -> None:
        @observability.timed("테스트 업무 단계")
        def sample() -> str:
            observability.record_langfuse_checkpoint(
                {
                    "stageCode": "TEST_CHECKPOINT",
                    "stage": "테스트 분기",
                    "details": {"documents": ["비밀문서본문"]},
                }
            )
            return "ok"

        with observability.langfuse_request_trace(
            request_id="req-2",
            session_id="session-2",
            thread_id="thread-2",
            user_id="S123456",
            endpoint="acqsc",
            frontend_agent_code=None,
            is_hitl_continuation=False,
            input_guardrail_action="PASS",
            input_length=3,
        ):
            self.assertEqual(sample(), "ok")

        self.assertEqual(len(self.client.current), 2)
        stage = self.client.current[1]
        self.assertEqual(stage.values["name"], "stage.테스트 업무 단계")
        self.assertEqual(stage.updates[-1]["output"]["phase"], "COMPLETED")
        self.assertEqual(len(self.client.events), 1)
        event_text = repr(self.client.events[0].values)
        self.assertFalse(self.client.events[0].values["output"]["documents"]["contentRecorded"])
        self.assertIn("payload_omitted", event_text)

    def test_llm_callback_records_generation_usage_and_always_ends(self) -> None:
        callback = observability.create_llm_usage_callback(
            stage="master.intent_classification",
            model="test-model",
        )
        response = SimpleNamespace(
            llm_output={
                "token_usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 4,
                    "total_tokens": 14,
                }
            },
            generations=[],
        )

        with observability.langfuse_request_trace(
            request_id="req-3",
            session_id="session-3",
            thread_id="thread-3",
            user_id="U123456",
            endpoint="acqsc",
            frontend_agent_code=None,
            is_hitl_continuation=False,
            input_guardrail_action="PASS",
            input_length=4,
        ):
            callback.on_chat_model_start({}, [[]], run_id="llm-run-1")
            callback.on_llm_end(response, run_id="llm-run-1")

        self.assertEqual(len(self.client.manual), 1)
        generation = self.client.manual[0]
        self.assertEqual(generation.values["as_type"], "generation")
        self.assertEqual(generation.values["model"], "test-model")
        self.assertEqual(
            generation.updates[-1]["usage_details"],
            {"input": 10, "output": 4, "total": 14},
        )
        self.assertEqual(generation.updates[-1]["metadata"]["inputTokens"], 10)
        self.assertEqual(generation.updates[-1]["metadata"]["outputTokens"], 4)
        self.assertEqual(generation.updates[-1]["metadata"]["totalTokens"], 14)
        self.assertTrue(generation.ended)


    def _request(self):
        return observability.langfuse_request_trace(
            request_id="error-request", session_id="error-session",
            thread_id="error-thread", user_id="unit-user", endpoint="acqsc",
            frontend_agent_code=None, is_hitl_continuation=False,
            input_guardrail_action="PASS", input_length=1,
        )

    def test_request_error_keeps_full_chain_and_redacts_secrets(self):
        observation = _FakeObservation("current", {})
        try:
            try:
                raise TimeoutError("api_key=private-key " + "x" * 1600 + " END_MARKER")
            except TimeoutError as cause:
                raise RuntimeError("MCP 조회 실패") from cause
        except RuntimeError as exc:
            observability.finish_langfuse_trace(
                observation, status="ERROR", duration_seconds=1,
                exc=exc, error_stage="MCP 조회",
            )
        update = observation.updates[-1]
        error = update["metadata"]["error"]
        self.assertEqual(error["stage"], "MCP 조회")
        self.assertEqual(error["rootType"], "TimeoutError")
        self.assertIn("END_MARKER", error["traceback"])
        self.assertIn("RuntimeError: MCP 조회 실패", error["traceback"])
        self.assertGreater(len(error["traceback"]), 1600)
        self.assertNotIn("private-key", repr(update))
        self.assertNotIn("<잘림", error["traceback"])
        self.assertTrue(error["source"]["file"].endswith("test_langfuse_observability.py"))
        self.assertGreater(error["source"]["line"], 0)
        self.assertEqual(update["level"], "ERROR")

    def test_timed_sync_and_async_failures_identify_stage_and_source(self):
        @observability.timed("동기 MCP 단계")
        def sync_fail():
            raise ValueError("잘못된 응답")

        @observability.timed("비동기 가드레일 단계")
        async def async_fail():
            raise TimeoutError("검사 시간 초과")

        with self._request():
            with self.assertRaises(ValueError):
                sync_fail()
            with self.assertRaises(TimeoutError):
                asyncio.run(async_fail())
        for observation, stage, function in zip(
            self.client.current[1:],
            ["동기 MCP 단계", "비동기 가드레일 단계"],
            ["sync_fail", "async_fail"],
        ):
            update = observation.updates[-1]
            self.assertEqual(update["output"]["phase"], "FAILED")
            error = update["metadata"]["error"]
            self.assertEqual(error["stage"], stage)
            self.assertEqual(error["source"]["function"], function)
            self.assertIn(function, error["traceback"])
            self.assertTrue(observation.ended)

    def test_llm_error_records_stage_message_traceback_and_ends(self):
        callback = observability.create_llm_usage_callback(
            stage="master.query_refinement", model="test-model",
        )
        with self._request():
            callback.on_chat_model_start({}, [[]], run_id="failed-llm")
            try:
                raise TimeoutError("request timed out")
            except TimeoutError as exc:
                callback.on_llm_error(exc, run_id="failed-llm")
        generation = self.client.manual[0]
        update = generation.updates[-1]
        self.assertTrue(generation.ended)
        self.assertEqual(update["level"], "ERROR")
        self.assertEqual(update["metadata"]["error"]["stage"], "master.query_refinement")
        self.assertIn("request timed out", update["metadata"]["error"]["traceback"])
        self.assertIn("request timed out", update["status_message"])

    def test_unhandled_request_records_error_chain(self):
        with self.assertRaises(ValueError), self._request():
            raise ValueError("unhandled failure")
        error = self.client.current[0].updates[-1]["metadata"]["error"]
        self.assertEqual(error["stage"], "request.unhandled")
        self.assertIn("unhandled failure", error["traceback"])
        self.assertTrue(self.client.current[0].ended)

    def test_error_is_recorded_before_fallback_and_survives_finalization(self):
        with self._request() as observation:
            try:
                raise TimeoutError("initial failure")
            except TimeoutError as exc:
                observability.record_langfuse_error(observation, exc=exc, stage="output.guardrail")
                self.assertIn("initial failure", observation.updates[-1]["metadata"]["error"]["traceback"])
                observability.finish_langfuse_trace(
                    observation, status="ERROR", duration_seconds=1,
                    exc=exc, error_stage="output.guardrail",
                    business_metadata={"finalAnswer": "안내"},
                )
        update = observation.updates[-1]
        self.assertEqual(update["metadata"]["error"]["stage"], "output.guardrail")
        self.assertEqual(update["metadata"]["finalAnswer"], "안내")

    def test_error_recording_failure_does_not_interrupt_business(self):
        observation = Mock()
        observation.update.side_effect = RuntimeError("Langfuse unavailable")
        observability.record_langfuse_error(observation, exc=ValueError("original"), stage="MCP")
        observation.update.assert_called_once()
        self.assertIn("<잘림", observability.sanitize_log_text("x" * 1000))


if __name__ == "__main__":
    unittest.main()

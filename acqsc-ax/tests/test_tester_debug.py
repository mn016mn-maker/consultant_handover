"""Tester의 진단 전용 스트림과 기존 업무 SSE 격리를 검증한다."""

import asyncio
import json
import logging
import io
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from starlette.responses import JSONResponse, StreamingResponse

from app.observability import developer_trace_context, timed
from app.streaming import encode_sse
from app.tester_debug import TesterTrace, capture_tester_logs, capture_tester_error_logs, _TesterLogHandler


@timed("테스터 입력·결과 검사")
async def _detail_step(access_token, query):
    return {"agent_code": "RP", "access_token": access_token, "refined_query": query}


class TesterDebugTests(unittest.IsolatedAsyncioTestCase):
    async def test_pre_stream_error_preserves_prior_info_and_error_handler_logs(self):
        logger = logging.getLogger("tester.before-stream")
        old_level = logger.level
        logger.setLevel(logging.INFO)

        @capture_tester_logs
        async def endpoint(*, request):
            logger.info("직원 조회 이전 단계 완료")
            raise RuntimeError("조회 실패")

        @capture_tester_error_logs
        async def error_handler(request, exc):
            logger.error("직원 조회 실패")
            return JSONResponse({"error": {"message": "요청 처리 실패"}}, status_code=500)

        try:
            for path in ("/tester/chat", "/chat"):
                request = SimpleNamespace(url=SimpleNamespace(path=path),
                                          headers={"X-Debug-Trace": "true"}, state=SimpleNamespace())
                with self.assertRaises(RuntimeError) as error:
                    await endpoint(request=request)
                response = await error_handler(request, error.exception)
                payload = json.loads(response.body)
                self.assertEqual(response.status_code, 500)
                if path == "/tester/chat":
                    self.assertEqual([log["level"] for log in payload["tester_logs"]], ["INFO", "ERROR"])
                    self.assertIn("직원 조회 이전 단계 완료", payload["tester_logs"][0]["message"])
                else:
                    self.assertNotIn("tester_logs", payload)
        finally:
            logger.setLevel(old_level)

    async def test_error_fallback_sse_flushes_accumulated_logs_first(self):
        @capture_tester_logs
        async def endpoint(*, request):
            request.state.tester_trace.record_log({"level": "INFO", "message": "앞단계"})
            raise ValueError("실패")

        @capture_tester_error_logs
        async def error_handler(request, exc):
            return StreamingResponse(iter([encode_sse("token", "안내"), encode_sse("end", "[DONE]")]))

        request = SimpleNamespace(url=SimpleNamespace(path="/tester/chat"),
                                  headers={"X-Debug-Trace": "true"}, state=SimpleNamespace())
        with self.assertRaises(ValueError) as error:
            await endpoint(request=request)
        response = await error_handler(request, error.exception)
        frames = [json.loads(frame.removeprefix("data: ")) async for frame in response.body_iterator]
        self.assertEqual([frame["event"] for frame in frames], ["log", "token", "end"])

    def test_configured_log_format_and_source_are_preserved(self):
        logger = logging.getLogger("tester.custom.format")
        output = logging.StreamHandler(io.StringIO())
        output.setFormatter(logging.Formatter("%(levelname)s | %(filename)s:%(lineno)d | %(message)s"))
        logger.addHandler(output)
        record = logging.LogRecord(logger.name, logging.INFO, "example.py", 42,
                                   "조회 완료 | 건수=2\n추가 안내", (), None)
        records = []
        try:
            with patch("app.tester_debug._LOG_SINK") as context:
                context.get.return_value = SimpleNamespace(enabled=True, record_log=records.append)
                _TesterLogHandler().emit(record)
            self.assertEqual(records[0]["message"], output.format(record))
            self.assertIn("example.py:42", records[0]["message"])
            self.assertIn(" | 건수=2\n추가 안내", records[0]["message"])
        finally:
            logger.removeHandler(output)
            output.close()

    def test_broken_custom_formatter_does_not_discard_log(self):
        logger = logging.getLogger("tester.broken.format")
        handler = logging.StreamHandler(io.StringIO())
        handler.setFormatter(logging.Formatter("%(missing_custom_field)s %(message)s"))
        logger.addHandler(handler)
        records = []
        try:
            record = logging.LogRecord(logger.name, logging.INFO, "example.py", 12, "앞단계 완료", (), None)
            with patch("app.tester_debug._LOG_SINK") as context:
                context.get.return_value = SimpleNamespace(enabled=True, record_log=records.append)
                _TesterLogHandler().emit(record)
            self.assertEqual(len(records), 1)
            self.assertIn("앞단계 완료", records[0]["message"])
            self.assertIn("포맷터 적용 실패", records[0]["message"])
        finally:
            logger.removeHandler(handler)
            handler.close()

    async def test_logger_messages_are_request_scoped_before_and_during_stream(self):
        logger = logging.getLogger("tester.request.contract")
        old_level = logger.level
        logger.setLevel(logging.INFO)

        @capture_tester_logs
        async def endpoint(*, request, label):
            logger.info("request-start %s", label)
            async def source():
                await asyncio.sleep(0)
                logger.info("stream-answer %s access_token=private-token", label)
                yield encode_sse("token", label)
                yield encode_sse("end", "[DONE]")
            return request.state.tester_trace.stream(source())

        async def run(label, path="/tester/chat"):
            request = SimpleNamespace(url=SimpleNamespace(path=path),
                                      headers={"X-Debug-Trace": "true"},
                                      state=SimpleNamespace())
            source = await endpoint(request=request, label=label)
            return [json.loads(frame.removeprefix("data: ")) async for frame in source]

        try:
            first, second = await asyncio.gather(run("request-one"), run("request-two"))
            for frames, label, other in ((first, "request-one", "request-two"),
                                         (second, "request-two", "request-one")):
                logs = [frame["data"] for frame in frames if frame["event"] == "log"]
                self.assertEqual(len(logs), 2)
                self.assertIn("request-start", logs[0]["message"])
                self.assertIn("stream-answer", logs[1]["message"])
                self.assertIn(label, " ".join(log["message"] for log in logs))
                self.assertNotIn(other, " ".join(log["message"] for log in logs))
                self.assertNotIn("private-token", " ".join(log["message"] for log in logs))
                self.assertEqual(frames[-1]["event"], "end")
            normal = await run("normal", path="/chat")
            self.assertEqual([frame["event"] for frame in normal], ["token", "end"])
        finally:
            logger.setLevel(old_level)

    async def test_normal_stream_has_no_trace_even_if_record_called(self):
        trace = TesterTrace(False)
        trace.record({"stage": "hidden"})
        expected = [encode_sse("token", "답변"), encode_sse("end", "[DONE]")]
        async def source():
            for frame in expected:
                yield frame
        self.assertEqual([x async for x in trace.stream(source())], expected)

    async def test_debug_arrives_while_work_running_and_end_is_last(self):
        trace = TesterTrace(True)
        release = asyncio.Event()
        async def source():
            trace.record({"stage": "시작", "phase": "STARTED"})
            await release.wait()
            trace.record({"stage": "완료", "phase": "COMPLETED"})
            yield encode_sse("token", "답변")
            yield encode_sse("end", "[DONE]")
            trace.record({"stage": "종료 후 생략"})
        stream = trace.stream(source())
        first = await asyncio.wait_for(anext(stream), 1)
        self.assertIn('"event":"trace"', first)
        release.set()
        frames = [first] + [x async for x in stream]
        self.assertEqual(frames[-1], encode_sse("end", "[DONE]"))
        self.assertNotIn("종료 후 생략", "".join(frames))

    async def test_bounded_trace_queue_preserves_business_frames(self):
        trace = TesterTrace(True)
        for _ in range(600):
            trace.record({"stage": "반복"})
        async def source():
            yield encode_sse("token", "답변")
            yield encode_sse("end", "[DONE]")
        frames = [x async for x in trace.stream(source())]
        self.assertIn(encode_sse("token", "답변"), frames)
        self.assertEqual(frames[-1], encode_sse("end", "[DONE]"))
        self.assertIn("dropped", "".join(frames))

    async def test_disconnect_cancels_producer_without_hanging(self):
        trace = TesterTrace(True)
        closed = asyncio.Event()
        async def source():
            try:
                while True:
                    yield encode_sse("token", "x")
                    await asyncio.sleep(.001)
            finally:
                closed.set()
        stream = trace.stream(source())
        await anext(stream)
        await asyncio.wait_for(stream.aclose(), 1)
        self.assertTrue(closed.is_set())

    async def test_input_output_are_opt_in_and_secrets_are_masked(self):
        for enabled in (False, True):
            records = []
            with developer_trace_context(records.append, include_details=enabled):
                await _detail_step("private-access-value", "보험 RP 신청방법")
            self.assertEqual(records[0]["callId"], records[-1]["callId"])
            if enabled:
                self.assertEqual(records[0]["details"]["input"]["access_token"], "***")
                self.assertEqual(records[-1]["details"]["output"]["agent_code"], "RP")
                self.assertNotIn("private-access-value", json.dumps(records))
            else:
                self.assertNotIn("details", records[0])

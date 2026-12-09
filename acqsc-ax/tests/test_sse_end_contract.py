"""정상/BLOCK/오류 경로의 공통 SSE 종료 계약."""

import ast
import asyncio
import json
from pathlib import Path
import unittest

from app.api import _fallback_answer_frames, _fallback_sse_frames, _request_token_usage, _collect_stage_detail
from app.streaming import encode_sse


class SseEndContractTests(unittest.TestCase):
    def test_null_frontend_agent_emits_only_action_even_with_action_code(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "app/api.py").read_text(encoding="utf-8"))
        branch = next(
            node for node in ast.walk(tree)
            if isinstance(node, ast.If)
            and ast.unparse(node.test) == "normalized_agent is None"
        )
        async def collect(actions, normalized_agent=None):
            namespace = {}
            source = "async def emit(actions, guarded_action_message, normalized_agent):\n"
            source += "\n".join("    " + line for line in ast.unparse(branch).splitlines())
            exec(source, {"encode_sse": encode_sse, "split_text": lambda text: [text]}, namespace)
            return [json.loads(frame.removeprefix("data: ")) async for frame in namespace["emit"](actions, "전환 안내", normalized_agent)]

        for mode in (None, "message"):
            actions = {"code": "SWITCH_AGENT", "message": "전환 안내", "inputMode": mode}
            self.assertEqual(
                asyncio.run(collect(actions)), [{"event": "action", "data": actions}]
            )
        events = asyncio.run(collect({"code": "SWITCH_AGENT"}, "RP"))
        self.assertEqual([event["event"] for event in events], ["token", "action"])
        events = asyncio.run(collect({"code": None}, "RP"))
        self.assertEqual([event["event"] for event in events], ["token", "action"])

    def test_end_wire_format(self):
        self.assertEqual(encode_sse("end", "[DONE]"),
                         'data: {"event":"end","data":"[DONE]"}\n\n')

    def test_all_api_end_emissions_use_done(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "app/api.py").read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree)
                 if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                 and node.func.id == "encode_sse" and node.args
                 and isinstance(node.args[0], ast.Constant) and node.args[0].value == "end"]
        self.assertEqual(len(calls), 4)
        for call in calls:
            self.assertIsInstance(call.args[1], ast.Constant)
            self.assertEqual(call.args[1].value, "[DONE]")

    def test_fallbacks_have_one_end_as_last_frame(self):
        sequences = [
            _fallback_answer_frames(answer="처리 안내", duration_seconds=1.0),
            _fallback_sse_frames(request_id="r", session_id="s", thread_id="t",
                                 answer="입력 안내", duration_seconds=1.0),
        ]
        for frames in sequences:
            events = [json.loads(frame.removeprefix("data: ")) for frame in frames]
            self.assertEqual(events[-1], {"event": "end", "data": "[DONE]"})
            self.assertEqual(sum(event["event"] == "end" for event in events), 1)
            self.assertEqual(events[-2], {"event": "token_usage", "data": {"input_tokens": 0, "output_tokens": 0}})
            self.assertEqual(sum(event["event"] == "token_usage" for event in events), 1)

    def test_all_direct_end_yields_follow_usage(self):
        tree = ast.parse((Path(__file__).resolve().parents[1] / "app/api.py").read_text(encoding="utf-8"))
        def event(node):
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Yield):
                call = node.value.value
                if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "encode_sse":
                    return call.args[0].value
        found = 0
        for node in ast.walk(tree):
            for _, block in ast.iter_fields(node):
                if not isinstance(block, list):
                    continue
                for index, stmt in enumerate(block):
                    if event(stmt) == "end":
                        self.assertGreater(index, 0)
                        self.assertEqual(event(block[index - 1]), "token_usage")
                        found += 1
        self.assertEqual(found, 3)

    def test_callbacks_sum_generations_without_langfuse(self):
        from types import SimpleNamespace
        from app.observability import create_llm_usage_callback, developer_trace_context
        stages = []
        with developer_trace_context(lambda payload: _collect_stage_detail(stages, payload)):
            for index, (input_count, output_count) in enumerate([(10, 2), (20, 3), (7, 1)]):
                callback = create_llm_usage_callback(stage="test", model="mock")
                callback.on_llm_end(SimpleNamespace(generations=[], llm_output={"token_usage": {
                    "prompt_tokens": input_count, "completion_tokens": output_count}}), run_id=str(index))
        self.assertEqual(_request_token_usage(stages), {"input_tokens": 37, "output_tokens": 6})
        frames = _fallback_answer_frames(answer="error", duration_seconds=1, token_usage=_request_token_usage(stages))
        self.assertEqual(json.loads(frames[-2].removeprefix("data: "))["data"], {"input_tokens": 37, "output_tokens": 6})
        self.assertEqual(_request_token_usage([]), {"input_tokens": 0, "output_tokens": 0})

    def test_missing_usage_and_non_generation_are_not_counted(self):
        self.assertEqual(_request_token_usage([
            {"kind": "python_function", "inputTokens": 100},
            {"kind": "generation", "inputTokens": None, "outputTokens": 4},
        ]), {"input_tokens": 0, "output_tokens": 4})


if __name__ == "__main__":
    unittest.main()

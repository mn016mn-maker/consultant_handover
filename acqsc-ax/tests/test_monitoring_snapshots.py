import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from langchain_core.messages import HumanMessage, AIMessage, SystemMessage
from app import observability as obs


class Observation:
    def __init__(self):
        self.updates = []
    def update(self, **kwargs):
        self.updates.append(kwargs)
    def end(self):
        pass


class MonitoringTests(unittest.TestCase):
    def test_snapshot_preserves_business_content_and_strips_secrets(self):
        original = {"arguments": {"month": "202610"}, "documents": [{"content": "sample result"}],
                    "authorization": "hidden", "genos_bearer_token": "hidden", "apiKey": "hidden"}
        value = obs.monitoring_snapshot(original)
        self.assertFalse(value["documents"]["contentRecorded"])
        self.assertNotIn("sample result", repr(value))
        self.assertEqual(value["arguments"]["month"], "202610")
        self.assertNotIn("hidden", repr(value))
        self.assertEqual(original["authorization"], "hidden")

    def test_snapshot_caps_content_and_does_not_consume_iterator(self):
        value = obs.monitoring_snapshot({"content": "x" * 70_000, "rows": list(range(200))})
        self.assertTrue(value["content"]["_truncated"])
        self.assertEqual(len(value["content"]["preview"]), 60_000)
        self.assertTrue(value["rows"][-1]["_truncated"])
        iterator = iter([1, 2])
        obs.monitoring_snapshot(iterator)
        self.assertEqual(next(iterator), 1)

    def test_llm_generation_records_real_messages_result_and_usage(self):
        generation = Observation()
        client = SimpleNamespace(start_observation=lambda **kwargs: generation)
        token = obs._LANGFUSE_ACTIVE_REQUEST.set(True)
        try:
            with patch.object(obs, "_LANGFUSE_CLIENT", client):
                callback = obs.create_llm_usage_callback(stage="test.answer", model="mock")
                callback.on_chat_model_start({}, [[SystemMessage(content="Use the rows."), HumanMessage(content="Show points")]], run_id="r1")
                response = SimpleNamespace(generations=[[SimpleNamespace(text="12 points", message=AIMessage(content="12 points"))]],
                                           llm_output={"token_usage": {"prompt_tokens": 10, "completion_tokens": 3, "total_tokens": 13}})
                callback.on_llm_end(response, run_id="r1")
            self.assertFalse(generation.updates[0]["input"]["contentRecorded"])
            self.assertEqual(generation.updates[0]["input"]["messageCount"], 2)
            self.assertNotIn("Use the rows.", repr(generation.updates))
            self.assertEqual(len(generation.updates[0]["metadata"]["promptSha256"]), 64)
            self.assertEqual(generation.updates[-1]["output"]["result"][0][0]["text"], "12 points")
            self.assertEqual(generation.updates[-1]["metadata"]["totalTokens"], 13)
        finally:
            obs._LANGFUSE_ACTIVE_REQUEST.reset(token)

    def test_timed_sync_and_async_record_results_without_changing_them(self):
        from contextlib import contextmanager
        spans = []
        @contextmanager
        def span(**kwargs):
            observation = Observation()
            spans.append(observation)
            yield observation
        @obs.timed("sync")
        def sync(arguments):
            return {"count": arguments["count"]}
        @obs.timed("async")
        async def async_function(query):
            return {"query": query}
        with patch.object(obs, "_langfuse_stage_span", span):
            self.assertEqual(sync({"count": 2}), {"count": 2})
            self.assertEqual(asyncio.run(async_function("hello")), {"query": "hello"})
        self.assertEqual(spans[0].updates[0]["input"]["arguments"]["count"], 2)
        self.assertEqual(spans[1].updates[-1]["output"]["result"], {"query": "hello"})

    def test_monitoring_metadata_retains_structured_mcp_results(self):
        observation = Observation()
        obs._safe_langfuse_update(observation, metadata={"monitoring": {"mcpExecutions": [{"result": {"points": 12}}]}})
        self.assertNotIn("result", observation.updates[0]["metadata"]["monitoring"]["mcpExecutions"][0])

    def test_mcp_summary_preserves_diagnostics_without_mutating_payload(self):
        from app.mcp.models import McpExecutionResult
        original = McpExecutionResult(backend="mock", tool_name="lookup", request_id="r",
            arguments={"month": "202610", "token": "credential"}, succeeded=True,
            result={"data": [{"text": "RAW_SENTINEL"}]}, duration_seconds=0.25)
        observation = Observation()
        obs._safe_langfuse_update(observation, output={"result": original},
            metadata={"nested": original, "finalAnswer": "final answer"})
        value = observation.updates[0]
        self.assertNotIn("RAW_SENTINEL", repr(value))
        self.assertNotIn("credential", repr(value))
        summary = value["output"]["result"]
        self.assertEqual(summary["resultCount"], 1)
        self.assertEqual(summary["callCount"], 1)
        self.assertEqual(summary["duration_seconds"], 0.25)
        self.assertEqual(summary["arguments"], {"month": "202610"})
        self.assertEqual(original.result["data"][0]["text"], "RAW_SENTINEL")
        self.assertEqual(value["metadata"]["finalAnswer"], "final answer")

    def test_checkpoint_omits_evidence_and_duplicate_details(self):
        events = []
        client = SimpleNamespace(create_event=lambda **kwargs: events.append(kwargs))
        token = obs._LANGFUSE_ACTIVE_REQUEST.set(True)
        try:
            with patch.object(obs, "_LANGFUSE_CLIENT", client):
                obs.record_langfuse_checkpoint({"stageCode": "CUSTOM", "details": {
                    "documents": [{"content": "RAW_SENTINEL"}], "count": 1}})
            self.assertNotIn("RAW_SENTINEL", repr(events))
            self.assertNotIn("details", events[0]["metadata"])
            self.assertEqual(events[0]["output"]["count"], 1)
        finally:
            obs._LANGFUSE_ACTIVE_REQUEST.reset(token)

    def test_aggregate_summary_retains_call_count_and_zero_rows(self):
        summary = obs.summarize_mcp_execution({"tool_name": "lookup", "succeeded": True,
            "workflow_is_aggregate": True,
            "result": {"data": [], "execution": {"callCount": 20},
                       "batches": [{"text": "RAW_SENTINEL"}]}})
        self.assertEqual(summary["callCount"], 20)
        self.assertEqual(summary["resultCount"], 0)
        self.assertEqual(summary["durationScope"], "sum_of_calls")
        self.assertNotIn("RAW_SENTINEL", repr(summary))
        self.assertIsNone(obs.summarize_mcp_execution({})["resultCount"])

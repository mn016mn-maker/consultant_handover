"""예외 대신 반환된 MCP 오류의 Langfuse 상태를 검증한다."""
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

import httpx

from app import observability as obs
from app.mcp.client import GenosMcpToolExecutor
from app.mcp.models import McpExecutionResult
from app.subagents.models import SubagentResult
import test_langfuse_observability as fixtures


class McpLangfuseResultStatusTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = fixtures._FakeLangfuseClient()
        for name, value in {
            "_LANGFUSE_CLIENT": self.client, "_LANGFUSE_ENABLED": True,
            "_LANGFUSE_ACTIVE_REQUEST": obs.ContextVar("test_active", default=True),
        }.items():
            p = patch.object(obs, name, value)
            p.start()
            self.addCleanup(p.stop)

    async def test_http_mcp_error_returns_guidance_but_records_failed_span(self):
        for envelope in ({"error": {"code": -32000, "message": "tool failed"}},
                         {"result": {"isError": True}}):
            with self.subTest(envelope=envelope):
                self.client.current.clear()
                executor = object.__new__(GenosMcpToolExecutor)
                executor._settings = SimpleNamespace(
                    project_code="test", mcp_backend="http", mcp_max_retries=0, mcp_bearer_token=None,
                    mcp_timeout_seconds=1, genos_mcp_url="https://example.test/mcp",
                )
                async with httpx.AsyncClient(transport=httpx.MockTransport(
                    lambda request: httpx.Response(200, json=envelope)
                )) as client:
                    executor._http_client = client
                    result = await executor.execute(
                        subagent=SubagentResult.model_validate({
                            "agent_code": "PERFORMANCE_FEE", "prompt_version": "test",
                            "scenario_code": "TEST", "scenario_name": "test",
                            "detail_scenario_code": "TEST_DETAIL", "detail_scenario_name": "test",
                            "parameters": {},
                        }), employee_id="test", session_id="session", thread_id="thread",
                        tool_name="test_tool", arguments={},
                    )
                self.assertEqual(result.outcome, "ERROR")
                self.assertTrue(result.user_message)
                span = self.client.current[0].updates[-1]
                self.assertEqual(span["level"], "ERROR")
                self.assertEqual(span["output"]["phase"], "FAILED")
                self.assertEqual(span["output"]["result"]["outcome"], "ERROR")

    async def test_returned_graph_error_marks_async_and_sync_stages(self):
        value = {"mcp_results": [self.result("ERROR").model_dump()]}
        @obs.timed("graph")
        async def graph(): return value
        @obs.timed("convert")
        def convert(): return value
        records = []
        with obs.developer_trace_context(records.append):
            self.assertIs(await graph(), value)
            self.assertIs(convert(), value)
        self.assertEqual([r["phase"] for r in records],
                         ["STARTED", "FAILED", "STARTED", "FAILED"])
        self.assertTrue(all(s.updates[-1]["level"] == "ERROR" for s in self.client.current))

    def result(self, outcome):
        return McpExecutionResult(backend="http", tool_name="test_tool", request_id="r",
                                  arguments={}, succeeded=outcome != "ERROR", outcome=outcome,
                                  error="tool failed" if outcome == "ERROR" else None)

    def test_root_error_keeps_original_response_status_and_no_data_is_not_error(self):
        for outcome in ("ERROR", "SUCCESS", "NO_DATA"):
            with self.subTest(outcome=outcome):
                observation = Mock()
                obs.finish_langfuse_trace(observation, status="PASS", duration_seconds=1,
                    business_metadata={"monitoring": {"mcpExecutions": [self.result(outcome)]}})
                update = observation.update.call_args.kwargs
                self.assertEqual(update["level"], "ERROR" if outcome == "ERROR" else "DEFAULT")
                self.assertEqual(update["output"]["status"], "ERROR" if outcome == "ERROR" else "PASS")
                if outcome == "ERROR":
                    self.assertEqual(update["metadata"]["responseStatus"], "PASS")
                else:
                    span = Mock()
                    obs._finish_langfuse_stage_span(span, phase="COMPLETED", started=0,
                                                   result=self.result(outcome))
                    self.assertEqual(span.update.call_args.kwargs["output"]["phase"], "COMPLETED")

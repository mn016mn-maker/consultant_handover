"""output 자체의 반환 오류와 정상적인 answer=None을 구분한다."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from app.mcp.models import McpExecutionResult
from app.mcp.result_adapters import McpResultFormatError, adapt_mcp_result
from app.mcp.scenarios.contracts import ScenarioMcpOutput
from app.renderables import ScenarioAnswer


def adapt(output, *, has_answer_handler=True):
    execution = McpExecutionResult(
        backend="fake", tool_name="test", request_id="test", arguments={},
        succeeded=True, outcome="SUCCESS", result={"data": []},
    )
    subagent = SimpleNamespace(
        agent_code="PERFORMANCE_FEE", scenario_code="PERFORMANCE_SUMMARY",
        detail_scenario_code="PERFORMANCE_SUMMARY_TOTAL", parameters={},
    )
    spec = SimpleNamespace(
        output_handler=lambda context: output,
        output_handler_code="test.output",
        answer_handler=object() if has_answer_handler else None,
    )
    with patch("app.mcp.result_adapters.get_scenario_handler_spec", return_value=spec):
        return adapt_mcp_result(
            execution=execution, subagent=subagent, employee_id="test",
            session_id="test", thread_id="test", request_context={},
        )


@pytest.mark.parametrize("output", [None, {}, "unexpected"])
def test_invalid_output_reports_handler_without_attribute_error(output):
    with pytest.raises(McpResultFormatError) as caught:
        adapt(output)
    message = str(caught.value)
    assert "output_handler=test.output" in message
    assert f"returned_type={type(output).__name__}" in message
    assert "detail_scenario_code=PERFORMANCE_SUMMARY_TOTAL" in message


def test_answer_none_is_valid_with_downstream_answer_handler():
    result = adapt(ScenarioMcpOutput(data={"llm_markdown": "점수 0"}))
    assert result.succeeded
    assert result.formatted_result["answer_text"] == ""
    assert result.formatted_result["data"] == {"llm_markdown": "점수 0"}


def test_answer_none_without_answer_handler_remains_error():
    with pytest.raises(McpResultFormatError, match="answer_handler가 없는"):
        adapt(ScenarioMcpOutput(data={}), has_answer_handler=False)


def test_explicit_answer_still_works():
    result = adapt(
        ScenarioMcpOutput(data={}, answer=ScenarioAnswer(text="정상 답변")),
        has_answer_handler=False,
    )
    assert result.formatted_result["answer_text"] == "정상 답변"

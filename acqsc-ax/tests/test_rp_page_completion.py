"""페이지 Y/1001 반환 계약과 실제 graph 재개·최소 상태 저장을 검증한다."""

import json
import unittest

from app.graph import MasterIntentGraph
from app.hitl_store import InMemoryHitlStateStore
from app.mcp.models import McpExecutionResult
from app.mcp.scenario_runtime import ScenarioMcpHandlerContext
from app.mcp.scenarios.registry import get_scenario_handler_spec, run_scenario_handler
from app.subagents.models import SubagentResult
from app.streaming import build_action_event


class PageExecutor:
    def __init__(self, no_data=False):
        self.calls = []
        self.no_data = no_data

    async def execute(self, **kwargs):
        self.calls.append(kwargs)
        return McpExecutionResult(
            backend="fake", tool_name=kwargs["tool_name"],
            request_id=f"page-{len(self.calls)}", arguments=kwargs["arguments"],
            succeeded=True, outcome="NO_DATA" if self.no_data else "SUCCESS",
            business_code="1001" if self.no_data else "1000",
            result={"data": [
                {"objId": "column1", "objVal": "테스트 단지"},
                {"objId": "column2", "objVal": "서울시 테스트로"},
                {"objId": "nextEtxtYn", "objVal": "Y" if len(self.calls) < 3 else "N"},
                {"objId": "nextEtxtKeyCn", "objVal": "123"},
                {"objId": "no2NextKeyCn", "objVal": "456"},
                {"objId": "no1Grid", "objVal": [{"private_row": "저장금지"}]},
            ]},
        )


def apartment():
    return SubagentResult(
        agent_code="RP", prompt_version="test", scenario_code="APARTMENT",
        scenario_name="아파트", detail_scenario_code="APARTMENT_RP_LIST",
        detail_scenario_name="단지 조회", parameters={"address": "서울시 테스트로", "address_type": "2"},
    )


class PageCompletionTests(unittest.IsolatedAsyncioTestCase):
    async def test_concrete_complex_search_keeps_name_and_requests_address_type(self):
        for address in ("목동5단지", "상계 7단지", "한빛마을 3단지"):
            with self.subTest(address=address):
                graph = object.__new__(MasterIntentGraph)
                graph._mcp_executor = PageExecutor(no_data=True)
                subagent = apartment()
                subagent.matches[0].parameters = {"address": address, "address_kind": "ADDRESS"}
                subagent.synchronize_primary_match()
                state = {
                    "thread_id": "complex", "employee_id": "S123456", "session_id": "s",
                    "subagent": subagent.model_dump(mode="json"), "request_context": {},
                }
                state.update(await graph._call_mcp(state))
                self.assertEqual(state["interrupt"]["action_code"], "SELECT_ADDRESS_TYPE")
                self.assertEqual(graph._mcp_executor.calls, [])
                state.update(hitl_type="MCP_PARAMETER_REQUIRED", human_input={"SELECT_ADDRESS_TYPE": "old"})
                state.update(graph._validate_mcp_parameter_input(state))
                state.update(await graph._call_mcp(state))
                self.assertEqual(graph._mcp_executor.calls[-1]["arguments"]["emdNm"], address)

    async def test_address_message_wait_registers_session_pointer(self):
        graph = object.__new__(MasterIntentGraph)
        graph._hitl_store = InMemoryHitlStateStore()
        state = {
            "thread_id": "address-thread",
            "message_id": "message-1",
            "employee_id": "S123456",
            "session_id": "session-1",
            "frontend_agent_code": "RP",
            "classification": {"classification_type": "AGENT", "agent_code": "RP", "refined_query": "아파트 조회"},
            "subagent": apartment().model_dump(mode="json"),
            "mcp_workflow_results": [],
            "mcp_results": [],
            "mcp": None,
            "mcp_start_index": 0,
            "request_context": {"endpoint": "acqsc"},
            "interrupt": {
                "type": "MCP_PARAMETER_REQUIRED",
                "action_code": "INPUT_ADDRESS",
                "input_fields": [],
                "context": {
                    "await_message_input": True,
                    "apartment_address_type": "2",
                },
            },
        }

        await graph._save_hitl_state(state)

        self.assertEqual(
            await graph._hitl_store.get_rp_apartment_pending(
                employee_id="S123456",
                session_id="session-1",
                project_code="acqsc",
            ),
            "address-thread",
        )

    async def test_missing_address_selection_then_message_action_never_calls_mcp(self):
        graph = object.__new__(MasterIntentGraph)
        graph._mcp_executor = PageExecutor(no_data=True)
        for missing in (None, "", "null", "None", "아파트", "아파트 검색해줘", "아파트 조회", "아파트 관리비"):
            for choice in ("old", "new"):
                subagent = apartment()
                subagent.matches[0].parameters = {"address": missing}
                subagent.synchronize_primary_match()
                state = {
                    "thread_id": "t", "employee_id": "S123456", "session_id": "s",
                    "subagent": subagent.model_dump(mode="json"),
                    "request_context": {},
                }
                state.update(await graph._call_mcp(state))
                self.assertEqual(state["status"], "INPUT_REQUIRED")
                self.assertEqual(state["interrupt"]["action_code"], "SELECT_ADDRESS_TYPE")
                self.assertEqual(build_action_event("t", state["interrupt"])["allowedValues"], ["new", "old"])
                state.update(hitl_type="MCP_PARAMETER_REQUIRED", human_input={"SELECT_ADDRESS_TYPE": choice})
                state.update(graph._validate_mcp_parameter_input(state))
                state.update(await graph._call_mcp(state))
                self.assertEqual(state["status"], "INPUT_REQUIRED")
                self.assertTrue(state["interrupt"]["context"]["await_message_input"])
                self.assertEqual(state["interrupt"]["action_code"], "INPUT_ADDRESS")
                action = build_action_event("t", state["interrupt"])
                self.assertEqual(action["code"], "INPUT_ADDRESS")
                self.assertEqual(action["inputCode"], "INPUT_ADDRESS")
                self.assertEqual(action["thread_id"], "t")
                self.assertEqual(action["inputMode"], "message")
                self.assertNotIn("allowedValues", action)
                label = "구주소" if choice == "old" else "신주소"
                self.assertEqual(state["interrupt"]["message"], f"{label}를 입력해 주세요.")
                self.assertEqual(state["interrupt"]["context"]["apartment_address_type"], "2" if choice == "old" else "1")
                state["request_context"] = {"rp_apartment_pending": {"address_type": "2" if choice == "old" else "1"}}
                state.update(await graph._call_mcp(state))
                self.assertEqual(
                    state["interrupt"]["message"],
                    "주소를 입력해 주세요.",
                )
        self.assertEqual(graph._mcp_executor.calls, [])

    async def test_apartment_name_waits_before_type_and_retries_without_mcp(self):
        graph = object.__new__(MasterIntentGraph)
        graph._mcp_executor = PageExecutor(no_data=True)
        graph._hitl_store = InMemoryHitlStateStore()
        subagent = apartment()
        subagent.matches[0].parameters = {
            "address": "삼성래미안", "address_kind": "APARTMENT_NAME",
        }
        subagent.synchronize_primary_match()
        state = {
            "thread_id": "name-only", "message_id": "m1",
            "employee_id": "S123456", "session_id": "s",
            "classification": {"classification_type": "AGENT", "agent_code": "RP", "refined_query": "삼성래미안 아파트"},
            "subagent": subagent.model_dump(mode="json"), "request_context": {},
        }
        state.update(await graph._call_mcp(state))
        self.assertEqual(state["interrupt"]["action_code"], "INPUT_ADDRESS")
        self.assertEqual(state["interrupt"]["message"], "주소를 입력해 주세요.")
        self.assertEqual(state["interrupt"]["context"]["apartment_address_type"], "")
        await graph._save_hitl_state(state)
        self.assertEqual(await graph._hitl_store.get_rp_apartment_pending(
            employee_id="S123456", session_id="s"), "name-only")
        # 주소 구분 미선택 상태로 다른 단지명을 다시 받아도 MCP를 호출하지 않는다.
        state["request_context"] = {"rp_apartment_pending": {"address_type": ""}}
        state.update(await graph._call_mcp(state))
        self.assertEqual(state["interrupt"]["action_code"], "INPUT_ADDRESS")
        self.assertEqual(graph._mcp_executor.calls, [])
        # 위치가 확보되면 그제야 구주소/신주소 선택을 요청한다.
        subagent.matches[0].parameters = {"address": "사당동", "address_kind": "ADDRESS"}
        subagent.synchronize_primary_match()
        state["subagent"] = subagent.model_dump(mode="json")
        state.update(await graph._call_mcp(state))
        self.assertEqual(state["interrupt"]["action_code"], "SELECT_ADDRESS_TYPE")
        state.update(hitl_type="MCP_PARAMETER_REQUIRED", human_input={"SELECT_ADDRESS_TYPE": "old"})
        state.update(graph._validate_mcp_parameter_input(state))
        state.update(await graph._call_mcp(state))
        self.assertEqual(graph._mcp_executor.calls[-1]["arguments"]["emdNm"], "사당동")
        self.assertEqual(graph._mcp_executor.calls[-1]["arguments"]["inqrDvC"], "2")

    async def test_selected_type_survives_name_retry_then_address_lookup(self):
        graph = object.__new__(MasterIntentGraph)
        graph._mcp_executor = PageExecutor(no_data=True)
        for selected in ("1", "2"):
            subagent = apartment()
            subagent.matches[0].parameters = {
                "address": None, "address_kind": "APARTMENT_NAME", "address_type": selected,
            }
            subagent.synchronize_primary_match()
            state = {
                "thread_id": "t", "employee_id": "S123456", "session_id": "s",
                "subagent": subagent.model_dump(mode="json"),
                "request_context": {"rp_apartment_pending": {"address_type": selected}},
            }
            before = len(graph._mcp_executor.calls)
            state.update(await graph._call_mcp(state))
            self.assertEqual(state["interrupt"]["action_code"], "INPUT_ADDRESS")
            self.assertEqual(state["interrupt"]["context"]["apartment_address_type"], selected)
            self.assertEqual(len(graph._mcp_executor.calls), before)
            subagent.matches[0].parameters.update(address="사당로", address_kind="ADDRESS")
            subagent.synchronize_primary_match()
            state["subagent"] = subagent.model_dump(mode="json")
            state.update(await graph._call_mcp(state))
            self.assertEqual(graph._mcp_executor.calls[-1]["arguments"]["emdNm"], "사당로")
            self.assertEqual(graph._mcp_executor.calls[-1]["arguments"]["inqrDvC"], selected)

    async def test_address_preservation_station_normalization_and_bad_values(self):
        graph = object.__new__(MasterIntentGraph)
        graph._mcp_executor = PageExecutor(no_data=True)
        cases = [
            ("사당역", "STATION", "사당"), ("사당", "STATION", "사당"),
            ("역삼동", "ADDRESS", "역삼동"), ("사당동", "ADDRESS", "사당동"),
            ("사당로", "ADDRESS", "사당로"), ("성수동2가", "ADDRESS", "성수동2가"),
            ("양평군 양서면 양수리 123-4", "ADDRESS", "양평군 양서면 양수리 123-4"),
            ("봉천동 산 12-3", "ADDRESS", "봉천동 산 12-3"),
            ("세종대로21길 12-3", "ADDRESS", "세종대로21길 12-3"),
            ("삼성래미안 아파트", "ADDRESS", None), ("101동", "ADDRESS", None),
        ]
        for address, kind, expected in cases:
            with self.subTest(address=address):
                subagent = apartment()
                subagent.matches[0].parameters = {"address": address, "address_kind": kind, "address_type": "2"}
                subagent.synchronize_primary_match()
                state = {"thread_id": "t", "employee_id": "S123456", "session_id": "s",
                         "subagent": subagent.model_dump(mode="json"), "request_context": {}}
                before = len(graph._mcp_executor.calls)
                state.update(await graph._call_mcp(state))
                if expected is None:
                    self.assertEqual(len(graph._mcp_executor.calls), before)
                    self.assertEqual(state["interrupt"]["action_code"], "INPUT_ADDRESS")
                else:
                    self.assertEqual(graph._mcp_executor.calls[-1]["arguments"]["emdNm"], expected)

    async def test_next_page_action_exposes_current_page_number(self):
        action = build_action_event(
            "thread-1",
            {
                "type": "MCP_PARAMETER_REQUIRED",
                "action_code": "NEXT_PAGE",
                "message": "다음 페이지도 보여드릴까요?",
                "fields": [
                    {
                        "name": "NEXT_PAGE",
                        "label": "다음 페이지 조회",
                        "type": "choice",
                        "required": True,
                        "allowed_values": ["yes", "no"],
                    }
                ],
                "context": {"page_number": 2},
            },
        )

        self.assertEqual(action["code"], "NEXT_PAGE")
        self.assertEqual(action["page_no"], 2)

    async def test_handler_completion_accepts_y_and_no_data(self):
        for no_data in (False, True):
            with self.subTest(no_data=no_data):
                context = ScenarioMcpHandlerContext(
                    handler_code="rp.apartment_rp_list.v1", executor=PageExecutor(no_data),
                    subagent=apartment(), employee_id="S123456", session_id="s",
                    thread_id="t", request_context={"access_token": "current-token"},
                )
                outcome = await run_scenario_handler(
                    spec=get_scenario_handler_spec("RP", "APARTMENT_RP_LIST"), context=context,
                )
                self.assertTrue(outcome.terminal.succeeded, outcome.terminal.error)
                if no_data:
                    self.assertEqual(outcome.terminal.outcome, "NO_DATA")
                    self.assertIsNone(outcome.terminal.post_answer_action)
                else:
                    self.assertEqual(outcome.terminal.post_answer_action["action_code"], "NEXT_PAGE")

    async def test_y_save_yes_next_call_and_no_cleanup(self):
        graph = object.__new__(MasterIntentGraph)
        graph._mcp_executor = PageExecutor()
        graph._hitl_store = InMemoryHitlStateStore()
        state = {
            "thread_id": "t", "message_id": "m", "employee_id": "S123456",
            "session_id": "s", "frontend_agent_code": "RP", "classification": None,
            "subagent": apartment().model_dump(mode="json"),
            "request_context": {"access_token": "current-token", "endpoint": "acqsc"},
        }
        state.update(await graph._call_mcp(state))
        self.assertEqual(state["status"], "PASS")
        self.assertIn("1페이지 조회 결과입니다.", state["mcp"]["formatted_result"]["answer_text"])
        self.assertEqual(state["post_answer_interrupt"]["action_code"], "NEXT_PAGE")
        await graph._save_post_answer_hitl_state(state)
        entry = await graph._hitl_store.get("t")
        stored_json = json.dumps(entry.model_dump())
        self.assertNotIn("no1Grid", stored_json)
        self.assertNotIn("current-token", stored_json)
        self.assertEqual(entry.interrupt["context"]["nextEtxtKeyCn"], "123")
        resumed = {
            **entry.graph_state, "interrupt": entry.interrupt,
            "hitl_type": entry.hitl_type, "entry_stage": "HITL_RESUME",
            "human_input": {"NEXT_PAGE": "yes"},
            "request_context": {"access_token": "fresh-token", "endpoint": "acqsc"},
        }
        resumed.update(graph._validate_mcp_parameter_input(resumed))
        resumed.update(await graph._call_mcp(resumed))
        self.assertEqual(len(graph._mcp_executor.calls), 2)
        args = graph._mcp_executor.calls[-1]["arguments"]
        self.assertEqual(args["nextEtxtKeyCn"], "123")
        self.assertEqual(args["no2NextKeyCn"], "456")
        self.assertEqual(args["bearerToken"], "fresh-token")
        self.assertNotIn("page_number", args)
        self.assertIn("2페이지 조회 결과입니다.", resumed["mcp"]["formatted_result"]["answer_text"])
        await graph._save_post_answer_hitl_state(resumed)
        second_entry = await graph._hitl_store.get("t")
        self.assertEqual(second_entry.interrupt["context"]["page_number"], 2)
        resumed = {
            **second_entry.graph_state, "interrupt": second_entry.interrupt,
            "hitl_type": second_entry.hitl_type, "entry_stage": "HITL_RESUME",
            "human_input": {"NEXT_PAGE": "yes"},
            "request_context": {"access_token": "fresh-token", "endpoint": "acqsc"},
        }
        resumed.update(graph._validate_mcp_parameter_input(resumed))
        resumed.update(await graph._call_mcp(resumed))
        self.assertIn("3페이지 조회 결과입니다.", resumed["mcp"]["formatted_result"]["answer_text"])
        self.assertIsNone(resumed["post_answer_interrupt"])
        self.assertEqual(graph._after_mcp_call(resumed), "clear_hitl_state")
        resumed["interrupt"] = entry.interrupt
        resumed["human_input"] = {"NEXT_PAGE": "no"}
        resumed.update(graph._validate_mcp_parameter_input(resumed))
        self.assertEqual(graph._after_mcp_parameter_input(resumed), "clear_hitl_state")
        await graph._clear_hitl_state(resumed)
        self.assertIsNone(await graph._hitl_store.get("t"))
        self.assertEqual(len(graph._mcp_executor.calls), 3)

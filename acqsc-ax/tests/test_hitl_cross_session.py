"""HITL은 thread로 재개하며 세션 변경은 허용하고 사원 격리는 유지한다."""

import unittest
from unittest.mock import AsyncMock, Mock

from app.graph import MasterIntentGraph
from app.hitl_store import InMemoryHitlStateStore, HitlStateNotFoundError


class HitlCrossSessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.graph = object.__new__(MasterIntentGraph)
        self.graph._hitl_store = InMemoryHitlStateStore()
        self.graph._graph = Mock()
        self.graph._graph.ainvoke = AsyncMock(side_effect=self.echo)
        self.graph._to_result = Mock(side_effect=lambda thread, state: state)
        await self.graph._hitl_store.save(
            thread_id="thread-1",
            hitl_type="AGENT_CODE_MISMATCH",
            graph_state={"employee_id": "employee-1", "session_id": "old-room",
                         "classification": {"agent_code": "TABLET"}},
            interrupt={"type": "AGENT_CODE_MISMATCH", "action_code": "SWITCH_AGENT"},
            project_code="service-1",
        )

    @staticmethod
    async def echo(state):
        return state

    async def resume(self, **kwargs):
        return await self.graph.resume(
            thread_id="thread-1", value={"SWITCH_AGENT": "yes"},
            expected_employee_id="employee-1",
            request_context={"endpoint": "service-1"}, **kwargs,
        )

    async def test_new_session_resumes_same_thread_and_classification(self):
        state = await self.resume(session_id="new-room")
        self.assertEqual(state["thread_id"], "thread-1")
        self.assertEqual(state["session_id"], "new-room")
        self.assertEqual(state["entry_stage"], "HITL_RESUME")
        self.assertEqual(state["classification"]["agent_code"], "TABLET")

    async def test_internal_call_without_session_preserves_saved_session(self):
        state = await self.resume()
        self.assertEqual(state["session_id"], "old-room")

    async def test_other_employee_is_rejected(self):
        with self.assertRaises(HitlStateNotFoundError):
            await self.graph.resume(
                thread_id="thread-1", value={"SWITCH_AGENT": "yes"},
                expected_employee_id="other-employee", session_id="new-room",
                request_context={"endpoint": "service-1"},
            )
        self.graph._graph.ainvoke.assert_not_called()

    async def test_other_service_is_rejected(self):
        with self.assertRaises(HitlStateNotFoundError):
            await self.graph.resume(
                thread_id="thread-1", value={"SWITCH_AGENT": "yes"},
                expected_employee_id="employee-1", session_id="new-room",
                request_context={"endpoint": "other-service"},
            )
        self.graph._graph.ainvoke.assert_not_called()

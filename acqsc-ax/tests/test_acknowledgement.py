"""단순 확인 인사의 분류 스키마·고정 응답·종료 경로를 검증한다."""

import unittest
from unittest.mock import AsyncMock

from pydantic import ValidationError

from app.answers import AnswerPromptLoader, DefaultAnswerService
from app.domain import ClassificationType, IntentClassification, create_structured_output_model
from app.graph import MasterIntentGraph, MasterResult
from app.prompt_loader import PromptBundleLoader
from tests.test_master_context_routing import RecordingIntentClassifier


class AcknowledgementTests(unittest.IsolatedAsyncioTestCase):
    def test_schema_accepts_acknowledgement_without_agent(self):
        bundle = PromptBundleLoader().load()
        model = create_structured_output_model(bundle.agent_codes)
        payload = dict(refined_query="감사합니다", classification_type="ACKNOWLEDGEMENT",
                       agent_code=None)
        self.assertEqual(model(**payload).classification_type, ClassificationType.ACKNOWLEDGEMENT)
        # 예외 분류에 붙은 agent_code는 요청을 실패시키지 않고 버린다.
        normalized = model(**{**payload, "agent_code": "PERFORMANCE_FEE"})
        self.assertEqual(normalized.classification_type, ClassificationType.ACKNOWLEDGEMENT)
        self.assertIsNone(normalized.agent_code)
        with self.assertRaises(ValidationError):
            model(**{**payload, "classification_type": "UNKNOWN_TYPE"})

    async def test_ack_finishes_without_switch_query_or_history_write(self):
        for message in ("네", "감사합니다", "확인 잘했어요"):
            with self.subTest(message=message):
                classifier = RecordingIntentClassifier(IntentClassification(
                    refined_query=message, classification_type=ClassificationType.ACKNOWLEDGEMENT,
                    agent_code=None,
                ))
                history, hitl, subagent, mcp = (AsyncMock() for _ in range(4))
                history.get_recent.return_value = [
                    {"role": "user", "content": "10월 폐기수수료 조회"},
                    {"role": "assistant", "content": "10월 조회 결과입니다."},
                ]
                graph = MasterIntentGraph(classifier, history, hitl,
                                          subagent_router=subagent, mcp_executor=mcp)
                result = await graph._graph.ainvoke({
                    "entry_stage": "NEW_CHAT", "message": message,
                    "employee_id": "employee", "session_id": "session", "thread_id": "thread",
                    "frontend_agent_code": "PERFORMANCE_FEE",
                })
                self.assertEqual(result["status"], "EXCEPTION")
                self.assertIsNone(result.get("interrupt"))
                subagent.classify.assert_not_called()
                mcp.execute.assert_not_called()
                history.append_message.assert_not_called()
                hitl.save.assert_not_called()
                # 기존 기간·목적을 지우는 저장 작업도 발생하지 않는다.
                history.clear.assert_not_called()

    async def test_fixed_answer_is_streamed_without_llm_or_table(self):
        service = DefaultAnswerService.__new__(DefaultAnswerService)
        service._prompt = AnswerPromptLoader().load()
        result = MasterResult(
            status="EXCEPTION", thread_id="thread",
            classification=IntentClassification(
                refined_query="네 감사합니다", classification_type=ClassificationType.ACKNOWLEDGEMENT,
                agent_code=None,
            ),
        )
        prepared = await service.prepare(result)
        self.assertEqual("".join([t async for t in prepared.tokens]),
                         "네, 추가로 궁금한 사항이 있으면 말씀해 주세요.")
        self.assertEqual(prepared.renderables, [])
        self.assertEqual(prepared.source_documents, [])

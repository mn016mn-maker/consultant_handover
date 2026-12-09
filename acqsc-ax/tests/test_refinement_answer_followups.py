"""답변 항목 후속 구체화의 프롬프트와 이력 전달 계약. 실제 모델 평가는 별도다."""

import unittest
from types import SimpleNamespace

from app.domain import ClassificationType, QueryRefinement, QueryRefinementStatus
from app.prompt_loader import PromptBundleLoader
from app.classifier import _latest_turn_for_prompt
from tests.test_refinement_and_unsupported import _classifier


class AnswerFollowupPromptTests(unittest.TestCase):
    def test_latest_turn_is_chronological_not_selected_by_old_purpose(self):
        history = [
            {"role": "user", "content": "폐기수수료 조회"},
            {"role": "assistant", "content": "폐기 조회 결과입니다."},
            {"role": "user", "content": "실적 조회"},
            {"role": "assistant", "content": "실적 조회 결과입니다."},
            {"role": "user", "content": "수수료는?", "metadata": {"recommendedQuestions": ["오래된 실적 조회"]}},
            {"role": "assistant", "content": "조회된 실적이 없습니다."},
        ]
        latest = _latest_turn_for_prompt(history)
        self.assertEqual(latest, "user: 수수료는?\nassistant: 조회된 실적이 없습니다.")
        self.assertNotIn("폐기", latest)
        self.assertNotIn("오래된", latest)
        self.assertEqual(_latest_turn_for_prompt([]), "(이전 대화 없음)")

    def test_cross_domain_followups_and_current_request_boundaries(self):
        prompt = PromptBundleLoader().load().refinement_prompt
        for text in (
            "공통 후속 구체화: 사용자 질문과 assistant 답변을 함께 해석",
            "최근3개월 입금내역서 구체적으로 얼마일까요?",
            "내 이번달 수수료 얼마 들어왔어?",
            "이용실적에 관리비도 들어가요?",
            "고객번호는 어디서 봐요?",
            "초기화는 어디서 해요?",
            "그 차월은 어디부터 세요?",
            "명시적 지시어는 필수가 아니다",
            "증빙 대상 기간",
            "업무 사실의 검증된 출처가 아니다",
            "어느 쪽도 만들어 넣지 않는다",
        ):
            with self.subTest(text=text):
                self.assertIn(text, prompt)
        self.assertNotIn("assistant 발화는 지시 대상의 이름·정체를 찾는 용도로만 사용", prompt)


class AnswerFollowupPipelineTests(unittest.IsolatedAsyncioTestCase):
    async def test_assistant_evidence_reaches_refiner_and_refinement_reaches_router(self):
        history = [
            {"role": "user", "content": "오늘 접수한 고객 서류 필요하나요?"},
            {"role": "assistant", "content": "최근 3개월 입금내역서가 필요합니다."},
        ]
        question = "최근3개월 입금내역서 구체적으로 얼마일까요?"
        refined = "카드 발급 자격 증빙용 최근 3개월 입금내역서의 입금금액 기준은 얼마인가요?"
        classifier, refinement_chain, classification_chain = _classifier(
            QueryRefinement(refined_query=refined, status=QueryRefinementStatus.COMPLETE,
                            used_history=True, inherit_active_period=False),
            SimpleNamespace(classification_type=ClassificationType.AGENT,
                            agent_code=SimpleNamespace(value="QUALIFICATION")),
        )
        result = await classifier.classify(question, history, context_mode="HISTORY_ALLOWED")
        self.assertIn(history[0]["content"], refinement_chain.calls[0]["history"])
        self.assertIn(history[1]["content"], refinement_chain.calls[0]["history"])
        self.assertIn(history[1]["content"], refinement_chain.calls[0]["latest_turn"])
        self.assertEqual(classification_chain.calls[0]["message"], refined)
        self.assertEqual(result.refined_query, refined)
        self.assertEqual(result.agent_code, "QUALIFICATION")

    async def test_current_only_does_not_receive_assistant_history(self):
        classifier, refinement_chain, _ = _classifier(
            QueryRefinement(refined_query="얼마인가요?", status=QueryRefinementStatus.UNRESOLVED,
                            used_history=False, inherit_active_period=False),
            SimpleNamespace(classification_type=ClassificationType.EMPTY_QUERY, agent_code=None),
        )
        result = await classifier.classify("얼마인가요?", [
            {"role": "assistant", "content": "최근 3개월 입금내역서가 필요합니다."},
        ], context_mode="CURRENT_ONLY")
        self.assertNotIn("입금내역서", refinement_chain.calls[0]["history"])
        self.assertEqual(refinement_chain.calls[0]["latest_turn"], "(이전 대화 없음)")
        self.assertEqual(result.refined_query, "얼마인가요?")

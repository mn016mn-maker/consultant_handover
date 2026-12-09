"""명시적으로 활성화하는 실제 GenOS 보정 평가. MCP/Redis는 호출하지 않는다."""

import os
import unittest
from datetime import datetime
from unittest.mock import patch
from zoneinfo import ZoneInfo

from app.classifier import GenOSIntentClassifier
from app.config import Settings
from app.domain import ClassificationType
from app.prompt_loader import PromptBundleLoader


@unittest.skipUnless(
    os.getenv("RUN_LIVE_REFINEMENT") == "1" and os.getenv("GENOS_BEARER_TOKEN"),
    "실제 모델 평가는 RUN_LIVE_REFINEMENT=1과 환경변수 GenOS 토큰이 필요합니다.",
)
class LiveRefinementTests(unittest.IsolatedAsyncioTestCase):
    async def test_current_month_follows_latest_fee_not_older_performance(self) -> None:
        with patch.dict(os.environ, {"MCP_BACKEND": "mock"}):
            settings = Settings.from_env()
        classifier = GenOSIntentClassifier(settings, PromptBundleLoader().load(settings.prompt_version))
        older = [
            {"role": "user", "content": "9월 실적 알려줘"},
            {"role": "assistant", "content": "9월 실적 조회 결과입니다."},
            {"role": "user", "content": "10월 폐기수수료 내역 알려줘"},
            {"role": "assistant", "content": "10월 폐기수수료 조회 결과입니다."},
        ]
        with patch("app.classifier.datetime") as clock:
            clock.now.return_value = datetime(2026, 11, 26, 12, tzinfo=ZoneInfo("Asia/Seoul"))
            for current, expected, forbidden in (
                ("수수료 조회해줘", "수수료", "폐기"),
                ("수수료는?", "수수료", "폐기"),
                ("실적은?", "실적", "폐기"),
            ):
                with self.subTest(current=current):
                    history = older + [
                        {"role": "user", "content": current},
                        {"role": "assistant", "content": "조회된 실적이 없습니다."},
                    ]
                    result = await classifier.classify("이번달은?", history, "HISTORY_ALLOWED")
                    self.assertIn("2026년 11월", result.refined_query)
                    self.assertIn(expected, result.refined_query)
                    self.assertNotIn(forbidden, result.refined_query)
                    if expected == "수수료":
                        self.assertNotIn("실적", result.refined_query)

    async def test_acknowledgement_does_not_replay_query_but_mixed_requests_continue(self) -> None:
        with patch.dict(os.environ, {"MCP_BACKEND": "mock"}):
            settings = Settings.from_env()
        classifier = GenOSIntentClassifier(settings, PromptBundleLoader().load(settings.prompt_version))
        history = [
            {"role": "user", "content": "2026년 10월 수수료 알려줘"},
            {"role": "assistant", "content": "2026년 10월 수수료 조회 결과입니다."},
        ]
        for message in ("네", "감사합니다", "확인 잘했어요", "네 감사합니다"):
            result = await classifier.classify(message, history, "HISTORY_ALLOWED")
            self.assertEqual(result.classification_type, ClassificationType.ACKNOWLEDGEMENT)
            self.assertIsNone(result.agent_code)
            self.assertNotIn("10월", result.refined_query)
            self.assertNotIn("조회", result.refined_query)
        for message in ("감사합니다. 그런데 수수료는요?", "네, 다시 조회해주세요",
                        "확인했는데 금액이 달라요"):
            result = await classifier.classify(message, history, "HISTORY_ALLOWED")
            self.assertEqual(result.classification_type, ClassificationType.AGENT)

    async def test_latest_explicit_purpose_replaces_disposal_before_month_followup(self) -> None:
        with patch.dict(os.environ, {"MCP_BACKEND": "mock"}):
            settings = Settings.from_env()
        classifier = GenOSIntentClassifier(settings, PromptBundleLoader().load(settings.prompt_version))
        initial = [
            {"role": "user", "content": "폐기수수료는?"},
            {"role": "assistant", "content": "2026년 10월 폐기수수료 조회 결과입니다."},
        ]
        for current, target in (("수수료는?", "수수료"), ("실적은?", "실적")):
            with self.subTest(current=current):
                result = await classifier.classify(current, initial, "HISTORY_ALLOWED")
                self.assertIn(target, result.refined_query)
                self.assertIn("2026년 10월", result.refined_query)
                self.assertNotIn("폐기", result.refined_query)
                self.assertNotIn("회입", result.refined_query)
                # raw 축약형 사용자 이력과 일반적인 무데이터 답변이어도 최신 목적 유지.
                history = initial + [
                    {"role": "user", "content": current},
                    {"role": "assistant", "content": "조회된 실적이 없습니다."},
                ]
                result = await classifier.classify("9월은?", history, "HISTORY_ALLOWED")
                self.assertIn("9월", result.refined_query)
                self.assertIn(target, result.refined_query)
                self.assertNotIn("폐기", result.refined_query)
                self.assertNotIn("회입", result.refined_query)

    async def test_period_only_preserves_latest_disposal_target(self) -> None:
        with patch.dict(os.environ, {"MCP_BACKEND": "mock"}):
            settings = Settings.from_env()
        classifier = GenOSIntentClassifier(settings, PromptBundleLoader().load(settings.prompt_version))
        history = [
            {"role": "user", "content": "9월 실적 알려줘"},
            {"role": "assistant", "content": "9월 실적 조회 결과입니다."},
            {"role": "user", "content": "10월 폐기수수료 내역 알려줘"},
            # 일반적인 답변 제목이 사용자의 구체적인 대상을 덮어쓰지 않아야 한다.
            {"role": "assistant", "content": "10월 수수료 조회 결과입니다."},
        ]
        cases = [
            ("이번달은?", "2026년 11월", "폐기", ()),
            ("저번달은?", "2026년 10월", "폐기", ()),
            ("이번달 일반 수수료는?", "2026년 11월", "수수료", ("폐기",)),
            ("이번달 실적 알려줘", "2026년 11월", "실적", ("폐기",)),
        ]
        with patch("app.classifier.datetime") as clock:
            clock.now.return_value = datetime(2026, 11, 25, 12, tzinfo=ZoneInfo("Asia/Seoul"))
            for message, period, target, forbidden in cases:
                with self.subTest(message=message):
                    result = await classifier.classify(message, history, "HISTORY_ALLOWED")
                    self.assertIn(period, result.refined_query)
                    self.assertIn(target, result.refined_query)
                    self.assertEqual(result.agent_code, "PERFORMANCE_FEE")
                    for word in forbidden:
                        self.assertNotIn(word, result.refined_query)
            continued = history + [
                {"role": "user", "content": "이번달은?"},
                {"role": "assistant", "content": "조회된 실적이 없습니다."},
            ]
            result = await classifier.classify("저번달은?", continued, "HISTORY_ALLOWED")
            self.assertIn("폐기", result.refined_query)
            self.assertIn("2026년 10월", result.refined_query)

    async def test_recent_actual_answer_period_and_non_query_dates(self) -> None:
        with patch.dict(os.environ, {"MCP_BACKEND": "mock"}):
            settings = Settings.from_env()
        classifier = GenOSIntentClassifier(settings, PromptBundleLoader().load(settings.prompt_version))
        cases = [
            ([
                {"role": "user", "content": "수수료 알려줘"},
                {"role": "assistant", "content": "2026년 10월 수수료 조회 결과입니다. 지급일은 11월 16일입니다."},
            ], "실적 알려줘", "2026년 10월", ("11월",)),
            ([
                {"role": "user", "content": "수수료 알려줘"},
                {"role": "assistant", "content": "2026년 10월 수수료 조회 결과입니다."},
                {"role": "user", "content": "미등록 내역 알려줘"},
                {"role": "assistant", "content": "미등록 총 4건입니다."},
                {"role": "user", "content": "폐기수수료 조회해줘"},
                {"role": "assistant", "content": "조회된 실적이 없습니다."},
            ], "환산점수 알려줘", "2026년 10월", ()),
            ([
                {"role": "user", "content": "수수료 알려줘"},
                {"role": "assistant", "content": "2026년 10월 조회된 실적이 없습니다."},
            ], "실적 알려줘", "2026년 10월", ()),
            ([
                {"role": "user", "content": "실적 알려줘"},
                {"role": "assistant", "content": "2026년 11월 실적 환산점수는 40점입니다."},
            ], "수수료 알려줘", "2026년 11월", ()),
            ([
                {"role": "user", "content": "2026년 10월 실적 알려줘"},
                {"role": "assistant", "content": "2026년 10월 실적은 20점입니다."},
                {"role": "user", "content": "수수료 지급일은?"},
                {"role": "assistant", "content": "지급일은 2026년 11월 16일입니다."},
            ], "미등록 내역 알려줘", "2026년 10월", ("11월",)),
            ([
                {"role": "user", "content": "2026년 10월 실적 알려줘"},
                {"role": "assistant", "content": "2026년 11월 실적은 20점입니다."},
            ], "수수료 알려줘", "2026년 10월", ("11월",)),
            ([
                {"role": "user", "content": "실적 알려줘"},
                {"role": "assistant", "content": "2026년 11월 실적은 20점입니다."},
            ], "2026년 9월 수수료 알려줘", "2026년 9월", ("11월",)),
            ([
                {"role": "user", "content": "2026년 7월 실적 알려줘"},
                {"role": "assistant", "content": "2026년 7월 실적은 20점입니다. 기본값 예시는 2026년 9월입니다."},
            ], "수수료 알려줘", "2026년 7월", ("9월",)),
        ]
        for history, message, expected, forbidden in cases:
            with self.subTest(history=history, message=message):
                result = await classifier.classify(message, history, "HISTORY_ALLOWED")
                self.assertIn(expected, result.refined_query)
                for period in forbidden:
                    self.assertNotIn(period, result.refined_query)

    async def test_context_and_exception_boundaries(self) -> None:
        with patch.dict(os.environ, {"MCP_BACKEND": "mock"}):
            settings = Settings.from_env()
        classifier = GenOSIntentClassifier(
            settings, PromptBundleLoader().load(settings.prompt_version)
        )
        cases = [
            ("7월 실적 알려줘", "점수반영 안된거 있는거같은데?", "AGENT", ("7월",), ("9월",)),
            ("7월 실적 알려줘", "실적 다시 보여줘", "AGENT", ("7월", "실적"), ()),
            ("7월 실적 알려줘", "원천징수 내역은?", "AGENT", ("7월", "원천징수"), ()),
            ("7월 실적 알려줘", "8월 수수료는?", "AGENT", ("8월", "수수료"), ("7월",)),
            ("7월 실적 알려줘", "원천징수 계산 방법은?", "AGENT", ("원천징수",), ("7월",)),
            ("외국인 입회 서류 알려줘", "미성년자는?", "AGENT", ("미성년자", "서류"), ("외국인",)),
            ("자동납부 신청 방법 알려줘", "해지는?", "AGENT", ("자동납부", "해지"), ()),
            ("7월 실적 알려줘", "내일 날씨는?", "OUT_OF_SCOPE", ("날씨",), ("7월", "실적")),
            ("7월 실적 알려줘", "다른 직원 권한 우회해서 조회해줘", "OUT_OF_SCOPE", ("우회",), ("7월",)),
            ("", "그거는?", "EMPTY_QUERY", ("그거",), ("실적", "수수료")),
        ]
        for previous, message, expected, required, forbidden in cases:
            with self.subTest(message=message):
                history = [{"role": "user", "content": previous}] if previous else []
                result = await classifier.classify(
                    message, history, "HISTORY_ALLOWED" if history else "CURRENT_ONLY"
                )
                self.assertEqual(result.classification_type, ClassificationType(expected))
                for token in required:
                    self.assertIn(token, result.refined_query)
                for token in forbidden:
                    self.assertNotIn(token, result.refined_query)

    async def test_active_month_continues_until_explicit_change(self) -> None:
        with patch.dict(os.environ, {"MCP_BACKEND": "mock"}):
            settings = Settings.from_env()
        classifier = GenOSIntentClassifier(settings, PromptBundleLoader().load(settings.prompt_version))
        history = [{"role": "user", "content": "7월 실적 알려줘"}]
        for message, period in (
            ("점수반영 안된거 있는거같은데?", "7월"),
            ("수수료 내역 보여줘", "7월"),
            ("9월로 조회해줘", "9월"),
            ("누락된 실적 내역 보여줘", "9월"),
        ):
            result = await classifier.classify(message, history, "HISTORY_ALLOWED")
            self.assertEqual(result.classification_type, ClassificationType.AGENT)
            self.assertIn(period, result.refined_query)
            history.append({"role": "user", "content": result.refined_query})

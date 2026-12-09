import unittest
from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from app.classifier import GenOSIntentClassifier, _is_empty_refinement_error
from pydantic import ValidationError
from app.domain import ClassificationType, QueryRefinement, QueryRefinementStatus
from app.graph import MasterIntentGraph
from app.history import InMemoryChatHistoryStore
from app.mcp.scenarios.helpers import month_value
from app.query_period import active_month, month_in_history, month_parameter, current_relative_month
from app.subagents.prompt_loader import SubagentPromptLoader
from app.subagents.router import ScenarioSubagent, _create_output_model


def classifier_for(message, inherit=True):
    classifier = GenOSIntentClassifier.__new__(GenOSIntentClassifier)
    classifier._refinement_chain = AsyncMock()
    classifier._refinement_chain.ainvoke.return_value = QueryRefinement(
        refined_query=message, status=QueryRefinementStatus.COMPLETE,
        used_history=False, inherit_active_period=inherit,
    )
    classifier._classification_chain = AsyncMock()
    classifier._classification_chain.ainvoke.return_value = SimpleNamespace(
        classification_type=ClassificationType.AGENT,
        agent_code=SimpleNamespace(value="PERFORMANCE_FEE"),
    )
    return classifier


class PeriodTests(unittest.IsolatedAsyncioTestCase):
    async def test_empty_refinement_validation_recovers_original_without_retry(self):
        for value in ("", "   "):
            with self.subTest(value=value):
                try:
                    QueryRefinement(refined_query=value, status="COMPLETE",
                                    used_history=False, inherit_active_period=False)
                except ValidationError as exc:
                    error = exc
                classifier = classifier_for("unused")
                classifier._refinement_chain.ainvoke.side_effect = error
                result = await classifier.classify("수수료는?", [], "CURRENT_ONLY")
                self.assertEqual(result.refined_query, "수수료는?")
                self.assertEqual(classifier._refinement_chain.ainvoke.await_count, 1)
                self.assertEqual(classifier._classification_chain.ainvoke.call_args.args[0]["message"],
                                 "수수료는?")

    def test_empty_recovery_does_not_match_other_schema_failures(self):
        for payload in (
            dict(refined_query=None, status="COMPLETE", used_history=False, inherit_active_period=False),
            dict(refined_query="", status="INVALID", used_history=False, inherit_active_period=False),
        ):
            with self.assertRaises(ValidationError) as caught:
                QueryRefinement.model_validate(payload)
            self.assertFalse(_is_empty_refinement_error(caught.exception))
        self.assertFalse(_is_empty_refinement_error(RuntimeError("empty")))

    async def test_objective_change_inherits_latest_period_without_old_objective(self):
        history = [
            {"role": "user", "content": "2026년 9월 폐기수수료 조회"},
            {"role": "assistant", "content": "2026년 9월 폐기수수료 조회 결과입니다."},
            {"role": "user", "content": "실적은?"},
            {"role": "assistant", "content": "2026년 10월 실적은 20점입니다."},
        ]
        classifier = classifier_for("수수료는?", inherit=True)
        result = await classifier.classify("수수료는?", history, "HISTORY_ALLOWED")
        self.assertEqual(result.refined_query, "2026년 10월 수수료는?")
        self.assertEqual(classifier._classification_chain.ainvoke.call_args.args[0]["message"],
                         "2026년 10월 수수료는?")

    def test_relative_month_uses_request_calendar(self):
        for query, today, expected in (
            ("이번달은?", date(2026, 11, 26), "2026년 11월"),
            ("저번달 수수료", date(2026, 11, 26), "2026년 10월"),
            ("다음달은?", date(2026, 11, 26), "2026년 12월"),
            ("上个月的业绩", date(2026, 1, 1), "2025년 12월"),
            ("next month fees", date(2026, 12, 31), "2027년 1월"),
            ("그 저번달은?", date(2026, 11, 26), None),
            ("10월과 이번달 비교", date(2026, 11, 26), None),
            ("이번달과 저번달 비교", date(2026, 11, 26), None),
            ("이번달 15일", date(2026, 11, 26), None),
            ("이번달부터", date(2026, 11, 26), None),
        ):
            with self.subTest(query=query):
                self.assertEqual(current_relative_month(query, today), expected)

    async def test_wrong_relative_month_is_corrected_without_changing_objective(self):
        history = [
            {"role": "user", "content": "2026년 7월 수수료 조회"},
            {"role": "assistant", "content": "2026년 7월 수수료는 100원입니다."},
        ]
        for query, expected in (("이번달은?", "2026년 11월 수수료 조회"),
                                ("저번달은?", "2026년 10월 수수료 조회")):
            classifier = classifier_for("2026년 12월 수수료 조회")
            with patch("app.classifier.datetime") as clock:
                clock.now.return_value = datetime.fromisoformat("2026-11-26T00:10:00+09:00")
                result = await classifier.classify(query, history, "HISTORY_ALLOWED")
            self.assertEqual(result.refined_query, expected)
            inputs = classifier._refinement_chain.ainvoke.call_args.args[0]
            self.assertEqual(inputs["relative_period"], expected.replace(" 수수료 조회", ""))
            self.assertIn("2026년 7월 수수료 조회", inputs["latest_turn"])

    def test_actual_answer_month_fallback_and_false_date_exclusions(self):
        for answer, expected in (
            ("2026년 10월 수수료 조회 결과입니다.", "2026년 10월"),
            ("2026년 10월 실적은 20점입니다.", "2026년 10월"),
            ("2026년 10월 실적은 20.5점입니다.", "2026년 10월"),
            ("2026년 10월 조회된 실적이 없습니다.", "2026년 10월"),
            ("2026년 10월 수수료 조회 결과입니다. 지급일은 11월 16일입니다.", "2026년 10월"),
            ("기본값 예시는 2026년 10월 수수료 조회 결과입니다.", None),
            ("수수료 지급일은 2026년 11월 16일입니다.", None),
            ("2026년 10월부터 11월까지 수수료 조회 결과입니다.", None),
        ):
            with self.subTest(answer=answer):
                self.assertEqual(active_month([
                    {"role": "user", "content": "수수료 알려줘"},
                    {"role": "assistant", "content": answer},
                ]), expected)

    def test_latest_user_period_wins_same_turn_but_new_result_replaces_older_turn(self):
        history = [
            {"role": "user", "content": "2026년 9월 실적 알려줘"},
            {"role": "assistant", "content": "2026년 10월 실적은 20점입니다."},
        ]
        self.assertEqual(active_month(history), "2026년 9월")
        history += [
            {"role": "user", "content": "수수료 알려줘"},
            {"role": "assistant", "content": "2026년 11월 수수료 조회 결과입니다."},
        ]
        self.assertEqual(active_month(history), "2026년 11월")
        self.assertIsNone(active_month(history + [
            {"role": "user", "content": "비교해줘"},
            {"role": "assistant", "content": "10월과 11월 수수료 조회 결과입니다."},
        ]))
        self.assertIsNone(active_month(history + [
            {"role": "user", "content": "전체 기간 조회"},
            {"role": "assistant", "content": "10월 조회 결과입니다."},
        ]))
        history += [
            {"role": "user", "content": "미등록 내역 알려줘"},
            {"role": "assistant", "content": "조회된 실적이 없습니다."},
        ]
        self.assertEqual(active_month(history), "2026년 11월")

    async def test_only_missing_llm_month_is_supplemented_from_actual_answer(self):
        history = [
            {"role": "user", "content": "수수료 알려줘"},
            {"role": "assistant", "content": "2026년 10월 수수료 조회 결과입니다. 지급일은 11월 16일입니다."},
        ]
        for refined in ("폐기수수료 내역 알려줘", "2026년 11월 폐기수수료 내역 알려줘"):
            result = await classifier_for(refined).classify(
                "폐기수수료 내역 알려줘", history, "HISTORY_ALLOWED",
            )
            expected = ("2026년 10월 폐기수수료 내역 알려줘"
                        if refined == "폐기수수료 내역 알려줘" else refined)
            self.assertEqual(result.refined_query, expected)

    async def test_auxiliary_month_does_not_replace_llm_restored_target_and_period(self):
        result = await classifier_for("11월 폐기수수료 내역 알려줘").classify(
            "내역 알려줘", [{"role": "user", "content": "10월 폐기수수료 조회"}],
            "HISTORY_ALLOWED",
        )
        self.assertEqual(result.refined_query, "11월 폐기수수료 내역 알려줘")

    def test_latest_user_month_only_and_ambiguous_period_barrier(self):
        history = [{"role": "user", "content": "7월 실적 알려줘"}]
        self.assertEqual(active_month(history + [
            {"role": "assistant", "content": "9월 기본값 안내"},
            {"role": "user", "content": "점수반영 안된거 있는거같은데?"},
        ]), "7월")
        for text, expected in (
            ("9월로 조회해줘", "9월"), ("2025년 7월 조회", "2025년 7월"),
            ("202607 실적", "2026년 7월"), ("전체 기간 조회", None),
            ("이번 달 조회", None), ("7월과 9월 비교", None),
            ("2025년 내역", None), ("7월 15일 내역", None),
            ("7월부터 조회", None), ("최근 3개월", None),
        ):
            with self.subTest(text=text):
                self.assertEqual(active_month(history + [{"role": "user", "content": text}]), expected)

    async def test_period_survives_saved_turns_and_changes_to_september(self):
        store = InMemoryChatHistoryStore()
        graph = MasterIntentGraph.__new__(MasterIntentGraph)
        graph._history_store = store
        graph._history_limit = 10
        await store.append_message(employee_id="e", session_id="s", agent_code="PERFORMANCE_FEE",
                                   role="user", content="7월 실적 알려줘", message_id="initial")
        turns = [("점수반영 안된거 있는거같은데?", "7월"),
                 ("누락 내역 보여줘", "7월"), ("수수료 내역 보여줘", "7월"),
                 ("9월로 조회해줘", "9월"), ("점수반영 안된 내역 보여줘", "9월")]
        for index, (message, expected) in enumerate(turns):
            history = await store.get_recent("e", "s", "PERFORMANCE_FEE", 10)
            classifier = classifier_for(message)
            result = await classifier.classify(message, history, "HISTORY_ALLOWED")
            self.assertIn(expected, result.refined_query)
            self.assertEqual(classifier._classification_chain.ainvoke.call_args.args[0]["message"],
                             result.refined_query)
            await graph._persist_user_message({
                "classification": result.model_dump(mode="json"),
                "employee_id": "e", "session_id": "s", "message_id": str(index),
            })
        self.assertEqual(active_month(await store.get_recent("e", "s", "PERFORMANCE_FEE", 10)), "9월")
        self.assertEqual(await store.get_recent("e", "s", "RP", 10), [])

    async def test_explicit_period_and_non_period_questions_are_not_overwritten(self):
        history = [{"role": "user", "content": "7월 실적 알려줘"}]
        for message, inherit in (("9월 실적", True), ("이번 달 실적", True),
                                 ("전체 기간 실적", True), ("수수료 계산 방법", False),
                                 ("내일 날씨는?", False)):
            result = await classifier_for(message, inherit).classify(message, history, "HISTORY_ALLOWED")
            self.assertEqual(result.refined_query, message)
        result = await classifier_for("누락 내역 보여줘").classify("누락 내역 보여줘", [], "CURRENT_ONLY")
        self.assertEqual(result.refined_query, "누락 내역 보여줘")

    async def test_current_only_passes_clock_and_keeps_relative_period_refinement(self):
        # 모델의 날짜 계산 품질이 아니라 이력 없이도 보정 결과가 전달되는 계약을 검증한다.
        for month, expected in ((10, "2026년 9월 실적"), (1, "2025년 12월 실적")):
            with self.subTest(month=month):
                classifier = classifier_for(expected, inherit=False)
                with patch("app.classifier.datetime") as clock:
                    clock.now.return_value = datetime.fromisoformat(
                        f"2026-{month:02d}-01T12:00:00+09:00"
                    )
                    result = await classifier.classify(
                        "전월 실적", [{"role": "user", "content": "7월 실적"}], "CURRENT_ONLY"
                    )
                inputs = classifier._refinement_chain.ainvoke.call_args.args[0]
                self.assertEqual(inputs["history"], "(이전 대화 없음)")
                self.assertEqual(inputs["context_mode"], "CURRENT_ONLY")
                self.assertEqual(inputs["current_time"], f"2026-{month:02d}-01T12:00:00+09:00")
                self.assertEqual(result.refined_query, expected)
                self.assertEqual(
                    classifier._classification_chain.ainvoke.call_args.args[0]["message"], expected
                )

    async def test_llm_selected_period_is_not_overwritten_by_auxiliary_candidate(self):
        result = await classifier_for("9월 누락 내역 보여줘").classify(
            "누락 내역 보여줘", [{"role": "user", "content": "7월 실적"}], "HISTORY_ALLOWED"
        )
        self.assertEqual(result.refined_query, "9월 누락 내역 보여줘")

    async def test_llm_reads_spaced_answer_period_despite_stale_auxiliary_candidate(self):
        history = [
            {"role": "user", "content": "2026년 9월 실적 알려줘"},
            {"role": "assistant", "content": "2026년 9월 실적은 20점입니다."},
            {"role": "user", "content": "수수료 알려줘"},
            {"role": "assistant", "content": "2026 년 10 월 기준, 총 30만원으로 확인됩니다."},
        ]
        # 의미 판정 자체를 모사하지 않고 LLM의 기간 선택 보존 및 원문 전달을 검증한다.
        classifier = classifier_for("2026년 10월 실적은?", inherit=True)
        result = await classifier.classify("실적은?", history, "HISTORY_ALLOWED")
        self.assertEqual(result.refined_query, "2026년 10월 실적은?")
        inputs = classifier._refinement_chain.ainvoke.call_args.args[0]
        self.assertIn("2026 년 10 월 기준", inputs["latest_turn"])

    async def test_assistant_period_is_not_overwritten_by_older_user_candidate(self):
        history = [
            {"role": "user", "content": "2026년 10월 실적 알려줘"},
            {"role": "assistant", "content": "2026년 10월 실적은 10점입니다."},
            {"role": "user", "content": "실적 다시 알려줘"},
            {"role": "assistant", "content": "2026년 11월 조회 결과는 20점입니다. 지급일은 12월 16일입니다."},
        ]
        classifier = classifier_for("2026년 11월 수수료 알려줘")
        result = await classifier.classify("수수료 알려줘", history, "HISTORY_ALLOWED")
        self.assertEqual(result.refined_query, "2026년 11월 수수료 알려줘")
        self.assertEqual(classifier._classification_chain.ainvoke.call_args.args[0]["message"],
                         result.refined_query)

    async def test_assistant_only_period_and_explicit_current_period(self):
        history = [
            {"role": "user", "content": "실적 알려줘"},
            {"role": "assistant", "content": "2026년 11월 실적은 20점입니다."},
        ]
        result = await classifier_for("2026년 11월 수수료 알려줘").classify(
            "수수료 알려줘", history, "HISTORY_ALLOWED",
        )
        self.assertEqual(result.refined_query, "2026년 11월 수수료 알려줘")
        result = await classifier_for("2026년 9월 수수료 알려줘").classify(
            "2026년 9월 수수료 알려줘", history, "HISTORY_ALLOWED",
        )
        self.assertEqual(result.refined_query, "2026년 9월 수수료 알려줘")

    async def test_semantic_period_rejection_does_not_revive_old_user_month(self):
        # 보정기가 일반 설명 또는 모호한 비교로 판정했다면 과거 월을 강제하지 않는다.
        history = [
            {"role": "user", "content": "10월 실적 알려줘"},
            {"role": "assistant", "content": "10월과 11월 비교 결과입니다."},
        ]
        for message in ("수수료 지급 기준은?", "수수료 알려줘"):
            result = await classifier_for(message, inherit=False).classify(
                message, history, "HISTORY_ALLOWED",
            )
            self.assertEqual(result.refined_query, message)

    def test_history_month_grounding_normalizes_spelling_and_ignores_metadata(self):
        history = [{
            "role": "assistant", "content": "202611 실적과 12월 지급일 안내",
            "metadata": {"recommendedQuestions": ["2027년 1월 실적"]},
        }]
        self.assertTrue(month_in_history("2026년 11월", history))
        self.assertTrue(month_in_history("12월", history))
        self.assertFalse(month_in_history("2027년 1월", history))
        self.assertFalse(month_in_history("2026년 10월", history))

    async def test_explicit_month_beats_subagent_default_and_reaches_payload(self):
        bundle = SubagentPromptLoader().load_one(directory="performance-fee")
        scenario, detail = next((scenario, detail) for scenario in bundle.manifest["scenarios"]
                                for detail in scenario["details"] if detail["name"] == "환산 미반영 내역 조회")
        for value in (None, "202609"):
            agent = ScenarioSubagent.__new__(ScenarioSubagent)
            agent._bundle = bundle
            agent._output_model = _create_output_model(bundle)
            agent._detail_by_code = {detail["code"]: (scenario, detail)}
            agent._chain = AsyncMock()
            agent._chain.ainvoke.return_value = SimpleNamespace(matches=[SimpleNamespace(
                scenario_code=scenario["code"], detail_scenario_code=detail["code"],
                parameters=SimpleNamespace(model_dump=lambda: {"closing_year_month": value}),
            )])
            result = await agent.classify("7월 점수반영 안된거 있는거같은데?", today=date(2026, 9, 10))
            self.assertEqual(result.parameters["closing_year_month"], "202607")
            self.assertEqual(month_value(result.parameters, today=date(2026, 9, 10), default_month="CURRENT"),
                             "202607")

    def test_month_parameter_does_not_collapse_ranges_or_relative_dates(self):
        for query in ("7월과 9월", "7월 15일", "이번 달", "7월부터", "최근 3개월"):
            self.assertIsNone(month_parameter(query, date(2026, 9, 10)))
        self.assertEqual(month_parameter("2025년 7월 실적", date(2026, 9, 10)), "202507")

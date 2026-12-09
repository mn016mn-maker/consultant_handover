"""LLM 구조화 출력의 필드 조합·형식 불일치가 요청 전체를 실패시키지 않는지 검증한다.

strict JSON Schema는 필드 사이의 조건(예: status가 COMPLETE가 아니면
used_history=false)을 표현할 수 없고, 서버가 pattern·항목 수 제약을 디코딩에서
지키는지도 보장되지 않는다. 이런 출력은 예외 대신 안전한 값으로 정규화한다.
"""

import json
import unittest
from types import SimpleNamespace
from typing import get_args
from unittest.mock import AsyncMock

from app.classifier import GenOSIntentClassifier
from app.domain import (
    ClassificationType,
    QueryRefinement,
    QueryRefinementStatus,
    create_structured_output_model,
)
from app.subagents.prompt_loader import SubagentPromptLoader
from app.subagents.router import _create_output_model, _normalize_parameters


class QueryRefinementNormalizationTests(unittest.TestCase):
    def test_unresolved_with_used_history_is_normalized_not_rejected(self) -> None:
        for status in ("UNRESOLVED", "CONTEXT_REQUIRED"):
            with self.subTest(status=status):
                # LangChain이 사용하는 JSON 파싱 경로와 동일하게 검증한다.
                refinement = QueryRefinement.model_validate_json(json.dumps({
                    "refined_query": "그건?",
                    "status": status,
                    "used_history": True,
                    "inherit_active_period": True,
                }))
                self.assertEqual(refinement.status, QueryRefinementStatus(status))
                self.assertFalse(refinement.used_history)
                self.assertFalse(refinement.inherit_active_period)

    def test_complete_result_keeps_history_flags(self) -> None:
        refinement = QueryRefinement(
            refined_query="2026년 6월 수수료 조회해줘",
            status="COMPLETE",
            used_history=True,
            inherit_active_period=True,
        )
        self.assertTrue(refinement.used_history)
        self.assertTrue(refinement.inherit_active_period)

    def test_empty_refined_query_is_still_rejected_for_existing_recovery(self) -> None:
        # 빈 보정문은 classifier의 _is_empty_refinement_error 복구 경로가 처리한다.
        with self.assertRaises(ValueError):
            QueryRefinement(
                refined_query=" ",
                status="COMPLETE",
                used_history=False,
                inherit_active_period=False,
            )


class IntentOutputNormalizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.model = create_structured_output_model(("PERFORMANCE_FEE", "RP"))

    def test_agent_without_code_becomes_empty_query(self) -> None:
        output = self.model.model_validate_json(json.dumps({
            "refined_query": "실적",
            "classification_type": "AGENT",
            "agent_code": None,
        }))
        self.assertEqual(output.classification_type, ClassificationType.EMPTY_QUERY)
        self.assertIsNone(output.agent_code)

    def test_exception_type_drops_agent_code(self) -> None:
        output = self.model.model_validate_json(json.dumps({
            "refined_query": "날씨 알려줘",
            "classification_type": "OUT_OF_SCOPE",
            "agent_code": "RP",
        }))
        self.assertEqual(output.classification_type, ClassificationType.OUT_OF_SCOPE)
        self.assertIsNone(output.agent_code)

    def test_empty_refined_query_is_ignored_because_classifier_discards_it(self) -> None:
        output = self.model.model_validate_json(json.dumps({
            "refined_query": "",
            "classification_type": "AGENT",
            "agent_code": "RP",
        }))
        self.assertEqual(output.agent_code.value, "RP")

    def test_unknown_agent_code_is_still_rejected(self) -> None:
        # enum 자체는 스키마가 강제하는 값이므로 계속 엄격하게 검증한다.
        with self.assertRaises(ValueError):
            self.model.model_validate({
                "refined_query": "질문",
                "classification_type": "AGENT",
                "agent_code": "UNKNOWN",
            })


class SubagentParameterNormalizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundles = SubagentPromptLoader().load_all()

    def _performance_fee_detail(self, code: str) -> dict:
        manifest = self.bundles["PERFORMANCE_FEE"].manifest
        for scenario in manifest["scenarios"]:
            for detail in scenario["details"]:
                if detail["code"] == code:
                    return detail
        raise AssertionError(code)

    def test_schema_still_sends_format_constraints_to_llm(self) -> None:
        schema = json.dumps(
            _create_output_model(self.bundles["PERFORMANCE_FEE"]).model_json_schema()
        )
        self.assertIn('"pattern": "^[0-9]{6}$"', schema)
        self.assertIn('"maxItems"', schema)

    def test_malformed_month_is_parsed_then_treated_as_missing(self) -> None:
        model = _create_output_model(self.bundles["PERFORMANCE_FEE"])
        output = model.model_validate_json(json.dumps({
            "status": "MATCHED",
            "matches": [{
                "scenario_code": "PERFORMANCE_SUMMARY",
                "detail_scenario_code": "PERFORMANCE_SUMMARY_TOTAL",
                "parameters": {"closing_year_month": "2026-12", "reference_date": None},
            }],
        }))
        normalized = _normalize_parameters(
            raw=output.matches[0].parameters.model_dump(),
            manifest=self.bundles["PERFORMANCE_FEE"].manifest,
            detail=self._performance_fee_detail("PERFORMANCE_SUMMARY_TOTAL"),
        )
        self.assertEqual(normalized["closing_year_month"], "")

    def test_valid_month_is_kept(self) -> None:
        normalized = _normalize_parameters(
            raw={"closing_year_month": "202612", "reference_date": None},
            manifest=self.bundles["PERFORMANCE_FEE"].manifest,
            detail=self._performance_fee_detail("PERFORMANCE_SUMMARY_TOTAL"),
        )
        self.assertEqual(normalized["closing_year_month"], "202612")

    def test_duplicate_matches_over_schema_limit_are_parsed(self) -> None:
        model = _create_output_model(self.bundles["PERFORMANCE_FEE"])
        match = {
            "scenario_code": "PERFORMANCE_SUMMARY",
            "detail_scenario_code": "PERFORMANCE_SUMMARY_TOTAL",
            "parameters": {"closing_year_month": None, "reference_date": None},
        }
        limit = json.loads(json.dumps(model.model_json_schema()))["properties"]["matches"]["maxItems"]
        output = model.model_validate({"status": "MATCHED", "matches": [match] * (limit + 1)})
        self.assertEqual(len(output.matches), limit + 1)

    def test_empty_matches_are_still_rejected(self) -> None:
        model = _create_output_model(self.bundles["PERFORMANCE_FEE"])
        with self.assertRaises(ValueError):
            model.model_validate({"status": "MATCHED", "matches": []})

    def test_keyword_lists_are_truncated_and_empty_lists_accepted(self) -> None:
        bundle = self.bundles["RP"]
        manifest = bundle.manifest
        list_names = [
            name for name, definition in manifest["parameter_definitions"].items()
            if definition.get("value_type") == "string_list"
        ]
        self.assertTrue(list_names)
        name = list_names[0]
        max_items = int(manifest["parameter_definitions"][name].get("max_items", 10))
        detail = next(
            detail
            for scenario in manifest["scenarios"]
            for detail in scenario["details"]
            if name in detail.get("parameters", [])
        )
        too_many = [f"키워드{index}" for index in range(max_items + 3)]
        normalized = _normalize_parameters(raw={name: too_many}, manifest=manifest, detail=detail)
        self.assertEqual(normalized[name], too_many[:max_items])

        # 빈 키워드 배열도 파싱 단계에서 실패시키지 않는다(정규화가 기본값 처리).
        match_model = get_args(
            _create_output_model(bundle).model_fields["matches"].annotation
        )[0]
        parameters_model = match_model.model_fields["parameters"].annotation
        payload = {field: None for field in parameters_model.model_fields}
        payload[name] = []
        self.assertEqual(getattr(parameters_model.model_validate(payload), name), [])


class UsedHistoryErrorReproductionTests(unittest.IsolatedAsyncioTestCase):
    """운영에서 발생한 '문맥을 확정하지 못한 결과는 used_history=true일 수 없습니다' 재현.

    실제 LLM은 이 출력을 재현하기 어려우므로 LLM 응답 JSON만 고정값으로 주입한다.
    주입된 JSON은 운영 오류와 같은 파싱 경로(QueryRefinement.model_validate_json)를
    지나고, 이후 분류기 후처리와 마스터 분류는 실제 코드로 실행된다.
    """

    # 운영에서 오류를 일으킨 LLM 응답 형태: 미확정인데 used_history=true
    PROBLEM_LLM_JSON = json.dumps({
        "refined_query": "그건?",
        "status": "UNRESOLVED",
        "used_history": True,
        "inherit_active_period": False,
    })

    def _classifier(self) -> GenOSIntentClassifier:
        classifier = GenOSIntentClassifier.__new__(GenOSIntentClassifier)

        async def fake_refinement_llm(_inputs):
            # LangChain이 LLM 응답 문자열을 파싱하는 단계와 동일한 호출
            return QueryRefinement.model_validate_json(self.PROBLEM_LLM_JSON)

        classifier._refinement_chain = AsyncMock()
        classifier._refinement_chain.ainvoke.side_effect = fake_refinement_llm
        classifier._classification_chain = AsyncMock()
        classifier._classification_chain.ainvoke.return_value = SimpleNamespace(
            classification_type=ClassificationType.EMPTY_QUERY,
            agent_code=None,
        )
        classifier._endpoint = classifier._model = "test"
        classifier._max_retries = 0
        return classifier

    async def test_problem_llm_output_no_longer_fails_the_request(self) -> None:
        classifier = self._classifier()
        history = [
            {"role": "user", "content": "수수료 조회해줘"},
            {"role": "assistant", "content": "조회 결과입니다."},
        ]

        # As-Is: 이 호출에서 ValidationError가 발생해 요청 전체가 실패했다.
        result = await classifier.classify("그건?", history, "HISTORY_ALLOWED")

        # To-Be: 오류 없이 원문 질문으로 마스터 분류까지 진행된다.
        self.assertEqual(result.refined_query, "그건?")
        self.assertEqual(classifier._refinement_chain.ainvoke.await_count, 1)
        self.assertEqual(classifier._classification_chain.ainvoke.await_count, 1)
        sent = classifier._classification_chain.ainvoke.call_args.args[0]
        self.assertEqual(sent["message"], "그건?")
        self.assertEqual(sent["refinement_status"], "UNRESOLVED")


if __name__ == "__main__":
    unittest.main()

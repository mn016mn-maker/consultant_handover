"""RP 점수 조회와 점수 기준 문의의 마스터 라우팅 경계 회귀 테스트."""

import unittest

from app.prompt_loader import PromptBundleLoader
from app.subagents.prompt_loader import SubagentPromptLoader
from app.subagents.router import _create_output_model
from pydantic import ValidationError


class RpScoreMasterRoutingPromptTests(unittest.TestCase):
    def test_rp_score_query_is_performance_fee_only(self) -> None:
        bundle = PromptBundleLoader().load()

        self.assertIn("`RP 몇점이에요?`", bundle.system_prompt)
        self.assertIn("해당 조회의 agent_code는 항상 PERFORMANCE_FEE다", bundle.system_prompt)
        self.assertNotIn("공통 업무", bundle.system_prompt)
        self.assertIn("복합내역조회", bundle.system_prompt)
        self.assertIn("미반영건 조회", bundle.system_prompt)
        self.assertNotIn("LangGraph가 분류 이후", bundle.system_prompt)
        self.assertIn("`RP 연결하면 몇 점 인정돼?`", bundle.system_prompt)
        self.assertIn("원칙을 명시한 질문만 `FEE_POLICY`", bundle.system_prompt)

    def test_rp_schema_rejects_conversion_details_but_performance_fee_keeps_them(self) -> None:
        loader = SubagentPromptLoader()
        rp = loader.load_one(directory="rp")
        fee = loader.load_one(directory="performance-fee")
        codes = lambda bundle: {
            detail["code"]
            for scenario in bundle.manifest["scenarios"]
            for detail in scenario["details"]
        }
        conversion = {"COMPOSITE_CONVERSION_SCORE", "COMPOSITE_CONVERSION_EXCLUDED"}
        self.assertFalse(conversion & codes(rp))
        self.assertTrue(conversion <= codes(fee))
        self.assertIn("APARTMENT_RP_LIST", codes(rp))
        self.assertIn("SOCIAL_INSURANCE_AUTOPAY_GUIDE", codes(rp))
        self.assertNotIn("scenarios/03_composite_conversion.md", rp.files)
        self.assertNotIn("COMPOSITE_CONVERSION", rp.system_prompt)
        model = _create_output_model(rp)
        parameters = {name: None for name in rp.manifest["parameter_definitions"]}
        for detail in conversion:
            with self.subTest(detail=detail), self.assertRaises(ValidationError):
                model.model_validate({"status": "MATCHED", "matches": [{
                    "scenario_code": "COMPOSITE_CONVERSION",
                    "detail_scenario_code": detail,
                    "parameters": parameters,
                }]})


if __name__ == "__main__":
    unittest.main()

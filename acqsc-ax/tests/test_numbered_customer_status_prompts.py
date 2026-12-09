"""번호 지정 개인 상태 조회의 분류 지침·고정안내 계약을 검증한다. 실제 LLM 평가는 별도다."""

import unittest

from app.prompt_loader import PromptBundleLoader
from app.subagents.prompt_loader import SubagentPromptLoader
from app.subagents.fixed_responses import get_subagent_fixed_response
from app.subagents.router import _create_output_model


class NumberedCustomerStatusPromptTests(unittest.TestCase):
    def test_master_includes_both_status_routes_and_non_customer_exclusions(self):
        bundle = PromptBundleLoader().load()
        prompt = bundle.system_prompt
        for example in (
            "접수번호 1238472 진행상황 알려줘", "고객번호129335 진행내역 알려줘",
            "고객번호 136 배송내역 알려줘", "고객번호 136 자동이체 연결 됐어?",
            "진행내역 알려줘 번호 1238472", "오류코드 503 해결",
        ):
            with self.subTest(example=example):
                self.assertIn(example, prompt)
        self.assertIn("ACCESS_RESTRICTION", prompt)
        self.assertIn("RP_CUSTOMER_PAYMENT_GUIDANCE", prompt)

    def test_performance_both_restricted_details_are_fixed_and_parameterless(self):
        bundle = SubagentPromptLoader().load_one(directory="performance-fee")
        _create_output_model(bundle)
        self.assertIn("번호로 특정한 진행·배송 내역도 개인 상세정보다", bundle.system_prompt)
        self.assertIn("번호의 길이·위치·띄어쓰기", bundle.system_prompt)
        details = {d["code"]: d for s in bundle.manifest["scenarios"] for d in s["details"]}
        for code in ("CUSTOMER_PERFORMANCE_DETAIL_REQUEST", "CUSTOMER_UNREGISTERED_IDENTITY_REQUEST"):
            self.assertEqual(details[code]["parameters"], [])
            self.assertIsNotNone(get_subagent_fixed_response("PERFORMANCE_FEE", code))
            self.assertIn("번호", details[code]["description"])

    def test_rp_numbered_connection_status_remains_fixed_not_guide_or_apartment(self):
        bundle = SubagentPromptLoader().load_one(directory="rp")
        _create_output_model(bundle)
        self.assertIn("고객번호 136 자동이체 연결 됐어?", bundle.system_prompt)
        self.assertIn("자동이체 연결상태 알려줘 번호 129335", bundle.system_prompt)
        self.assertIn("전환 가능 조건 문의", bundle.system_prompt)
        detail = next(d for s in bundle.manifest["scenarios"] for d in s["details"]
                      if d["code"] == "RP_CUSTOMER_PAYMENT_GUIDANCE")
        self.assertEqual(detail["parameters"], [])
        self.assertIn("번호를 주소로 해석하지 않음", detail["description"])
        self.assertIsNotNone(get_subagent_fixed_response("RP", "RP_CUSTOMER_PAYMENT_GUIDANCE"))

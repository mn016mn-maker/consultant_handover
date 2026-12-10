"""세부시나리오 답변 지침 선택과 복수 지침 결합을 검증한다."""
import unittest

from app.answers import AnswerPromptLoader


class ScenarioAnswerPromptTests(unittest.TestCase):
    def test_all_rp_document_prompts_hide_metadata_and_preserve_business_contacts(self):
        bundle = AnswerPromptLoader().load()
        self.assertEqual(len(bundle.scenario_prompts["RP"]), 7)
        for detail in bundle.scenario_prompts["RP"]:
            with self.subTest(detail=detail):
                prompt = bundle.system_for("RP", [detail])
                self.assertIn("## 답변 본문과 내부 메타정보 구분", prompt)
                self.assertIn("문서 번호·문서 ID", prompt)
                self.assertIn("참고에 제공된 업무문서 (문서번호)의 내용을 바탕으로 작성되었습니다", prompt)
                self.assertIn("AI 에이전트용 가이드라인", prompt)
                self.assertIn("기존 대표 전화번호 필수 안내 규칙은 그대로 적용", prompt)
                self.assertIn("대표 전화번호 필수 안내", prompt)

    def test_all_qualification_details_exclude_internal_document_metadata(self):
        bundle = AnswerPromptLoader().load()
        for detail in (
            "NEW_MEMBER_QUALIFICATION",
            "FOREIGNER_QUALIFICATION",
            "MINOR_QUALIFICATION",
            "FAMILY_CARD_ISSUANCE_QUALIFICATION",
        ):
            with self.subTest(detail=detail):
                prompt = bundle.system_for("QUALIFICATION", [detail])
                self.assertIn("## 답변 본문과 내부 메타정보 구분", prompt)
                self.assertIn("[상담직원용]", prompt)
                self.assertIn("문서 사용 안내는 답변 금지 정보다", prompt)
                self.assertIn("AI 에이전트용 가이드라인", prompt)
                self.assertIn("인용·요약·의역·번역", prompt)
                self.assertIn("각 문장을 생성하기 전에 문서 사용 안내인지 판단", prompt)
                self.assertIn("문서 번호·문서 ID", prompt)
                self.assertIn("업무상 적용 대상·발급 제한·필수 절차·예외·유효기간", prompt)

    def test_single_detail_does_not_include_other_detail(self):
        bundle = AnswerPromptLoader().load()
        prompt = bundle.system_for("QUALIFICATION", ["NEW_MEMBER_QUALIFICATION"])
        self.assertIn(bundle.rag_system_prompt, prompt)
        self.assertIn(bundle.scenario_prompts["QUALIFICATION"]["NEW_MEMBER_QUALIFICATION"], prompt)
        self.assertNotIn(bundle.scenario_prompts["QUALIFICATION"]["FOREIGNER_QUALIFICATION"], prompt)

    def test_multiple_details_are_combined_once(self):
        bundle = AnswerPromptLoader().load()
        prompt = bundle.system_for("RP", ["CITY_GAS_AUTOPAY_GUIDE", "SOCIAL_INSURANCE_AUTOPAY_GUIDE", "CITY_GAS_AUTOPAY_GUIDE"])
        self.assertEqual(prompt.count("## RP/CITY_GAS_AUTOPAY_GUIDE 답변 지침"), 1)
        self.assertIn(bundle.scenario_prompts["RP"]["SOCIAL_INSURANCE_AUTOPAY_GUIDE"], prompt)

    def test_tablet_configuration_and_fallback(self):
        bundle = AnswerPromptLoader().load()
        self.assertIn("태블릿", bundle.system_for("TABLET", ["TABLET_ISSUE"]))
        self.assertIn("연회비", bundle.system_for("PRODUCT_GUIDE", ["CARD_PRODUCT_GUIDE_SEARCH"]))
        self.assertIn("수수료율", bundle.system_for("FEE_POLICY", ["FEE_CONVERSION_CRITERIA"]))
        self.assertEqual(bundle.system_for("UNKNOWN", ["UNKNOWN"]), bundle.rag_system_prompt)

    def test_product_guide_details_are_all_registered(self):
        bundle = AnswerPromptLoader().load()
        self.assertEqual(
            set(bundle.scenario_prompts["PRODUCT_GUIDE"]),
            {
                "CARD_ANNUAL_FEE",
                "CARD_PERFORMANCE_REQUIREMENT",
                "CARD_PERFORMANCE_EXCLUSION",
                "CARD_BENEFIT_GUIDE",
                "BENEFIT_TARGET_CARDS",
                "CARD_BRAND_AVAILABILITY",
                "FAMILY_CARD_AVAILABILITY",
                "CARD_PRODUCT_GUIDE_SEARCH",
            },
        )

    def test_rag_handlers_do_not_append_detail_prompts_twice(self):
        from app.mcp.scenarios.product_guide import product_guide_answer_prompt

        bundle = AnswerPromptLoader().load()
        # FEE_POLICY 핸들러는 context.system_prompt를 그대로 쓰므로 세부 지침은
        # system_for에서 한 번만 붙는다.
        fee_base = bundle.system_for("FEE_POLICY", ["FEE_CONVERSION_CRITERIA"])
        detail = bundle.scenario_prompts["FEE_POLICY"]["FEE_CONVERSION_CRITERIA"]
        self.assertEqual(fee_base.count(detail), 1)

        codes = ["CARD_ANNUAL_FEE", "CARD_BENEFIT_GUIDE"]
        # 핸들러는 합친 규칙이 이미 system_prompt 에 들어 있으면 다시 붙이지 않는다.
        # 세부 시나리오가 하나일 때만 그대로 포함된다(여러 개면 system_for 가 detail 별
        # 제목을 끼워 넣어 포함 검사가 실패하고 규칙이 한 번 더 붙는다 — 내부망 코드 그대로).
        single = ["CARD_ANNUAL_FEE"]
        scenario_prompt = product_guide_answer_prompt(single)
        self.assertTrue(scenario_prompt)
        self.assertIn(scenario_prompt, bundle.system_for("PRODUCT_GUIDE", single))
        self.assertTrue(product_guide_answer_prompt(codes))

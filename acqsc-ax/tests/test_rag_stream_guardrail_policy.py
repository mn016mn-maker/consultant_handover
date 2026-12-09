"""세부 시나리오별 SSE 가드레일 정책 계약."""

from app.mcp.scenarios.registry import get_scenario_handler_spec


def test_document_rag_details_guard_each_llm_chunk() -> None:
    rag_details = (
        ("QUALIFICATION", "NEW_MEMBER_QUALIFICATION"),
        ("QUALIFICATION", "FOREIGNER_QUALIFICATION"),
        ("QUALIFICATION", "MINOR_QUALIFICATION"),
        ("QUALIFICATION", "FAMILY_CARD_ISSUANCE_QUALIFICATION"),
        ("RP", "APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE"),
        ("RP", "CITY_GAS_AUTOPAY_GUIDE"),
        ("RP", "SOCIAL_INSURANCE_AUTOPAY_GUIDE"),
        ("RP", "ELECTRICITY_TV_FEE_AUTOPAY_GUIDE"),
        ("RP", "SAMSUNG_POSTPAID_HIPASS_CARD_GUIDE"),
        ("RP", "PAYMENT_NOTIFICATION_SERVICE_GUIDE"),
        ("RP", "PAYMENT_DATE_CREDIT_PERIOD_GUIDE"),
    )

    for agent_code, detail_code in rag_details:
        spec = get_scenario_handler_spec(agent_code, detail_code)
        assert spec is not None
        assert spec.rag_output_handler is not None
        assert spec.answer_stream_policy == "guard_each_chunk"


def test_query_details_keep_whole_answer_guardrail() -> None:
    query_details = (
        ("PERFORMANCE_FEE", "PERFORMANCE_SUMMARY_TOTAL"),
        ("PERFORMANCE_FEE", "COMPOSITE_CONVERSION_SCORE"),
        ("PERFORMANCE_FEE", "FEE_ITEM_DETAILS"),
        ("RP", "APARTMENT_RP_LIST"),
        ("RP", "COMPOSITE_CONVERSION_SCORE"),
    )

    for agent_code, detail_code in query_details:
        spec = get_scenario_handler_spec(agent_code, detail_code)
        assert spec is not None
        assert spec.answer_stream_policy == "whole_answer"

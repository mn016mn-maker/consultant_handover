"""서브에이전트 단계의 사용자 노출 고정답변을 한곳에서 관리한다.

마스터 EXCEPTION과는 별개다. 마스터는 정상 AGENT로 분류하고 서브에이전트가
특정 세부 시나리오를 선택한 뒤, 이 표에 등록된 응답을 MCP 호출 없이 반환한다.

조회형 MCP가 업무코드 1001을 반환한 경우의 문구도 세부 시나리오별로 이 파일에서
관리한다. 질문 문장을 Python 키워드로 비교하지 않고 LLM이 선택한 안정적인
``detail_scenario_code``를 키로 사용하므로, 질문 표현이 늘어나도 코드 분기문을
추가할 필요가 없다.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field

from app.mcp.models import MCP_NO_DATA_MESSAGE


PERFORMANCE_FEE_NO_DATA_MESSAGE = "조회된 실적이 없습니다."


# RAG 검색 결과가 없거나 문서만으로 답변할 수 없을 때의 사용자 문구다.
# QUALIFICATION/RP/FEE_POLICY/PRODUCT_GUIDE/TABLET 전용 파이프라인은 아래 코드로 문구를 조회한다.
RAG_FIXED_RESPONSES: dict[tuple[str, str], str] = {
    (
        "QUALIFICATION",
        "NO_DOCUMENTS",
    ): MCP_NO_DATA_MESSAGE,
    (
        "QUALIFICATION",
        "NOT_ANSWERABLE",
    ): (
        "조회된 자격기준 업무 문서만으로는 질문에 정확히 답변할 수 없습니다. "
        "질문을 구체적으로 입력하거나 관련 업무 담당 채널을 통해 확인해 주세요."
    ),
    (
        "RP",
        "NO_DOCUMENTS",
    ): MCP_NO_DATA_MESSAGE,
    (
        "RP",
        "NOT_ANSWERABLE",
    ): (
        "조회된 RP 업무 문서만으로는 질문에 정확히 답변할 수 없습니다. 질문을 "
        "구체적으로 입력하거나 RP 업무 담당 채널을 통해 확인해 주세요."
    ),
    (
        "FEE_POLICY",
        "NO_DOCUMENTS",
    ): (
        "질문과 관련된 수수료·환산점수 기준 문서를 찾지 못했습니다. 확인할 "
        "카드 상품명과 기준 항목을 구체적으로 입력해 주세요."
    ),
    (
        "FEE_POLICY",
        "NOT_ANSWERABLE",
    ): "모집인 수수료 담당자에게 문의 바랍니다.",
    # 판매가능 상품 카드 행 선택 결과로 답변 LLM 없이 내보내는 문구다.
    # {sales_org}는 fee_policy.py가 `일반SC는`·`제휴SC는`·`복합모집인은`·
    # `특화SC는`처럼 로그인한 모집인의 유치조직에 조사를 붙여 채운다. 카드를
    # 여러 개 물으면 fee_policy.py가 카드명을 앞에 붙인다.
    # CARD_AMBIGUOUS는 범주·브랜드 표현이나 후보가 여러 개인 카드명이다.
    # {card_name}, {candidates}를 문구에 넣으면 fee_policy.py가 채운다.
    (
        "FEE_POLICY",
        "CARD_NOT_FOUND",
    ): (
        "{sales_org} 모집 불가한 상품입니다."
    ),
    (
        "FEE_POLICY",
        "CARD_AMBIGUOUS",
    ): "모집인 수수료 담당자에게 문의 바랍니다.",
    (
        "PRODUCT_GUIDE",
        "NO_DOCUMENTS",
    ): (
        "조건에 맞는 카드 상품 정보를 찾지 못했습니다. 카드 상품명이나 혜택·"
        "연회비 조건을 바꿔 다시 입력해 주세요."
    ),
    (
        "PRODUCT_GUIDE",
        "NOT_ANSWERABLE",
    ): (
        "조회된 카드 상품 문서만으로는 질문에 정확히 답변할 수 없습니다. 카드 "
        "상품명과 확인할 혜택을 구체적으로 입력해 주세요."
    ),
    (
        "PRODUCT_GUIDE",
        "CARD_NAME_CLARIFICATION",
    ): (
        "말씀하신 카드명과 정확히 일치하는 상품을 찾지 못했습니다. 아래 후보 중 "
        "어느 카드인지 알려 주세요."
    ),
    (
        "TABLET",
        "NO_DOCUMENTS",
    ): (
        "질문과 관련된 태블릿 FAQ 내용을 찾지 못했습니다. 태블릿 화면에 나온 "
        "오류 문구나 진행 단계를 구체적으로 입력해 주세요."
    ),
    (
        "TABLET",
        "NOT_ANSWERABLE",
    ): (
        "조회된 태블릿 FAQ 내용만으로는 질문에 정확히 답변할 수 없습니다. "
        "질문을 구체적으로 입력하거나 지점으로 문의해 주세요."
    ),
}


@dataclass(frozen=True)
class SubagentFixedResponse:
    """하나의 세부 시나리오가 반환할 모집인 구분별 고정답변 설정.

    세부 시나리오는 모집인 유형마다 복제하지 않는다. 같은 detail에서
    ``recruitment_org_type_code``가 11/12/13이면 해당 문구를 선택하고, 코드가
    없거나 등록되지 않은 값이면 ``default_message``를 안전한 공통 답변으로 쓴다.
    """

    default_message: str
    messages_by_recruitment_org_type: Mapping[str, str] = field(
        default_factory=dict
    )
    address_message: str | None = None

    def __post_init__(self) -> None:
        default_message = str(self.default_message).strip()
        if not default_message:
            raise ValueError("SubagentFixedResponse.default_message는 비어 있을 수 없습니다.")

        normalized_messages: dict[str, str] = {}
        for raw_code, raw_message in self.messages_by_recruitment_org_type.items():
            code = str(raw_code).strip()
            message = str(raw_message).strip()
            if not code:
                raise ValueError("유치조직구분코드는 비어 있을 수 없습니다.")
            if not message:
                raise ValueError(
                    f"유치조직구분코드 {code}의 고정답변은 비어 있을 수 없습니다."
                )
            normalized_messages[code] = message

        object.__setattr__(self, "default_message", default_message)
        object.__setattr__(
            self,
            "messages_by_recruitment_org_type",
            normalized_messages,
        )

    def message_for(
        self,
        recruitment_org_type_code: str | None,
        *,
        user_name: str | None = None,
        address: str | None = None,
        address_label: str | None = None,
    ) -> str:
        """주소 정보가 있으면 주소용 문구를, 그 밖에는 모집인 구분 문구를 선택한다."""

        normalized_code = str(recruitment_org_type_code or "").strip()
        message = self.messages_by_recruitment_org_type.get(
            normalized_code,
            self.default_message,
        )
        if self.address_message and address and address_label:
            return (
                self.address_message.replace("{user_name}", str(user_name or "").strip())
                .replace("{address_label}", address_label)
                .replace("{address}", address)
            )
        return message.replace("{user_name}", str(user_name or "").strip())


# 운영 커스터마이징 지점: 키는 (에이전트 코드, 세부 시나리오 코드)다.
SUBAGENT_FIXED_RESPONSES: dict[tuple[str, str], SubagentFixedResponse] = {
    # ---------------------------------------------------------------------
    # TABLET 고정 답변 (MCP 호출 없이 종료)
    # ---------------------------------------------------------------------
    # 신규 안내 멘트와 접수 상태 확인은 유치조직 구분과 무관하게 한 문구다.
    ("TABLET", "GREETING_MESSAGE_CONFIRMATION"): SubagentFixedResponse(
        default_message=(
            "해당 문의는 제가 안내할 수 없습니다. 지점으로 문의 부탁드립니다"
        ),
    ),
    # 비밀번호 변경은 로그인 화면에서 직접 진행한다. 90일 경과 안내도 같은
    # 화면에서 처리하므로 구분 없이 동일 문구를 사용한다.
    ("TABLET", "PASSWORD_CHANGE"): SubagentFixedResponse(
        default_message=(
            "비밀번호 변겨이 필요한 경우, 로그인 시 안내하고 있습니다. "
            "지금 비밀번호 변경을 원하시면, 로그인 화면의 '비밀번호 변경' 또는 '메뉴 -> 환경설정 -> 비밀번호 변경'에서 변경해 주세요."
        ),
    ),
    # 비밀번호 초기화만 유치조직구분코드로 안내가 갈린다. 복합(13)은 로그인 화면의
    # 셀프 초기화, 그 밖(10·12, 코드를 확인할 수 없는 요청 포함)은 지점 문의다.
    # api.py `_derive_recruitment_org_type_code()`는 일반을 11로 만들며, 11은
    # 등록하지 않아 default_message(지점 문의)로 처리된다.
    ("TABLET", "PASSWORD_RESET"): SubagentFixedResponse(
        default_message="비밀번호 초기화는 지점으로 문의 부탁드립니다.",
        messages_by_recruitment_org_type={
            "10": "비밀번호 초기화는 지점으로 문의 부탁드립니다.",
            "12": "비밀번호 초기화는 지점으로 문의 부탁드립니다.",
            "13": "로그인 화면에서 '비밀번호 초기화'버튼을 눌러서 진행해주세요",
        },
    ),
    # 기존 조회/팩스 handler는 보존하고, 이 등록으로 실행 전에 고정 안내한다.
    ("PERFORMANCE_FEE", "WITHHOLDING_TAX"): SubagentFixedResponse(
        default_message="원천징수 내역 조회는 지점을 통해 확인해 주세요.",
    ),
    ("PERFORMANCE_FEE", "WITHHOLDING_TAX_FAX_SEND"): SubagentFixedResponse(
        default_message="원천징수 내역 팩스 전송은 지점을 통해 확인해 주세요.",
    ),
    (
        "PERFORMANCE_FEE",
        "FEE_PAYMENT_DATE_GUIDANCE",
    ): SubagentFixedResponse(
        default_message=(
            "수수료는 매월 16일에 지급됩니다. "
            "(주말·공휴일인 경우 직전 영업일에 지급)"
        ),
    ),
    (
        "PERFORMANCE_FEE",
        "FEE_FAX_UNAVAILABLE_GUIDANCE",
    ): SubagentFixedResponse(
        default_message=(
            "수수료 내역은 팩스 발송 불가합니다. "
            "자세한 내용은 지점을 통해 확인해주세요."
        ),
    ),
    (
        "PERFORMANCE_FEE",
        "FEE_LONG_TERM_HISTORY_GUIDANCE",
    ): SubagentFixedResponse(
        default_message="수수료 자세한 내용은 지점을 통해 확인해 주세요.",
    ),
    (
        "PERFORMANCE_FEE",
        "OTHER_RECRUITER_DATA_REQUEST",
    ): SubagentFixedResponse(
        default_message=(
            "로그인한 모집인 본인 이외의 다른 모집인 정보는 조회할 수 없습니다."
        ),
    ),
    (
        "PERFORMANCE_FEE",
        "CUSTOMER_DISPOSAL_REASON_REQUEST",
    ): SubagentFixedResponse(
        default_message=(
            "고객 폐기사유는 확인 불가합니다. "
            "자세한 내용은 지점을 통해 확인해주세요."
        ),
    ),
    (
        "PERFORMANCE_FEE",
        "CUSTOMER_SALES_PERFORMANCE_REQUEST",
    ): SubagentFixedResponse(
        default_message=(
            "고객 매출건은 지점을 통해 확인해주세요."
        ),
    ),
    (
        "PERFORMANCE_FEE",
        "CUSTOMER_PERFORMANCE_DETAIL_REQUEST",
    ): SubagentFixedResponse(
        default_message=(
            "고객별 실적·환산 등 상세정보나 접수·발급·회원 목록은 확인할 수 없습니다. "
            "자세한 내용은 지점을 통해 확인해 주세요."
        ),
    ),
    ("PERFORMANCE_FEE", "CUSTOMER_WITHDRAWAL_REQUEST"): SubagentFixedResponse(
        default_message="고객 탈회 이력은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.",
    ),
    ("PERFORMANCE_FEE", "CUSTOMER_CONVERSION_REQUEST"): SubagentFixedResponse(
        default_message="고객별 환산은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.",
    ),
    ("PERFORMANCE_FEE", "CUSTOMER_UNREGISTERED_IDENTITY_REQUEST"): SubagentFixedResponse(
        default_message="고객 내역은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.",
    ),
    ("PERFORMANCE_FEE", "FEE_DETAIL_GUIDANCE"): SubagentFixedResponse(
        default_message="수수료 자세한 내용은 지점을 통해 확인해 주세요.",
    ),
    ("RP", "RP_TELECOM_AUTOPAY_GUIDANCE"): SubagentFixedResponse(
        default_message="KT, LGU+는 당사를 통해 신청 가능하고 SKT와 알뜰폰은 고객이 직접 통신사로 신청해야 합니다.",
    ),
    ("RP", "RP_APPLICATION_CANCEL_GUIDANCE"): SubagentFixedResponse(
        default_message="고객 RP 신청건은 취소 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.",
    ),
    ("RP", "RP_CUSTOMER_PAYMENT_GUIDANCE"): SubagentFixedResponse(
        default_message="고객 자동납부 내역은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.",
    ),
    ("RP", "RP_POST_ISSUANCE_APPLICATION_GUIDANCE"): SubagentFixedResponse(
        default_message="RP신청은 당사 대표번호 (1588-8700)로 고객이 직접 신청",
    ),
}


# ---------------------------------------------------------------------------
# MCP 업무코드 1001(NO_DATA) 고정답변 커스터마이징
# ---------------------------------------------------------------------------
# 운영자는 아래 표의 문자열만 바꾸면 된다. 등록되지 않은 새 세부 시나리오는
# MCP_NO_DATA_MESSAGE("조회 결과가 없습니다.")를 안전한 기본값으로 사용한다.
# 모집인 구분(11/12/13)마다 문구가 달라지면 SUBAGENT_FIXED_RESPONSES와 동일하게
# messages_by_recruitment_org_type을 채우면 된다.
SUBAGENT_NO_DATA_RESPONSES: dict[
    tuple[str, str],
    SubagentFixedResponse,
] = {
    (
        "PERFORMANCE_FEE",
        "PERFORMANCE_SUMMARY_TOTAL",
    ): SubagentFixedResponse(default_message=PERFORMANCE_FEE_NO_DATA_MESSAGE),
    (
        "PERFORMANCE_FEE",
        "COMPOSITE_CONVERSION_SCORE",
    ): SubagentFixedResponse(default_message=PERFORMANCE_FEE_NO_DATA_MESSAGE),
    (
        "PERFORMANCE_FEE",
        "COMPOSITE_CONVERSION_EXCLUDED",
    ): SubagentFixedResponse(default_message=PERFORMANCE_FEE_NO_DATA_MESSAGE),
    (
        "PERFORMANCE_FEE",
        "UNREGISTERED_MEMBER_SUMMARY",
    ): SubagentFixedResponse(default_message=PERFORMANCE_FEE_NO_DATA_MESSAGE),
    (
        "PERFORMANCE_FEE",
        "DISPOSAL_FEE_SUMMARY",
    ): SubagentFixedResponse(default_message=PERFORMANCE_FEE_NO_DATA_MESSAGE),
    (
        "PERFORMANCE_FEE",
        "FEE_ITEM_DETAILS",
    ): SubagentFixedResponse(default_message=PERFORMANCE_FEE_NO_DATA_MESSAGE),
    (
        "PERFORMANCE_FEE",
        "WITHHOLDING_TAX",
    ): SubagentFixedResponse(default_message=PERFORMANCE_FEE_NO_DATA_MESSAGE),
    (
        "RP",
        "APARTMENT_RP_LIST",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
        address_message="{address_label} ‘{address}’ 기준으로 조회된 아파트가 없습니다.",
    ),
    (
        "RP",
        "COMPOSITE_CONVERSION_SCORE",
    ): SubagentFixedResponse(default_message=MCP_NO_DATA_MESSAGE),
    (
        "RP",
        "COMPOSITE_CONVERSION_EXCLUDED",
    ): SubagentFixedResponse(default_message=MCP_NO_DATA_MESSAGE),
    # RAG MCP 자체가 업무코드 1001을 반환하면 RAG output handler까지 도달하기
    # 전에 AnswerService가 아래 문구를 선택하며 문서 배열은 전달하지 않는다.
    (
        "QUALIFICATION",
        "NEW_MEMBER_QUALIFICATION",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "QUALIFICATION",
        "FOREIGNER_QUALIFICATION",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "QUALIFICATION",
        "MINOR_QUALIFICATION",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "QUALIFICATION",
        "FAMILY_CARD_ISSUANCE_QUALIFICATION",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "FEE_POLICY",
        "FEE_CONVERSION_CRITERIA",
    ): SubagentFixedResponse(
        default_message=RAG_FIXED_RESPONSES[("FEE_POLICY", "NO_DOCUMENTS")],
    ),
    (
        "TABLET",
        "TABLET_ISSUE",
    ): SubagentFixedResponse(
        default_message=RAG_FIXED_RESPONSES[("TABLET", "NO_DOCUMENTS")],
    ),
    (
        "RP",
        "APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "RP",
        "CITY_GAS_AUTOPAY_GUIDE",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "RP",
        "SOCIAL_INSURANCE_AUTOPAY_GUIDE",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "RP",
        "ELECTRICITY_TV_FEE_AUTOPAY_GUIDE",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "RP",
        "SAMSUNG_POSTPAID_HIPASS_CARD_GUIDE",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "RP",
        "PAYMENT_NOTIFICATION_SERVICE_GUIDE",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
    (
        "RP",
        "PAYMENT_DATE_CREDIT_PERIOD_GUIDE",
    ): SubagentFixedResponse(
        default_message=MCP_NO_DATA_MESSAGE,
    ),
}


def get_subagent_fixed_response(
    agent_code: str,
    detail_scenario_code: str,
) -> SubagentFixedResponse | None:
    """등록된 서브 시나리오 고정 답변을 반환한다."""

    return SUBAGENT_FIXED_RESPONSES.get(
        (agent_code.strip().upper(), detail_scenario_code.strip().upper())
    )


def get_subagent_no_data_response(
    agent_code: str,
    detail_scenario_code: str,
) -> SubagentFixedResponse:
    """세부 시나리오별 무데이터 답변 또는 공통 기본 답변을 반환한다."""

    return SUBAGENT_NO_DATA_RESPONSES.get(
        (agent_code.strip().upper(), detail_scenario_code.strip().upper()),
        SubagentFixedResponse(default_message=MCP_NO_DATA_MESSAGE),
    )


def get_rag_fixed_response(agent_code: str, reason_code: str) -> str:
    """RAG 전용 고정답변을 에이전트와 사유 코드로 반환한다."""

    key = (agent_code.strip().upper(), reason_code.strip().upper())
    try:
        return RAG_FIXED_RESPONSES[key]
    except KeyError as exc:
        raise KeyError(
            "등록된 RAG 고정답변이 없습니다: "
            f"agent_code={key[0]}, reason_code={key[1]}"
        ) from exc

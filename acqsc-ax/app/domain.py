"""LLM, LangGraph, FastAPI가 함께 사용하는 Pydantic 도메인 모델."""

from enum import Enum, StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.observability import logger


class ClassificationType(StrEnum):
    """마스터 프롬프트가 반환할 수 있는 최상위 분류 유형."""

    AGENT = "AGENT"
    # 현재 질문만으로 대상 또는 조건을 확정할 수 있어 같은 에이전트 범위의
    # 대화이력이 필요함을 뜻한다. 최종 응답 유형이 아니라 2차 분류로 보내는
    # LangGraph 내부 라우팅 유형이다.
    CONTEXT_REQUIRED = "CONTEXT_REQUIRED"
    EMPTY_QUERY = "EMPTY_QUERY"
    OUT_OF_SCOPE = "OUT_OF_SCOPE"
    ACKNOWLEDGEMENT = "ACKNOWLEDGEMENT"


class QueryRefinementStatus(StrEnum):
    """질문 보정기가 원문의 문맥을 확정했는지 나타낸다."""

    COMPLETE = "COMPLETE"
    CONTEXT_REQUIRED = "CONTEXT_REQUIRED"
    UNRESOLVED = "UNRESOLVED"


class QueryRefinement(BaseModel):
    """의도분류 전에 실행되는 의미 보존 질문 보정 결과."""

    model_config = ConfigDict(extra="forbid")

    refined_query: str
    status: QueryRefinementStatus
    used_history: bool
    inherit_active_period: bool = Field(
        description=(
            "현재 질문이 같은 에이전트의 기간별 실제 값·누락·반영 내역 조회이고 새 기간 없이 "
            "이력의 확정 조회 월을 이어받으면 true. 실적에서 수수료는?처럼 조회 목적을 "
            "바꾸어도 기간은 별도로 계승한다. 문장이 완결돼도 활성 조회 월을 유지한다. 설명·기준·예외·"
            "기간 무관 질문이나 의미 미확정은 false."
        )
    )

    @model_validator(mode="after")
    def validate_refinement(self) -> "QueryRefinement":
        if not self.refined_query.strip():
            raise ValueError("refined_query는 비어 있을 수 없습니다.")
        # 필드 간 조건은 strict JSON Schema로 강제할 수 없어 LLM이 어길 수 있다.
        # 문맥을 확정하지 못한 결과는 이력 사용·기간 계승을 주장할 수 없으므로
        # 요청 전체를 실패시키지 않고 false로 정규화한다. 어차피 classifier가
        # 미확정 결과를 원문 질문으로 되돌리므로 최종 의미는 바뀌지 않는다.
        if self.status != QueryRefinementStatus.COMPLETE and (
            self.used_history or self.inherit_active_period
        ):
            logger.warning(
                "FLOW 질문 보정 출력 정규화 | 상태=%s | used_history=%s→false | "
                "inherit_active_period=%s→false",
                self.status.value,
                self.used_history,
                self.inherit_active_period,
            )
            self.used_history = False
            self.inherit_active_period = False
        return self


class IntentClassification(BaseModel):
    """그래프와 API가 사용하는 공급자 독립적인 의도분류 결과."""

    # 예상하지 못한 필드를 허용하지 않아 스키마 변경을 명시적으로 관리한다.
    model_config = ConfigDict(extra="forbid")

    refined_query: str
    classification_type: ClassificationType
    agent_code: str | None

    @model_validator(mode="after")
    def validate_result(self) -> "IntentClassification":
        """분류 유형과 에이전트 코드의 조합이 유효한지 확인한다."""

        if not self.refined_query.strip():
            raise ValueError("refined_query는 비어 있을 수 없습니다.")
        if self.classification_type == ClassificationType.AGENT:
            if self.agent_code is None:
                raise ValueError("AGENT 분류에는 agent_code가 필요합니다.")
        elif self.agent_code is not None:
            raise ValueError("예외 분류의 agent_code는 null이어야 합니다.")
        return self


def create_structured_output_model(
    agent_codes: tuple[str, ...],
) -> type[BaseModel]:
    """manifest의 에이전트 코드로 엄격한 LLM JSON Schema를 생성한다.

    Pydantic 클래스를 실행 시점에 만들기 때문에 새 프롬프트 버전에 에이전트를
    추가하더라도 Python Enum을 별도로 수정할 필요가 없다.
    """

    # HTTP 계약과 Redis 키가 대문자를 사용하므로 Enum 이름과 값도 통일한다.
    agent_code_enum = Enum(
        "AgentCode",
        {code.upper(): code.upper() for code in agent_codes},
        type=str,
    )

    class StructuredIntentOutput(BaseModel):
        """ChatOpenAI Structured Output으로 요청할 정확한 JSON 구조."""

        model_config = ConfigDict(extra="forbid")

        refined_query: str = Field(
            description=("대화 문맥과 질문의 오타를 반영해 보정한 최종 사용자 질문")
        )
        classification_type: Literal[
            ClassificationType.AGENT,
            ClassificationType.EMPTY_QUERY,
            ClassificationType.OUT_OF_SCOPE,
            ClassificationType.ACKNOWLEDGEMENT,
        ] = Field(
            description=(
                "정상 에이전트 분류, 최종적으로 의미를 확정할 수 없는 질문, "
                "업무 범위 밖 예외 또는 새 요청 없는 확인·감사 인사"
            )
        )
        agent_code: agent_code_enum | None = Field(
            description=("AGENT 분류이면 선택한 에이전트 코드, 예외 분류이면 null")
        )

        @model_validator(mode="after")
        def normalize_agent_code(self):
            """LLM 구조화 응답의 필드 조합 불일치를 실패 대신 안전한 값으로 맞춘다.

            classification_type과 agent_code의 조합은 strict JSON Schema로 강제할
            수 없어 LLM이 어길 수 있다. 여기서 예외를 던지면 사용자 요청 전체가
            오류로 끝나므로 보수적인 값으로 정규화한다. refined_query는 classifier가
            사용하지 않고 보정 단계 결과로 대체하므로 비어 있어도 검증하지 않는다.
            최종 IntentClassification은 정규화된 값으로 엄격하게 다시 검증된다.
            """

            if (
                self.classification_type == ClassificationType.AGENT
                and self.agent_code is None
            ):
                # 담당을 추측하지 않고 의미 미확정 고정답변으로 보낸다.
                logger.warning(
                    "FLOW 마스터 분류 출력 정규화 | AGENT+agent_code=null → EMPTY_QUERY"
                )
                self.classification_type = ClassificationType.EMPTY_QUERY
            elif (
                self.classification_type != ClassificationType.AGENT
                and self.agent_code is not None
            ):
                # 분류 유형을 우선하고 함께 온 에이전트 코드만 버린다.
                logger.warning(
                    "FLOW 마스터 분류 출력 정규화 | %s+agent_code=%s → agent_code=null",
                    self.classification_type,
                    self.agent_code,
                )
                self.agent_code = None
            return self

    # 동적 클래스여도 공급자에게 전달되는 스키마 제목은 항상 동일하게 유지한다.
    StructuredIntentOutput.__name__ = "IntentClassificationOutput"
    return StructuredIntentOutput

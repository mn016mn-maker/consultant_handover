"""사용자에게 내부 오류 상세를 노출하지 않는 고정 오류 답변을 구성한다."""
from typing import Any


def build_safe_error_answer(
    base_message: str,
    *,
    error_code: Any,
    error_detail: Any,
    include_details: bool,
) -> str:
    """설정과 무관하게 사용자에게 고정 방어문구만 반환한다.

    ``error_code``와 ``error_detail``은 기존 호출부 호환을 위해 받지만 응답에는
    절대 포함하지 않는다. 상세 내용은 서버 로그와 관측 데이터에서만 확인한다.
    """

    del error_code, error_detail, include_details
    return str(base_message).strip()

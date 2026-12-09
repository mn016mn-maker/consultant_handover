"""업무용 필수 환경변수와 독립적인 메일 설정."""

import os
import logging
from dataclasses import dataclass, field

from app.secret_decryption import decrypt_secret

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ErrorMailSettings:
    error_mail_api_url: str = ""
    error_mail_token: str = field(default="", repr=False)
    error_mail_user_id: str = ""
    error_mail_sender_email: str = ""
    error_mail_recipients: tuple[str, ...] = ()

    @classmethod
    def from_env(cls) -> "ErrorMailSettings":
        token = os.getenv("ERROR_MAIL_TOKEN", "").strip()
        cipher = os.getenv("ERROR_MAIL_TOKEN_CIPHER", "").strip()
        if token and cipher:
            raise ValueError("ERROR_MAIL_TOKEN과 ERROR_MAIL_TOKEN_CIPHER 중 하나만 설정해 주세요.")
        if cipher:
            try:
                token = decrypt_secret(os.getenv("DAMO_DECRYPT_URL", "").strip(), cipher).strip()
            except Exception as exc:
                # 메일 자체의 인증값 실패는 메일로 알리지 않는다. 재귀·암호문 전송 방지.
                _LOGGER.error("메일 인증 토큰 복호화 실패 | 오류유형=%s", type(exc).__name__)
                raise ValueError("메일 인증 토큰 복호화에 실패했습니다.") from None
        return cls(
            error_mail_api_url=os.getenv("ERROR_MAIL_API_URL", "").strip(),
            error_mail_token=token,
            error_mail_user_id=os.getenv("ERROR_MAIL_USER_ID", "").strip(),
            error_mail_sender_email=os.getenv("ERROR_MAIL_SENDER_EMAIL", "").strip(),
            error_mail_recipients=tuple(
                value.strip() for value in os.getenv("ERROR_MAIL_RECIPIENTS", "").split(",")
                if value.strip()
            ),
        )

"""설정·로그·메일에 의존하지 않는 단일 비밀값 복호화."""

from urllib.parse import urlsplit

import requests


def decrypt_secret(url: str, encrypted_value: str) -> str:
    """복호화만 수행한다. 실패는 호출부로 전달하며 알림·암호문 대체를 하지 않는다."""
    parsed = urlsplit(url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or not encrypted_value.strip()
    ):
        raise ValueError("복호화 URL과 암호문 설정을 확인해 주세요.")
    with requests.post(
        url, json={"values": [encrypted_value]}, timeout=(3, 10), allow_redirects=False,
    ) as response:
        response.raise_for_status()
        if response.status_code != 200:
            raise ValueError("예상하지 못한 복호화 응답 상태")
        body = response.json()
    values = body.get("values") if isinstance(body, dict) else None
    if (
        not isinstance(values, list)
        or len(values) != 1
        or not isinstance(values[0], str)
        or not values[0].strip()
    ):
        raise ValueError("잘못된 복호화 응답 형식")
    return values[0]

# 06. 오류 메일 알림 통합 인수인계 — notify_error / notify_bootstrap_error

기준일: 2026-11-19. 기존 06 현업 알림 정책과 07 요청 오류 메일 문서를 이 파일로 통합했다. 현재 실행 코드의 즉시 전송 방식과 실제 호출 조건을 설명한다. 과거의 요청 종료 일괄 발송·제목별 1회 제한·반복 장애 임계값 같은 정책을 현재 기능으로 가정하지 않는다.

## 목차

- [1. 어떤 함수를 호출할 것인가](#1-어떤-함수를-호출할-것인가)
- [2. 소스 지도와 읽는 순서](#2-소스-지도와-읽는-순서)
- [3. 전체 연결 흐름](#3-전체-연결-흐름)
- [4. 환경변수와 활성 조건](#4-환경변수와-활성-조건)
- [5. notify_error 인자 계약](#5-notify_error-인자-계약)
- [6. 일반 예외 호출 예시](#6-일반-예외-호출-예시)
- [7. exception이 없는 실패 결과](#7-exception이-없는-실패-결과)
- [8. 요청 밖의 호출과 요청정보](#8-요청-밖의-호출과-요청정보)
- [9. notify_error 중복 제한의 정확한 의미](#9-notify_error-중복-제한의-정확한-의미)
- [10. 즉시 전송·반환값·시간](#10-즉시-전송반환값시간)
- [11. notify_bootstrap_error 사용](#11-notify_bootstrap_error-사용)
- [12. 기동 알림 최초 1회 정책](#12-기동-알림-최초-1회-정책)
- [13. 앱 생성·lifespan과 연결](#13-앱-생성lifespan과-연결)
- [14. 메일 제목·본문과 위치 정보](#14-메일-제목본문과-위치-정보)
- [15. 본문 커스터마이징](#15-본문-커스터마이징)
- [16. HTTP 전송 계약](#16-http-전송-계약)
- [17. 현재 코드에서 알림을 호출하는 대표 경계](#17-현재-코드에서-알림을-호출하는-대표-경계)
- [18. 메일이 안 올 때 확인 순서](#18-메일이-안-올-때-확인-순서)
- [19. 메일이 너무 많이 올 때 확인 순서](#19-메일이-너무-많이-올-때-확인-순서)
- [20. 테스트와 배포 체크리스트](#20-테스트와-배포-체크리스트)
- [메일이 한 통만 오거나 오지 않을 때 로그 추가 방법](#메일이-한-통만-오거나-오지-않을-때-로그-추가-방법)
  - [1. 일반 호출부에서 전송 시도와 반환값 기록](#1-일반-호출부에서-전송-시도와-반환값-기록)
  - [2. 내부 중복 생략을 확인하는 위치](#2-내부-중복-생략을-확인하는-위치)
  - [3. 요청정보 미제공을 확인하는 위치](#3-요청정보-미제공을-확인하는-위치)
  - [4. bootstrap에서 두 번째 알림이 없는 경우](#4-bootstrap에서-두-번째-알림이-없는-경우)
  - [5. 재현 결과를 읽는 표](#5-재현-결과를-읽는-표)
- [부록. 함수 탐색 지도](#부록-함수-탐색-지도)

## 1. 어떤 함수를 호출할 것인가

| 상황 | 함수 | 반환 | 중복 제한 범위 |
|---|---|---|---|
| 요청 처리·MCP·Redis·LLM 등 일반 오류 | notify_error | bool | 같은 요청의 같은 예외 객체 + stage 또는 subject |
| 예외가 아닌 실패 결과·문자열 오류 | notify_error | bool | 현재 예외 객체 dedupe 대상 아님 |
| 필수 설정·복호화·앱 생성·기동 실패 | notify_bootstrap_error | None | 공유 ErrorMailer 인스턴스에서 최초 기동 알림 시도 1회 |
| 기존 collect_error_mail 호출 | notify_error와 같은 함수 | bool | notify_error와 동일 |

두 함수 모두 호출 시 직접 HTTP 메일 API 전송을 시도한다. 발송 queue/worker를 기다리지 않는다. notify_error는 async 함수가 아니라 일반 동기 함수다. `await notify_error(...)`로 호출하지 않는다.

`logger.error`, `logger.critical`, log_failure_diagnostic만으로 모든 오류가 자동 메일 전송되는 것은 아니다. 전송이 필요한 지점에서 명시적으로 notify 함수를 호출하거나, 이미 있는 상위 호출 경계를 사용한다.

## 2. 소스 지도와 읽는 순서

| 파일/함수 | 책임 |
|---|---|
| [error_mail_settings.py](../../app/error_mail_settings.py) ErrorMailSettings.from_env | 업무 설정과 독립적으로 메일 설정·토큰 준비 |
| [error_mail.py](../../app/error_mail.py) ErrorMailer.__init__ | 활성 조건·URL·토큰 형식 검사 |
| notify_error | 일반 알림, 요청 문맥, dedupe, 본문, HTTP |
| notify_bootstrap_error | 기동 메일러 재사용·재진입 방지 |
| ErrorMailer.notify_startup_failure | 인스턴스당 기동 알림 1회와 CRITICAL 기록 |
| startup_error_mail | 앱 생성 전에 메일러 준비, 생성 실패 포착 |
| bootstrap_error_mailer | 준비된 메일러를 앱에서 재사용 |
| ErrorMailFastAPI.__call__ | HTTP request_scope와 lifespan 실패 경계 |
| update_error_mail_context | API가 확정한 식별자 보강 |
| [api.py](../../app/api.py) | 앱 연결, 요청/스트림의 실제 알림 호출 |
| [config.py](../../app/config.py) | 업무 secret 복호화 실패의 기동 알림 |

## 3. 전체 연결 흐름

```text
앱 생성 호출
→ @startup_error_mail
  → ErrorMailSettings / ErrorMailer 준비
  → _BOOTSTRAP 문맥 설정
  → 업무 Settings / 앱 객체 구성
     → 필수 설정 실패: notify_bootstrap_error
     → 미처리 앱 생성 예외: notify_startup_failure
  → 앱 state.error_mailer에 같은 메일러 연결

HTTP 요청
→ ErrorMailFastAPI.request_scope
  → 요청 헤더 request_id/session_id 확보
  → API에서 employee_id/thread_id 등 보강
  → 각 단계의 notify_error 즉시 호출
  → 같은 예외·단계는 dedupe
  → SSE 종료까지 요청 범위 유지
  → scope 정리
```

메일 설정 자체를 준비하다 실패하면 메일 인증 수단이 없을 수 있다. 모든 초기화 실패가 메일로 도착한다고 보장할 수 없다. 특히 startup_error_mail의 메일러 생성은 업무 함수 try보다 앞에 있다.

## 4. 환경변수와 활성 조건

| 환경변수 | 의미 |
|---|---|
| ERROR_MAIL_API_URL | 메일 HTTP(S) API |
| ERROR_MAIL_TOKEN | 평문 메일 인증 토큰 |
| ERROR_MAIL_USER_ID | payload의 user_id |
| ERROR_MAIL_SENDER_EMAIL | payload의 sender_email |
| ERROR_MAIL_RECIPIENTS | 쉼표로 구분한 수신자 목록 |
| ERROR_MAIL_TOKEN_CIPHER | 평문 대신 사용하는 암호문 |
| DAMO_DECRYPT_URL | 암호문 복호화 API 주소 |

평문 토큰과 암호문은 둘 중 하나만 설정한다. 복호화된 token을 기준으로 핵심 다섯 값이 모두 있으면 enabled=True, 모두 없으면 비활성이다. 일부만 있으면 ValueError다. “필요 없는 값은 하나만 비워 비활성화”하는 방식이 아니다.

URL은 http/https와 host가 있어야 하고 URL 안 사용자명·비밀번호는 허용하지 않는다. 토큰의 Bearer 접두어는 정리하여 Authorization에 한 번 붙인다. 토큰 내부 공백·개행 등 잘못된 형식은 거부한다. sender/recipient의 실제 유효성 및 메일 API 권한은 외부 계약에서 검증한다.

메일 토큰 복호화 실패는 메일로 다시 알리지 않는다. 인증값을 얻지 못한 상태에서 같은 복호화를 재귀 호출하지 않기 위한 경계이며, 로컬 ERROR 기록 후 설정 오류를 발생시킨다.

## 5. notify_error 인자 계약

```python
def notify_error(
    *,
    category: str,
    subject: str,
    exc: BaseException | str | None = None,
    stage: str = "",
    content: str = "",
    level: int = logging.ERROR,
    mailer: ErrorMailer | None = None,
    request_info: dict[str, str] | None = None,
) -> bool:
    ...
```

| 인자 | 사용 기준 |
|---|---|
| category | 제목의 업무 분류. 예: MCP 호출, Redis, 가드레일 |
| subject | 사람이 알아볼 실패 제목 |
| exc | 실제 예외 객체 또는 오류 설명 문자열 |
| stage | 안정적인 발생 단계. dedupe 키에도 사용 |
| content | traceback/설명 뒤에 붙일 추가 맥락 |
| level | ERROR 이상만 발송. 기본 ERROR |
| mailer | 명시한 메일러를 최우선 사용 |
| request_info | 자동 요청 식별자에 병합·덮어쓸 값 |

category/subject 문자열이 있다고 자동으로 업무 오류를 분류하지 않는다. 호출자가 의미에 맞게 지정한다. stage는 무작위 request_id를 붙이는 대신 `mcp.result`, `history.answer.write` 같은 안정적인 단계명을 사용하면 진단이 쉽다.

## 6. 일반 예외 호출 예시

```python
from app.error_mail import notify_error

try:
    result = await execute_business_step()
except Exception as exc:
    notify_error(
        category="MCP 호출",
        subject="업무 조회 실패",
        exc=exc,
        stage="business.lookup",
        content="조회 결과를 만들지 못해 현재 요청을 중단합니다.",
    )
    raise
```

예시는 적용 형태이며 execute_business_step은 설명용 함수다. 원래 함수가 실패값을 반환하도록 설계되어 있다면 기존 return을 유지한다. 알림 추가 때문에 무조건 raise하거나 반대로 예외를 삼키지 않는다.

실제 exc를 전달해야 원래 traceback이 들어간다. `RuntimeError(str(exc))`를 새로 만들어 전달하면 원래 예외 객체/스택과 dedupe 의미가 달라진다. 가능하면 except에서 잡은 객체를 그대로 넘긴다.

## 7. exception이 없는 실패 결과

```python
notify_error(
    category="MCP 호출",
    subject="MCP 업무 처리 실패",
    exc="도구는 응답했으나 업무 상태가 ERROR입니다.",
    stage="mcp.business_result",
    content=f"업무코드={business_code}",
)
```

exc에 문자열을 넣을 수 있다. 이 경우 traceback을 만들어내지 않고 문자열 자체를 error_log로 기록한다. exc=None이면 subject를 기본 설명으로 사용하고 content를 추가한다.

실패를 알리기 위해 불필요한 raise를 만들 필요는 없다. 단, 단순 NO_DATA(1001)는 일반 업무의 정상 빈 조회다. 직원정보처럼 필수 선행 단계에서 무데이터를 오류로 처리하는 기존 정책과 구분한다.

## 8. 요청 밖의 호출과 요청정보

```python
sent = notify_error(
    category="배치",
    subject="집계 실패",
    exc=exc,
    stage="batch.aggregate",
    mailer=prepared_mailer,
    request_info={"request_id": job_id, "employee_id": employee_id},
)
```

HTTP 요청 밖에서는 자동 세션 문맥이 없으므로 명시적인 request_info를 전달한다. mailer가 없으면 ErrorMailSettings.from_env로 새 객체를 만든다. 동일한 장기 작업에서는 기존 메일러를 재사용할 수 있다.

요청 안에서는 request_scope가 X-Request-Id/X-Genos-Session-Id를 먼저 읽는다. API가 정규화한 request_id/session_id/thread_id/employee_id는 update_error_mail_context로 보강한다. 최초 thread_id는 initial_thread_id로 유지하고 이후 thread_id는 갱신한다.

```python
update_error_mail_context(
    request_id=request_id,
    session_id=session_id,
    thread_id=thread_id,
    employee_id=employee_id,
)
```

이 함수는 활성 scope가 없거나 닫혔으면 아무 일도 하지 않는다. 이름이 알려진 네 키만 처리하므로 임의 request header를 모두 자동 복사하지 않는다. request_info는 호출별 명시 병합용이다. 원문 토큰·고객 본문을 넣지 않는다.

“요청정보 미제공”이면 먼저 요청 scope 안인지, 헤더가 실제로 있었는지, API 보강 전 오류인지 확인한다. 메일 함수가 request body를 직접 다시 파싱하는 구조는 아니다.

## 9. notify_error 중복 제한의 정확한 의미

동일 요청 state 안에서 exc가 BaseException인 경우에만 다음 키를 사용한다.

```python
key = (stage or subject, id(exc))
```

| 호출 관계 | 결과 |
|---|---|
| 같은 예외 객체 + 같은 stage | 두 번째부터 생략 |
| 같은 예외 객체 + 다른 stage | 별도 발송 가능 |
| 같은 제목 + 새 예외 객체 | 별도 발송 가능 |
| 같은 문자열 exc 반복 | 예외 객체 dedupe 대상 아님 |
| exc=None 반복 | 예외 객체 dedupe 대상 아님 |
| 별도 HTTP 요청 | 요청 state가 달라 별도 발송 가능 |
| 요청 밖에서 호출 | 요청 단위 seen이 없으면 이 dedupe 없음 |

즉, “같은 subject면 한 번만”, “한 번 오류를 보내면 이후 오류는 전부 안 보냄”이 아니다.

seen에는 최대 100개의 새 키를 저장한다. 이것은 요청당 최대 100통 발송 제한이 아니다. 한도를 넘으면 새 키가 기록되지 않아 그 키의 반복을 막지 못할 수 있다. 기존 저장 키의 중복 확인은 계속한다.

키는 실제 HTTP 전송 전에 기록한다. 첫 전송이 실패해도 같은 예외·단계를 같은 요청에서 다시 호출하면 생략될 수 있다. 자동 재시도 기능이 없다는 점과 함께 이해한다.

## 10. 즉시 전송·반환값·시간

notify_error는 `httpx.Client(timeout=10, follow_redirects=False)`로 POST하고 raise_for_status를 호출한다. redirect를 따라 다른 주소로 메일 토큰을 보내지 않는다.

- True: 메일 API 응답을 성공으로 처리했다. 실제 수신함 도착 확인은 아니다.
- False: 낮은 level, 비활성, 중복 생략, 설정/HTTP/본문 처리 실패 등을 포함한다.
- 자동 retry, 영속 발송 queue, 재시작 후 재전송, 배달 완료 조회는 없다.
- timeout=10은 httpx의 I/O timeout 설정이다. 모든 단계 합산의 엄밀한 10초 총 wall-clock deadline으로 설명하지 않는다.

동기 함수이므로 async 업무 함수에서 직접 호출하면 그동안 이벤트 루프를 막을 수 있다. 현재 직접 호출 구조의 운영 지연을 인지해야 한다. 전송 방식 변경이 필요하면 위치 표시·ContextVar·종료 동작까지 함께 설계한다. 문서 작업에서는 비동기화하지 않았다.

## 11. notify_bootstrap_error 사용

```python
from app.error_mail import notify_bootstrap_error

try:
    initialize_required_resource()
except Exception as exc:
    notify_bootstrap_error(
        exc,
        subject="서비스 필수 초기화 실패",
        content="필수 자원 초기화 단계에서 중단되었습니다.",
    )
    raise
```

일반 오류와 달리 첫 exc가 위치 인자이며 Exception을 전달한다. 반환값은 None이므로 성공 여부를 bool로 검사하지 않는다. 일반 문자열 오류를 넘기는 공통 호출법으로 사용하지 않는다.

메일러 선택은 명시 mailer → 현재 _BOOTSTRAP → 새 ErrorMailer 순서다. _NOTIFY_ACTIVE는 알림 처리 중 재진입을 막고 finally에서 원래 문맥을 복원한다. 준비/발송 실패는 WARNING으로 기록하고 원래 except의 raise/return을 대체하지 않도록 한다.

## 12. 기동 알림 최초 1회 정책

ErrorMailer.notify_startup_failure의 `_startup_reported`가 True이면 즉시 반환한다. 처음 진입하면 발송 전에 True로 설정하고 CRITICAL 로그를 기록한다. 메일 비활성/전송 실패여도 같은 인스턴스에서 다음 기동 알림을 다시 시도하지 않는다.

이 제한은 같은 메일러 인스턴스에 적용된다. @startup_error_mail 범위에서는 공유 메일러를 재사용하므로 여러 복호화/초기화 오류가 상위로 전파되어도 최초 알림 시도만 남을 수 있다. 공유 범위 없이 매번 새 메일러를 생성하면 프로세스 전체 1회 제한이 되는 것은 아니다.

기동이 첫 예외에서 중단되면 뒤쪽 초기화 함수 자체가 실행되지 않을 수도 있다. “메일이 한 통”의 원인은 중복 억제와 조기 중단을 모두 확인해야 한다.

notify_error는 `_startup_reported`를 검사하지 않는다. 기동 알림을 한 번 보냈다고 모든 일반 오류 메일이 중단되는 것은 아니다.

## 13. 앱 생성·lifespan과 연결

@startup_error_mail은 업무 Settings보다 먼저 메일러를 준비한다. 감싼 함수가 실패하면 notify_startup_failure 후 원래 예외를 다시 발생시킨다. bootstrap_error_mailer가 같은 객체를 앱의 request 처리용으로 반환한다.

ErrorMailFastAPI는 lifespan.startup.complete 이전의 예외를 기동 실패로 처리한다. 이 경계에서는 asyncio.to_thread로 동기 전송을 실행한다. 이미 startup.complete 이후의 종료 오류를 같은 시작 실패 알림으로 취급하지 않는다.

일반 HTTP 범위에서는 enabled일 때 request_scope를 만들고 상위로 빠져나온 미처리 예외를 알린다. 하위 함수가 실패값으로 반환하여 예외가 올라오지 않으면 상위 ASGI 경계만으로는 발견하지 못하므로 결과 실패 알림 지점이 따로 필요하다.

## 14. 메일 제목·본문과 위치 정보

일반 제목은 `[LEVEL][category] subject`, 기동 제목은 `[CRITICAL][배포및설정] subject`다. 일반 제목은 250자 제한, 기동 subject는 정제 후 200자 제한이다.

```text
발생시각: 한국시간 ISO 문자열
요청정보:
request_id: ...
session_id: ...
employee_id: ...
thread_id: ...

발생위치: 알림을 기록한 호출부 파일
함수: 호출부 함수명
라인: 호출부 줄번호
traceback 에러로그:
예외 traceback 또는 문자열 설명
```

발생위치는 `_error_location`이 error_mail 모듈 바깥의 첫 프레임을 찾는다. 예외가 실제 raise된 가장 깊은 위치와 다를 수 있다. 실제 원발생 경로는 traceback을 읽는다. wrapper를 새로 만들면 wrapper가 위치로 찍힐 수 있으므로 의도한 기록 위치인지 확인한다.

문자열 exc는 실제 traceback이 없다. 새 Exception 객체를 만들었지만 raise하지 않았다면 __traceback__도 없을 수 있다. 메일에서 함수/라인은 여전히 알림 호출 위치다.

## 15. 본문 커스터마이징

상단 MAIL_TEMPLATE은 발생시각·요청정보·오류 묶음 순서를, ERROR_TEMPLATE은 파일·함수·라인·오류 내용을 관리한다. 요청정보 한 줄의 모양은 notify_error의 info join을 수정한다.

탭과 하이픈을 붙이려면 해당 표현식을 다음처럼 바꾸는 방식이다. 아래는 수정 예시이며 현재 코드에 적용된 기본 형식은 아니다.

```python
info = "\n".join(
    f"\t- {key}: {str(value or '미제공').replace(chr(13), ' ').replace(chr(10), ' ')}"
    for key, value in identifiers.items()
) or "미제공"
```

일반 본문은 정제 후 60,000자를 초과하면 잘라 생략 표시를 붙인다. 기동 경로에는 동일한 _MAX_CONTENT 절단이 적용되어 있지 않으므로 두 경로가 완전히 같다고 설명하지 않는다.

redact는 메일 인증 토큰을 제거하고 sanitize_log_text로 민감 패턴을 정제한다. 모든 임의 개인정보 필드를 완벽히 제거한다고 가정하지 말고 content/request_info에는 필요한 요약만 전달한다.

## 16. HTTP 전송 계약

payload는 subject/content/user_id/sender_email/recipients다. recipients는 list다. 인증은 Authorization Bearer 헤더다. 모델/MCP용 traceparent/tracestate/baggage를 메일 헤더로 전달하지 않는다.

메일 API의 2xx 이후 실제 발송 성공·스팸 분류·수신 거부는 별도 시스템 영역이다. API 로그와 수신함을 구분한다. 실패 시 “오류 메일 API 전송 실패” 또는 기동 전송 실패 WARNING만 남기며 메일 실패를 알리려고 같은 메일 API를 재귀 호출하지 않는다.

## 17. 현재 코드에서 알림을 호출하는 대표 경계

| 경계 | 대표 stage/상황 | 주의 |
|---|---|---|
| 직원정보 | employee.lookup / employee.lookup.result | 필수 조회의 1001도 중단 |
| MCP | mcp.result / mcp.tool_error_response 및 통신 오류 | 같은 문제를 여러 경계가 포착할 수 있음 |
| 가드레일 | guardrail.INPUT/OUTPUT | fail-closed 실패 시 알림 |
| 이력/HITL | 쓰기·복원·명령·종료 오류 | False 반환과 exception 구분 |
| API | 요청 처리·답변 stream·추천질문 | 사용자 답변 영향이 다른 단계 |
| 부분 답변 저장 | history.blocked_prefix.write | BLOCK 전에 보낸 허용 부분 저장 실패 |
| observability | usage/update/close 등 | Langfuse 오류가 메일을 호출할 수 있음 |
| 기동 설정 | 업무 토큰 복호화·필수 초기화 | notify_bootstrap_error 경계 |

이는 현재 구현의 대표 지도이며 “이 일곱 종류만 메일 허용”하는 코드 allowlist가 아니다. 호출 위치 추가/삭제가 실제 알림 범위를 바꾼다. Langfuse를 끄면 관측 관련 호출은 줄어들지만 모든 업무 알림이 비활성화되지는 않는다.

## 18. 메일이 안 올 때 확인 순서

1. 실행이 notify 함수까지 도달했는지 확인한다. logger만 찍었다면 발송 호출은 없다.
2. level이 ERROR 이상인지 확인한다.
3. 다섯 설정이 모두 채워져 enabled인지 확인한다. 토큰 원문을 출력하지 않는다.
4. 같은 예외 객체·stage인지 또는 기동 메일러의 최초 시도가 이미 있었는지 확인한다.
5. notify_error 반환값과 메일 전송 실패 WARNING을 확인한다.
6. DNS/연결/인증/권한/HTTP 응답을 메일 API 운영 로그에서 확인한다.
7. API 성공이면 실제 발송 시스템과 수신함을 확인한다.
8. 프로세스 강제 종료/OOM처럼 Python 경계에 도달하지 못한 장애인지 확인한다.

## 19. 메일이 너무 많이 올 때 확인 순서

1. 같은 subject라도 exc 객체나 stage가 다른지 확인한다.
2. 문자열/None exc는 dedupe 대상이 아니라는 점을 확인한다.
3. 하위 예외 → 실패 결과 → API 상위 예외로 여러 번 알리는지 확인한다.
4. 요청 밖에서 새 메일러로 호출하는지 확인한다.
5. 여러 워커/여러 요청에서 각각 호출하는지 확인한다.
6. 관측 오류가 원래 오류와 별도 발생하는지 확인한다.

제목별 전역 제한, 시간창 묶음, 복구 알림, Redis dedupe는 현재 구현이 아니다. 운영 정책으로 도입하려면 별도 설계와 테스트가 필요하며 문서에만 정책을 써서는 동작하지 않는다.

## 20. 테스트와 배포 체크리스트

test_error_mail.py를 시작점으로 HTTP client를 mock하여 검증한다. 실제 수신자에게 테스트 장애 메일을 보내는 방식은 기본 검증에 사용하지 않는다.

- 모두 미설정/일부 설정/완전 설정, 평문·암호문 동시 설정을 확인한다.
- 문자열 exc/실제 예외/None의 본문과 위치를 확인한다.
- 같은 객체·같은 stage 중복과 다른 객체·다른 stage 발송을 비교한다.
- 전송 실패 후 같은 키 재호출의 생략을 확인한다.
- 동일 기동 메일러 최초 1회와 새 메일러의 차이를 확인한다.
- 메일 토큰 복호화 실패가 재귀 발송을 일으키지 않는지 확인한다.
- 요청 식별자 보강·initial_thread_id·요청 밖 명시 정보·문맥 정리를 확인한다.
- API 실패가 원래 업무 예외/return을 대체하지 않는지 확인한다.
- trace 헤더를 메일로 전달하지 않는지 확인한다.
- 설정·템플릿 변경 뒤 모든 워커에 반영됐는지 확인한다.

기동 실패와 운영 요청 오류의 호출 예시를 먼저 익히고, 중복 기준과 요청정보 흐름을 이해한 뒤 알림 지점을 추가하는 순서가 권장된다.

## 메일이 한 통만 오거나 오지 않을 때 로그 추가 방법

아래는 운영자가 선택해서 적용할 수 있는 삽입 예시다. 현재 코드에 모든 진단 로그가 구현되어 있다는 뜻은 아니다. `notify_error`의 반환값만으로 생략 사유 전체를 구분할 수 없으므로 호출부와 내부 분기를 나눠서 확인한다.

### 1. 일반 호출부에서 전송 시도와 반환값 기록

실제 except 블록의 `exc`를 그대로 넘긴다. 예외를 문자열로 바꾸면 traceback과 예외 객체 기반 중복 제어의 의미가 달라진다.

```python
from app.error_mail import notify_error
from app.observability import logger

# 기존 except Exception as exc: 블록 내부
logger.info("[MAIL] notify.begin stage=mcp.lookup error_type=%s", type(exc).__name__)
accepted = notify_error(
    category="MCP",
    subject="문서 조회 실패",
    exc=exc,
    stage="mcp.lookup",
    content="문서 조회 처리 중 오류가 발생했습니다.",
)
logger.info("[MAIL] notify.end stage=mcp.lookup api_accepted=%s", accepted)
```

`True`는 메일 API의 HTTP 성공이다. 수신함 도착·스팸 분류·후속 메일 서버 전달까지 검증한 값은 아니다. `False`는 비활성, 레벨 미달, 중복 생략, 설정 구성 실패, HTTP 실패 등을 포함한다. 기존 except의 return 또는 raise는 이 예시 뒤에 그대로 유지한다.

### 2. 내부 중복 생략을 확인하는 위치

`app/error_mail.py`의 `notify_error`에서 `if key in state.seen:` 바로 안쪽, `return False` 직전에 다음을 넣는다. `_LOGGER`는 이 파일의 기존 logger다.

```python
_LOGGER.info(
    "[MAIL] notify.skip reason=duplicate stage=%s error_type=%s tracked=%s",
    stage or subject,
    type(exc).__name__,
    len(state.seen),
)
```

동일 요청에서 같은 예외 객체와 같은 `stage or subject` 조합인지 확인한다. 같은 제목이라는 이유만으로 전역에서 한 번만 보내는 정책은 아니다. 서로 다른 복호화 실패가 각기 다른 예외 객체이면 각각 시도할 수 있고, 하나의 예외가 여러 catch를 통과하며 같은 stage로 전달되면 생략할 수 있다.

seen 등록은 HTTP 요청보다 먼저 이뤄진다. 첫 API 요청이 실패했어도 같은 요청에서 같은 키로 다시 호출하면 생략될 수 있다. 이 동작을 단순히 '이미 수신했기 때문에 생략'이라고 문서화하면 안 된다.

### 3. 요청정보 미제공을 확인하는 위치

`notify_error` 내부에서 `identifiers.update(request_info or {})` 다음, info 문자열 생성 전에 아래를 넣는다. 값 전체 대신 채워진 필드 목록만 출력한다.

```python
_LOGGER.info(
    "[MAIL] notify.context scoped=%s identifier_keys=%s",
    state is not None,
    sorted(key for key, value in identifiers.items() if value),
)
```

`scoped=False`이면 요청 범위 밖 호출인지 확인한다. startup 실패는 일반 HTTP 요청을 받기 전이므로 session_id나 employee_id가 없는 것이 자연스럽다. `scoped=True`라도 API에서 식별자를 갱신하기 전에 오류가 발생했다면 일부 값만 있을 수 있다. 요청별 식별자를 전역 변수에 넣어 해결하면 다른 사용자의 요청과 섞일 수 있으므로 현재 request_scope와 update_error_mail_context 흐름을 사용한다.

traceparent, tracestate, baggage는 모델·MCP 전달용 헤더다. 메일 HTTP 호출에 전달하는 대상이 아니다. 메일 진단을 위해 Authorization이나 복호화된 토큰을 찍지 않는다.

### 4. bootstrap에서 두 번째 알림이 없는 경우

`ErrorMailer.notify_startup_failure`의 `if self._startup_reported:` 분기 안에 다음 로그를 넣어 생략 여부를 확인할 수 있다.

```python
_LOGGER.info("[MAIL] startup.skip reason=already_reported")
```

이 flag는 재사용 중인 mailer 인스턴스 기준이며 첫 전송 성공 후에만 켜지는 flag가 아니다. 설정 비활성이나 첫 전송 실패 후에도 해당 인스턴스는 이미 보고를 시도한 상태일 수 있다. `notify_bootstrap_error`의 `_NOTIFY_ACTIVE`는 재귀 진입 방지이므로 이 flag와 별개다.

`notify_bootstrap_error`는 반환값이 None이다. `if notify_bootstrap_error(...):`로 성공을 판정하지 않는다. startup 로그와 메일 API 로그를 확인하고, 기존 초기화 예외는 다시 raise하여 시작 실패를 유지한다.

### 5. 재현 결과를 읽는 표

| 재현 | 기대 관찰 | 오해하지 말아야 할 점 |
|---|---|---|
| 같은 요청·같은 예외·같은 stage 두 번 | 첫 시도, 두 번째 duplicate | 제목만 비교하는 전역 제한 아님 |
| 같은 예외·다른 stage | 각각 시도 가능 | 첫 오류만 보내는 일괄 정책 아님 |
| 같은 문자열 exc 두 번 | 각각 시도 가능 | 문자열은 예외 객체 dedupe 대상 아님 |
| 첫 API 실패 후 같은 키 | 첫 실패 로그, 다음 duplicate 가능 | 자동 재시도 기능 없음 |
| ERROR 미만 level | 호출 반환 False | logger의 레벨과 별도로 판단 |
| 요청 밖 일반 notify_error | 명시 request_info 없으면 식별자 부족 가능 | request scope가 자동 생성되지 않음 |
| 같은 startup mailer 재호출 | already_reported로 생략 가능 | 요청별 dedupe와 다른 제어 |

메일 테스트는 실제 수신자를 향한 호출 대신 HTTP client를 mock하여 요청 횟수·본문·반환값을 확인한다. 예외 객체를 새로 만드는 테스트와 같은 객체를 재사용하는 테스트를 구분하고, request scope를 매 테스트마다 종료해야 요청 간 독립성을 검증할 수 있다.

## 부록. 함수 탐색 지도

줄번호는 2026-11-19 작업본 기준의 탐색 보조값이다. 이후 변경 시 함수명을 검색하여 확인한다.

| 파일 | 함수 | 시작 줄 | 책임 |
|---|---|---:|---|
| [app/error_mail.py](../../app/error_mail.py) | `notify_error` | 98 | 즉시 동기 전송하고 메일 API 성공 여부를 반환한다. 자동 재시도하지 않는다. |
| [app/error_mail.py](../../app/error_mail.py) | `notify_bootstrap_error` | 286 | 기동 except에서 사용한다. 명시한 메일러 또는 현재 기동 메일러를 재사용한다. |
| [app/error_mail.py](../../app/error_mail.py) | `ErrorMailer.notify_startup_failure` | 185 | 제목·설명을 지정하여 기동 시도당 한 번 직접 발송한다. |
| [app/error_mail.py](../../app/error_mail.py) | `ErrorMailer.request_scope` | 236 | 본문의 호출·분기 계약 참고 |
| [app/error_mail.py](../../app/error_mail.py) | `ErrorMailFastAPI.__call__` | 253 | 본문의 호출·분기 계약 참고 |
| [app/error_mail.py](../../app/error_mail.py) | `update_error_mail_context` | 85 | 요청 원문을 읽지 않고 API가 확정한 식별자만 명시적으로 전달받는다. |
| [app/error_mail.py](../../app/error_mail.py) | `_error_location` | 59 | logger의 stacklevel처럼 메일 수집을 호출한 코드 위치를 반환한다. |
| [app/error_mail.py](../../app/error_mail.py) | `startup_error_mail` | 310 | 업무 Settings 생성보다 먼저 메일러를 준비하고 앱 생성 예외를 수집한다. |
| [app/error_mail.py](../../app/error_mail.py) | `bootstrap_error_mailer` | 329 | 앱 생성 경계에서 미리 만든 메일러를 요청 처리에도 그대로 사용한다. |
| [app/error_mail_settings.py](../../app/error_mail_settings.py) | `ErrorMailSettings.from_env` | 21 | 본문의 호출·분기 계약 참고 |

문서 작성 시 test_error_mail.py의 mock 실행은 완료되지 않아 중단했다. 위 체크리스트는 통과 보고서가 아니며, 코드 정적 대조와 실제 실행 검증을 구분한다. 실제 메일 발송은 수행하지 않았다.

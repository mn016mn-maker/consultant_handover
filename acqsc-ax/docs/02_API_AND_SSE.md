# API, SSE, 프론트 추가 입력 계약

기준: 2026-10-28. 근거: [models.py](../app/models.py), [api.py](../app/api.py), [streaming.py](../app/streaming.py).

## 1. 노출 경로

| 메서드·경로 | 목적 |
|---|---|
| `POST /chat` | 신규 질문과 HITL 재개를 모두 처리 |
| `GET /health` | 앱 상태·설정 확인. 모든 외부 연계의 정상 동작 보증은 아님 |
| `GET /tester` | 개발용 채팅 화면 |
| `GET /langfuse/traces` | 사번 필수 trace 조회 |
| `GET /langfuse/monitor` | Langfuse 모니터 HTML |

별도의 운영 `/resume` 요청을 만들지 않는다. 프론트는 같은 `/chat`에 `humanInput`을 넣어 재개한다. 외부 게이트웨이 prefix와 Authorization 정책은 위 앱 경로와 구분한다.

## 2. 신규 질문 예시

```http
POST /chat
Content-Type: application/json
X-Request-Id: request-001
X-Genos-Session-Id: session-001
X-Genos-Access-Token: <WAS 전달 토큰>
```

```json
{
  "question": "이번 달 전체 실적 알려줘",
  "agent_code": "PERFORMANCE_FEE",
  "endpoint": "acqsc",
  "user": {"id": "<실제 사번>", "name": null, "deptcode": null, "deptname": null}
}
```

| 필드 | 의미·처리 |
|---|---|
| question | 필수 문자열. 내부 속성은 message. 길이 1~10,000 |
| agent_code | 프론트 선택 업무. 대문자 정규화, null/공백은 미선택 |
| endpoint | 프로젝트 namespace. 누락 시 Settings.project_code 사용 |
| thread_id | HITL 상태 식별자. 최초에는 생략 가능, action 재개 시 반환값 유지 |
| humanInput | action 입력 배열. 누락/null/빈 배열은 실제 입력 없음 |
| user | 사용자 문맥. 현재 모델은 null 허용, 업무 조회는 실제 사번 전달이 기준 |

request/session/access token은 위 헤더를 사용한다. 같은 이름을 Body에 넣는 것으로 헤더를 대체하지 않는다. 게이트웨이 `Authorization`과 MCP에 전달할 `X-Genos-Access-Token`은 서로 다른 계약일 수 있다.

일반 JSON 객체 외에 `input` 래퍼, JSON 문자열, UTF-8 bytes 표현의 호환 정규화가 있지만 새 클라이언트는 일반 JSON 객체를 사용한다. 입력을 Python `eval`로 실행하지 않는다. bytes 표현은 `ast.literal_eval`을 사용한다.

## 3. SSE 직렬화

`encode_sse()`가 만드는 실제 프레임은 다음과 같다. JSON의 `event` 키로 종류를 구분하며, SSE 표준의 별도 `event:` 행을 보내는 형식이 아니다.

```text
data: {"event":"intent","data":{"intent":"PERFORMANCE_FEE"}}

data: {"event":"token","data":"조회된 실적은 ..."}

data: {"event":"token_usage","data":{"input_tokens":1234,"output_tokens":123}}

data: {"event":"end","data":"[DONE]"}

```

프레임은 빈 줄로 끝난다. 네트워크 청크 하나가 프레임 하나라는 보장은 없으므로 프론트는 빈 줄 경계까지 버퍼링한 뒤 JSON을 파싱해야 한다.

| 이벤트 | 내용 |
|---|---|
| request_id / session_id / thread_id | 현재 처리 식별자 |
| intent | 업무 분류. SWITCH_AGENT action 전에도 전달 |
| agent_code | 업무 선택이 확정된 경우 전달. 전환 승인 대기·거절에서는 생략 |
| token | 답변 조각. 누적해서 화면 구성 |
| action | 사용자 추가 입력용 객체 |
| recommendedQuestions | 설정된 추천질문 데이터 |
| duration | seconds 단위 경과 시간 |
| token_usage | 이번 HTTP 요청에서 수집된 LLM 입력/출력 토큰 합계 |
| end | data는 문자열 `[DONE]` |

현재 코드에 없는 `retrieval` 등의 이벤트를 과거 예시만 보고 구현돼 있다고 판단하지 않는다. 내부 `emit_developer_trace()`가 존재해도 개발 trace SSE를 전송한다는 뜻은 아니다.

## 4. 전환 승인 예시

응답 action은 단일 객체다. `build_action_event()`가 내부 interrupt를 외부 계약으로 바꾼다.

```json
{
  "event": "action",
  "data": {
    "code": "SWITCH_AGENT",
    "thread_id": "<반환된 thread_id>",
    "message": "질문이 '실적/수수료' 업무로 분류되었습니다. 해당 업무로 전환하시겠습니까?",
    "inputCode": "SWITCH_AGENT",
    "label": "에이전트 전환 여부",
    "type": "choice",
    "required": true,
    "allowedValues": ["yes", "no"],
    "switch_agent_code": "PERFORMANCE_FEE"
  }
}
```

문구는 현재 표시명과 프론트 선택 상태에 따라 달라진다. 다음 요청은 같은 session, 사용자, endpoint, 반환된 thread를 사용하고 새 request ID를 부여한다.

```json
{
  "question": "네",
  "agent_code": "PERFORMANCE_FEE",
  "thread_id": "<반환된 thread_id>",
  "endpoint": "acqsc",
  "user": {"id": "<같은 사번>"},
  "humanInput": [{"code": "SWITCH_AGENT", "input": "yes"}]
}
```

프론트가 보내는 code는 응답의 `inputCode`를 따른다. 모든 action에 `SWITCH_AGENT`를 사용하지 않는다. 복수 입력칸이면 action의 `inputs` 배열을 읽고 각 `inputCode`, `order`를 보존한다.

## 5. 아파트 조회의 추가 입력

1. 주소 구분 선택: `SELECT_ADDRESS_TYPE`, 값은 `new` 또는 `old`. 서버가 `new→1`, `old→2`로 변환한다.
2. 주소 대기: `INPUT_ADDRESS`와 `inputMode="message"`. 별도 선택값 대신 일반 question으로 주소를 보낸다. 같은 사용자·세션·업무·thread 문맥을 유지한다.
3. 다음 페이지: `NEXT_PAGE`, `yes/no`. 반환된 `page_no`는 방금 표시한 페이지이고 내부 cursor는 프론트에 노출하지 않는다.

`NEXT_PAGE=no`는 조회를 종료한다. yes이면 기존 주소와 구분, 다음 key를 사용한다. 일반 질문에서 주소를 새로 입력하는 흐름과 페이지 재개 흐름은 다르다.

## 6. 오류와 종료의 의미

요청 검증 실패와 업무 처리 예외는 안전한 고정 문구의 SSE fallback으로 변환되는 경로가 있다. 가드레일 정책 BLOCK과 검사 서비스 장애는 서로 다른 문구다. 정상 성공, action 대기, 거절, fallback이 모두 `end`로 끝날 수 있으므로 **end만으로 업무 성공을 판정하지 않는다.**

앱이 구성하는 정상·fallback 프레임의 종료 계약은 `[DONE]`이다. 클라이언트 연결 종료, 프로세스 강제 종료, 게이트웨이 타임아웃까지 마지막 프레임 전달을 보장할 수는 없다.

## 7. 토큰 집계와 화면 표시

LLM callback이 수집한 generation 이벤트의 inputTokens/outputTokens를 요청 단위로 합산한다. history의 지난 요청이나 MCP 호출 횟수를 더하지 않는다. provider가 usage를 주지 않은 호출은 실제 토큰 수를 복구할 수 없으므로 집계값을 완전한 과금 수치로 단정하지 않는다.

token 이벤트 하나가 모델 토큰 하나라는 뜻은 아니다. 고정답변/전체답변은 검사 후 `split_text()`의 16자 단위로 나뉠 수 있고, RAG는 문장·줄 경계 검사 후 전달한다. 표 데이터가 있다고 별도 table 이벤트가 자동 생성되는 것도 아니다. 최종 전송 계약은 `api.py`의 yield 지점을 기준으로 확인한다.

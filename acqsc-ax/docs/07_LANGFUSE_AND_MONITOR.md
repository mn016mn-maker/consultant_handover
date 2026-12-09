# Langfuse 기록, 모니터링 화면, tester 사용

기준: 2026-10-28. 근거: [observability.py](../app/observability.py), [langfuse_query.py](../app/langfuse_query.py), [모니터 중계](../tools/langfuse_monitor.py), [화면](../static/langfuse_monitor.html).

## 1. 기록의 구조

요청 전체는 trace, 단계는 span, LLM 호출은 generation으로 본다. `trace_checkpoint()`와 `record_langfuse_checkpoint()`는 중간 결과를 관측하기 위한 기록이다. LangGraph 실행 복원용 checkpointer가 아니다.

주요 연결 함수는 `langfuse_request_trace()`, `timed()/async_timed_block()`, `create_llm_usage_callback()`, `finish_langfuse_trace()`다. API의 stage_timings에는 generation, python_function, guardrail, answer_stream 등이 수집된다. 내부 개발 trace 수집기를 없애면 토큰 합산·시간 기록에 영향을 줄 수 있으므로 SSE trace가 없다는 이유로 함께 삭제하면 안 된다.

## 2. 무엇을 남기는가

| 항목 | 현재 정책 |
|---|---|
| 원본·보정 질문 | 업무 metadata에 기록, 관측 정제 정책 적용 |
| 프론트 선택 업무 / 분류 업무 | 요청 문맥·분류 결과로 추적 |
| scenario/detail | 선택 결과 및 코드 |
| MCP | 도구명·요청 ID·인자·상태·건수·호출수·시간·오류 요약 |
| MCP 인증정보 | 인자에서 token/secret/password 등 제외 |
| MCP 결과 원문·문서 본문·표 | 관측 snapshot에서 생략 |
| LLM 입력 | 역할·글자 수·SHA-256 지문 중심. 전체 근거 문서 생략 |
| LLM 출력·usage | callback이 수집한 결과와 사용량 |
| finalAnswer | 로그 preview의 짧은 길이 제한 없이 보관하되 정제 적용 |
| userId | 실제 식별값 사용. 세션 익명 식별자 경로와 구분 |
| userInfo | 허용된 사용자 필드 원문, 임의 필드·토큰 제외 |

MCP 원문을 Langfuse에서 못 찾는 것은 현재 설계상 정상이다. `contentRecorded=false`가 이를 표시한다. 업무용 원문을 삭제한 것이 아니라 관측에 보내는 사본만 요약한다. LLM 전체 프롬프트를 로그에서 재구성할 수 있다고 기대하지 말고 기록된 prompt 경로/버전과 실제 코드도 함께 본다.

**외부 가드레일 호출은 없다.** 다만 `monitoring_snapshot()`과 `sanitize_log_text()` 등 로컬의 비밀정보 정제·길이 제한은 남아 있다. ‘가드레일 미적용’은 ‘아무 정제 없이 모든 데이터를 저장’이라는 뜻이 아니다.

## 3. 시간과 토큰 해석

elapsedSeconds/durationSeconds는 초 단위다. 상위 함수 시간은 하위 호출 시간을 포함할 수 있다. inclusive 단계들을 전부 더하면 요청 실제 시간보다 커질 수 있다. MCP aggregate의 durationScope=sum_of_calls 역시 여러 호출의 합이며 병렬 실행의 실제 벽시계 시간과 다르다.

generation의 inputTokens/outputTokens/totalTokens는 모델이 반환한 usage에서 수집한다. 없으면 정확한 사용량을 알 수 없다. 최종 SSE token_usage는 해당 요청에서 수집된 generation 합계다. token 이벤트 조각 수는 모델 토큰 수가 아니다.

## 4. 오류와 completed 해석

MCP 도구 오류 응답도 `_mcp_result_failure()` 등으로 실패로 표시하도록 연결되어 있다. HTTP 예외가 발생하지 않았어도 MCP outcome=ERROR일 수 있다. 루트 trace가 completed인 것만으로 모든 하위 업무가 성공했다고 보지 말고 상태·오류 metadata·도구 outcome을 함께 확인한다.

`capture_langfuse_error()`와 `log_failure_diagnostic()`는 함수/단계/예외/traceback을 남긴다. 기록 함수 자체의 예외는 업무 응답과 격리한다. 다만 서버 기동 전 실패, 프로세스 강제 종료, exporter 실패, 관측되지 않는 외부 서비스 내부 오류까지 모두 수집된다고 보장하지 않는다.

`failed to export span batch due to timeout, max retries or shut down`은 OpenTelemetry exporter의 전송 실패 로그다. 업무 MCP 실패와 동일하지 않다. Langfuse 호스트·키·네트워크·수신 상태와 프로세스 종료 시점을 확인한다.

## 5. SSE와 저장 순서

정상 답변은 token 전송, 답변 이력 저장 등 마감 처리 후 `finish_langfuse_trace()`를 호출하고 token_usage/end를 보낸다. 현재 정책은 **end 전에 Langfuse 갱신 호출, Langfuse용 외부 가드레일 검사 없음**이다.

SDK는 배치 전송을 사용한다. 갱신 함수가 반환했다고 원격 저장·인덱싱이 끝난 것은 아니다. 요청마다 flush하지 않고 앱 종료 시 flush한다. 모니터에서 trace가 보인다는 사실만으로 프론트가 end까지 수신했다고 단정할 수도 없다.

## 6. 조회 API

`GET /langfuse/traces`의 파라미터 이름은 아래와 같다.

| 이름 | 필수 | 제약 |
|---|---|---|
| userId | 필수 | 사번 원문. 공백만 있으면 거절 |
| sessionId | 선택 | 같은 사용자 내 세션 |
| fromTimestamp | 선택 | toTimestamp와 함께. 시간대 필수 |
| toTimestamp | 선택 | 시작보다 이후 |
| page | 선택 | 기본 1, 1 이상 |
| limit | 선택 | 기본 100, 1~100 |
| traceId | 선택 | 단건 상세. userId/sessionId 일치 확인 |

시간 쌍을 생략하면 최근 24시간이다. ISO 8601의 `+09:00` 또는 Z를 사용한다. URL을 직접 문자열로 붙이면 `+`가 공백으로 해석될 수 있으므로 httpx params나 URLSearchParams를 사용한다.

```python
import httpx

response = httpx.get(
    "https://t-gbe.samsungcard.biz/api/gateway/code_serving/170/691/langfuse/traces",
    headers={"Authorization": "Bearer <게이트웨이 토큰>"},
    params={
        "userId": "<사번>",
        "sessionId": "<세션>",
        "fromTimestamp": "2026-10-28T09:00:00+09:00",
        "toTimestamp": "2026-10-28T18:00:00+09:00",
        "page": 1,
        "limit": 100,
    },
    timeout=30,
)
response.raise_for_status()
print(response.json())
```

예시 날짜는 조회 범위 예일 뿐 기본값이 아니다. API는 서버의 Langfuse public/secret key로 upstream에 요청한다. 브라우저에 프로젝트 secret key를 넣지 않는다. 별도 query API key는 현재 구현에 없다. 게이트웨이 접근통제와 앱의 사번 필터는 같은 보안 장치가 아니다.

## 7. 모니터 실행

원격 서버를 로컬 HTML에서 직접 호출하면 브라우저 CORS에 걸릴 수 있다. Python 중계 화면을 사용한다.

```powershell
python tools/langfuse_monitor.py --port 8766
```

브라우저에서 `http://localhost:8766/langfuse/monitor`를 연다. 화면에 원격 URL, Authorization 토큰, 사번, 세션, 시간을 입력한다. 프론트는 로컬 중계를 호출하고 Python이 원격 서버로 GET을 보낸다. 원격 업무 에이전트를 localhost에서 실행한다는 뜻이 아니다.

포트 8766은 기본값이며 변경 가능하다. 다른 원격 호스트가 필요하면 `--allow-host` 허용 목록을 확인한다. **현재 화면의 실제 조회는 Python 중계를 필수로 요구한다.** `MONITOR_PROXY_PATH="/monitor-proxy"`가 주입되지 않으면 get()이 조회를 거절한다. HTML 파일을 직접 열거나 앱의 `/langfuse/monitor`로 HTML만 받으면 샘플/JSON 보기만 가능하며, 독립 중계로 연 화면과 다르다.

목록에서 사용자를 찾은 뒤 trace 상세를 열고 원문→보정→분류→시나리오→MCP 요약→답변→가드레일→오류 순서로 확인한다. 상세보기는 새 기록의 요약 정책을 따르며 생략한 원문을 복원하지 않는다.

## 8. 모니터 화면 조작과 호출 과정

| 조작 | 실제 동작 |
|---|---|
| API URL 입력 | 배포된 에이전트의 `/langfuse/traces` 주소 지정 |
| Authorization 방식 선택 | Bearer 토큰 / 전체 헤더 값 직접 입력 / 사용 안 함 |
| 사번·세션·시간 입력 | userId 필수, sessionId 선택, 한국시간 입력을 시간대 포함 값으로 변환 |
| 빠른 기간 선택 | 오늘 또는 최근 시간 범위 입력 보조 |
| 조회 | 목록 API 요청. data 배열과 meta 확인 |
| 이전·다음 페이지 | page를 바꿔 다시 요청 |
| 대화 선택 | traceId를 추가해 단건 상세 요청 |
| 샘플 보기 | 화면 설명용 데이터만 표시. 실제 호출 없음 |
| 응답 JSON 붙여넣기 | Postman 등에서 받은 목록/단건 응답 표시. 실제 호출 없음 |

토큰은 화면 메모리에서 사용하며 목록·페이지 이동·상세 요청에 같은 Authorization을 적용한다. 브라우저는 로컬 `POST /monitor-proxy`에 `{url, params}`와 헤더를 보낸다. Python의 `relay()`가 허용된 원격 HTTPS 주소에 GET으로 전달한다. 기본 허용 호스트는 `t-gbe.samsungcard.biz`다. 리다이렉트를 따라가지 않으며 URL의 사용자정보·query·fragment, 허용되지 않은 파라미터를 검사한다.

중계의 외부 요청 제한시간은 30초, 브라우저의 요청 취소 기준은 45초다. 중계 접근은 localhost/127.0.0.1 Host와 같은 Origin으로 제한한다. 원격 조회가 실패하면 브라우저 Network에서 `/monitor-proxy` 응답을 먼저 보고, 400은 요청 형식·허용 대상, 403은 로컬 출처, 502는 연결/응답/리다이렉트, 504는 중계 제한시간을 확인한다. 게이트웨이가 반환한 인증 오류도 응답 상태와 본문으로 확인한다.

상세 화면은 다음 탭을 제공한다.

- **단계별 과정**: observation 시간순, 함수 위치, 상태, 경과시간, 입력·결과·metadata 상세.
- **질문 보정**: 기록된 보정 결과와 상태·이력 사용 정보. 없는 값은 추정하지 않는다.
- **MCP·조회 문서**: 도구 인자·건수·시간·outcome 요약, 문서 ID, 분류 결과.
- **프롬프트·LLM**: 모델, 사용량, 입력 지문·길이, 응답. 최신 로그는 전체 프롬프트 본문을 생략한다.
- **전체 기록**: 현재 선택한 trace JSON.

목록 응답만 있고 observations가 없으면 단계별 상세가 제한된다. 단건 API 지원 여부와 원래 저장된 기록을 확인한다. 샘플 화면에 정보가 있다고 실로그에도 반드시 그 정보가 존재하는 것은 아니다.

## 9. tester의 목적과 진입 경로

tester는 **질문을 실제 에이전트에 보내고 SSE 응답·action을 확인하는 화면**이다. Langfuse 모니터처럼 저장된 로그를 조회하는 화면이 아니다.

| 구성 | 코드 위치 |
|---|---|
| `/tester` HTML 제공 | [api.py](../app/api.py)의 create_app 내부 intent_tester() |
| 화면·요청·SSE 파싱 | [intent_tester.html](../static/intent_tester.html) |
| 질문 처리 | 같은 앱의 POST /chat |

`python main.py`를 실행했다면 기본 주소는 `http://localhost:8080/tester`다. PORT를 바꾸면 해당 포트를 사용한다. 화면은 `fetch("chat", ...)` 상대 경로를 사용하므로 현재 `/tester`와 같은 경로 기반의 `/chat`을 호출한다. 원격 URL을 자유롭게 입력하는 Postman 대체 화면과는 다르다.

파일을 직접 더블클릭하지 않고 앱의 `/tester`로 접속한다. 서버가 `__SC_AX_TESTER_BOOTSTRAP__` 위치에 prompt_version, agent_codes, chat_history_store, hitl_state_store, subagent_codes, mcp_backend를 주입하기 때문이다. 이 값은 별도 metadata API 호출로 받는 것이 아니다.

## 10. tester 입력과 요청 구성

1. Access Token에 현재 호출에 필요한 값을 입력한다. 화면의 초기 예시값이 유효한 인증을 의미하지 않는다.
2. 사번과 대화 ID(session)를 입력한다. 기존 문맥을 이어가려면 같은 값을 유지한다.
3. 부서코드·부서명, 서비스 별칭(endpoint), 선택 업무를 확인한다.
4. 질문을 입력하고 전송한다.

`submitQuestion()`은 내부 호환명인 message와 agent_code/user/endpoint/humanInput을 구성한다. `requestStream()`이 session_id를 Body에서 제외하고 헤더로 옮긴다. 실제 주요 헤더는 다음과 같다.

```text
X-Genos-Access-Token: 화면 토큰
X-Genos-Session-Id: 화면 대화 ID
X-Request-Id: 매 요청 crypto.randomUUID()
Content-Type: application/json
Accept: text/event-stream
```

화면에는 `X-Debug-Trace: true` 전송 코드도 남아 있다. **현재 API는 이를 사용하여 trace SSE를 활성화하지 않는다.** 헤더가 있다고 상세 내부 실행 기록이 브라우저로 온다고 기대하지 않는다. 내부 단계 확인에는 Langfuse를 사용한다.

## 11. tester에서 SSE와 action 확인하기

`requestStream()`은 response.body를 TextDecoder로 읽고 빈 줄 경계로 SSE 프레임을 모은 뒤 JSON을 파싱한다. `handleStreamEvent()`가 수신 이벤트를 events에 누적하고 token을 answer에 이어 붙인다.

| 이벤트/상황 | 화면 처리 |
|---|---|
| agent_code | 화면의 선택 업무 갱신 |
| token | 답변 문자열 누적 |
| recommendedQuestions | 추천질문 목록 표시 |
| action | 단일 객체 또는 inputs를 화면 입력 항목으로 정규화 |
| inputMode=message | 대기 thread를 보관하고 일반 질문창의 다음 입력 사용 |
| duration | 응답 시간 표시용 값 보관 |
| intent / token_usage | 현재 전용 상태 처리 분기는 없지만 전체 events에는 누적 |
| end | 스트림 종료 상태와 대기 입력 상태 정리 |

전환 승인이나 주소 구분 같은 action은 화면의 선택·입력값을 채우고 전송한다. `approveHitl()`은 inputCode 및 order를 보존해 humanInput을 만들고 같은 thread_id로 `/chat`을 호출한다. 아파트 주소 입력처럼 inputMode=message인 경우는 일반 질문 전송 시 pendingMessageThreadId를 붙인다.

같은 사번·session·endpoint를 유지해야 저장된 상태와 연결된다. 다른 업무를 선택하거나 값을 바꾸면 이력 범위와 재개 검증에 영향을 줄 수 있다. 다음 페이지 yes/no도 반환된 action에 따라 입력한다.

## 12. tester 화면 해석 시 주의할 현재 차이

HTML에는 trace 타임라인, state inspector, messages/표 렌더링 코드가 남아 있지만 서버가 해당 이벤트를 전송하지 않으면 채워지지 않는다. 화면 코드가 있다는 사실과 현재 API의 전송 계약은 다르다. 일반 이벤트 옆 코드 위치 표시는 고정 매핑일 수 있으며 서버가 매번 보내는 실제 stack trace가 아니다.

현재 API의 end data는 `[DONE]` 문자열이다. 화면은 과거 객체형 end의 status를 읽는 코드가 남아 있어 status가 없으면 PASS로 표시할 수 있다. **화면 PASS만으로 MCP 성공·가드레일 통과·업무 완료를 확정하지 않는다.** action, 답변 내용, 원본 이벤트, Langfuse outcome을 함께 확인한다.

초기화 버튼은 화면을 비우는 용도다. Redis 이력·HITL 삭제 요청을 보내지 않으며 session도 유지한다. 완전히 새 대화 문맥을 보려면 새 session ID를 사용한다. 현재 resetForm은 pendingMessageThreadId 등 모든 내부 상태를 명시적으로 초기화하는 함수가 아니므로, 대기 중이던 action을 완전히 분리하려면 화면 새로고침 후 새 session을 지정한다.

위 차이는 현재 소스를 그대로 설명한 것이다. 이번 문서 수정에서 화면 동작이나 API 코드는 변경하지 않았다.

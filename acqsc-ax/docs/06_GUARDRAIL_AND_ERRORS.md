# 가드레일, 스트리밍 차단, 오류 처리

기준: 2026-10-28. 근거: [guardrail.py](../app/guardrail.py), [api.py](../app/api.py), [streaming.py](../app/streaming.py), [error_responses.py](../app/error_responses.py).

## 1. 현재 적용 범위

| 대상 | 외부 가드레일 검사 |
|---|---|
| 사용자 질문 | INPUT 검사 |
| humanInput | 현재 API에서 별도 가드레일 재검사 없이 to_hitl_value로 전달. 입력 형식·허용값 검증은 별도 |
| 최종 답변 | OUTPUT 검사 |
| RAG 스트림 | 문장·줄 등으로 버퍼링한 후 OUTPUT 검사 |
| action 안내문 | OUTPUT 검사 |
| renderables 구조 자체 | 현재 API에서는 deepcopy로 보관하며 별도 전수 검사하지 않음 |
| Redis 이력 저장 직전 | 저장소에서 별도 검사하지 않음 |
| Redis HITL 저장 직전 | 저장소에서 별도 검사하지 않음 |
| Langfuse 기록 | 외부 가드레일을 별도로 호출하지 않음 |
| 시스템 프롬프트 파일 | 별도 전수 검사 파이프라인 없음 |

저장 전에 재검사하지 않는 것과 최초 입력·출력 검사를 생략하는 것은 다르다. `redis_guardrail.py`와 이름에 guard가 남은 함수만 보고 현재 저장 경로에서 외부 검사가 수행된다고 판단하지 않는다. create_app에서 조립되는 실제 객체·호출을 기준으로 확인한다.

## 2. 설정

| 설정 | 기본값·역할 |
|---|---|
| AI_GUARDRAIL_ENABLED | true. false이면 DisabledGuardrailClient로 외부 호출 생략 |
| AI_GUARDRAIL_API_KEY | 활성화 시 필수 |
| AI_GUARDRAIL_TIMEOUT_SECONDS | 15초 |
| AI_GUARDRAIL_FAIL_OPEN | false. 검사 장애를 허용할지 결정 |
| AI_GUARDRAIL_BASE_URL / ENDPOINT_PATH | 검사 서비스 주소와 경로 |

환경 변경 후 앱 재시작이 필요하다. fail-open은 전체 OFF와 다르다. 활성화된 검사의 장애 처리만 바꾼다. 비밀값 제거·로그 요약 정책과 Langfuse enable도 별개다.

## 3. PASS, MASK, BLOCK, 검사 오류

PASS는 검사 통과, MASK는 검사 서비스가 마스킹 결과를 제공한 판정, BLOCK은 정책상 출력 중단이다. 검사 응답의 processed_content 및 mask 정보는 `parse_guardrail_response()`에서 정규화한다. **현재 일반 질문 INPUT과 `_guard_output_text()`는 허용 여부만 확인하고 PASS/MASK이면 원문을 사용한다.** 서비스가 제공한 마스킹 문자열을 업무 질의나 최종 답변에 자동 적용하지 않는다. 핵심 연결점은 `_original_text_if_guardrail_allowed()`다.

정책 BLOCK 문구와 검사 서비스 오류 문구는 API 상수로 분리되어 있다.

```text
SAFE_GUARDRAIL_BLOCK_MESSAGE
  요청하신 내용은 보안 정책에 따라 답변을 제공할 수 없습니다.

SAFE_GUARDRAIL_ERROR_MESSAGE
  보안 검사 서비스 오류로 요청을 처리하지 못했습니다. 잠시 후 다시 시도해 주세요.
```

시간 초과·호출 실패·응답 형식 오류는 사용자 질문의 정책 위반과 다르다. `_processing_failure_message()`는 래핑된 예외에서도 이 차이를 구분한다. 운영 모니터에서도 BLOCK과 FAILED를 나누어 본다.

## 4. 답변 검사 방식 두 가지

### whole_answer

전체 답변을 모은 뒤 한 번 검사한다. 통과한 문장을 split_text로 나누어 token SSE로 보낼 수 있다. **SSE 조각이 여러 개여도 같은 횟수의 검사가 수행된 것은 아니다.** 실적 전용 answer handler의 기본 정책이 여기에 해당한다.

### guard_each_chunk

이름은 chunk이지만 현재 API가 `buffer_guardrail_segments()`로 LLM 조각을 모은다. 경계는 온점만이 아니라 `.?!。？！`, 줄바꿈, 최대 500자 상한, 정상 종료 시 잔여 문자열이다. 소수점·URL 등 일부 중간 문장부호를 피하도록 처리한다. 완전한 자연어 문장 분석기는 아니다.

버퍼링된 segment를 `_guard_output_text()`로 검사하고 통과한 내용만 전송한다. 따라서 print 위치가 원본 LLM 생성기이면 짧은 조각이 보일 수 있고, 검사 직전이면 합쳐진 단위가 보여야 한다. rag_token이라는 surface 이름 자체는 원본 토큰 하나라는 뜻이 아니다.

## 5. 스트리밍 중 BLOCK

이미 전송된 앞부분은 회수할 수 없다. BLOCK된 단위와 후속 미검사 내용은 전송하지 않고 차단 안내로 전환한다. 먼저 통과해 실제 전송한 접두부가 있으면 부분 답변 이력으로 저장하는 경로가 있다.

부분 이력에는 `partial=true`, `terminationReason=OUTPUT_BLOCK` 등의 정보를 남긴다. BLOCK된 본문이나 차단 고정문구를 정상 답변 접두부에 섞지 않는다. 첫 단위부터 차단되면 저장할 접두부가 없다. whole_answer가 차단되면 앞서 전송한 답변이 없으므로 동일한 부분 이력이 생기지 않는다.

## 6. 표와 화면 데이터

답변 문자열과 renderables를 구분한다. 표는 화면용 구조이며 답변 생성의 llm_markdown과 같지 않을 수 있다. 현재 API의 `guarded_renderables`는 이름과 달리 prepared.renderables를 deepcopy한 값이다. 구조 전체를 별도 외부 검사하는 것으로 설명하면 안 된다. 답변 본문에 포함되어 출력되는 Markdown은 해당 답변 문자열 검사에 포함되지만, 내부 MCP 원문이나 별도 표 객체가 모두 검사되는 것은 아니다. BLOCK이면 renderables를 비우며, 정상 이력 metadata에 보관하는 경로가 있다. 실제 프론트가 받는 데이터는 SSE yield 지점이 기준이다.

## 7. 오류가 사용자에게 가는 경로

1. 모델·HTTP 입력 오류는 API 예외 처리기로 들어간다.
2. MCP 예외나 도구 오류 결과는 실행 결과 ERROR 또는 안전한 사용자 문구로 정규화한다.
3. handler 파싱 오류는 run_scenario_handler의 진단 기록 및 실패 결과로 이어진다.
4. 답변 생성·출력 검사 오류는 스트림 예외 처리와 fallback 경로로 이어진다.
5. 사용자에게 내부 traceback·토큰을 직접 노출하지 않고 서버 로그/Langfuse에 진단을 남긴다.

`log_failure_diagnostic()`은 예외 원인·함수·단계를 기록하고, `capture_langfuse_error()`와 middleware는 관측 오류를 수집한다. logging을 모두 끄면 외부 SDK exporter 실패 등 로그로만 드러나는 문제를 놓칠 수 있다. Langfuse 자체 장애까지 Langfuse에 반드시 기록된다고 보장할 수는 없다.

## 8. 진단 순서

먼저 input인지 output인지, 정책 BLOCK인지 검사 장애인지, whole_answer인지 guard_each_chunk인지 확인한다. 같은 request/session/thread로 마지막 성공 단계를 찾고 예외의 cause까지 본다. 임시 print는 단계·판정·길이 위주로 사용하고 본문 전체가 필요하면 제한된 재현 환경에서 확인한다.

확인할 분기는 INPUT 허용·BLOCK, OUTPUT 전체답변 허용·BLOCK, 문장 스트리밍 중 BLOCK, 검사 장애의 fail-open/fail-closed다. 실제 전송 문자열과 저장된 부분 답변을 함께 확인하며, 이름만 남은 함수나 변수로 현재 검사 여부를 판단하지 않는다.

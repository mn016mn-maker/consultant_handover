# 05. 로그·LLM 사용량·Langfuse·장애 추적 인수인계

기준일: 2026-11-19. 현재 코드의 관측 동작을 설명한다. 과거 문서의 공통 record_failure 함수 도입 제안이나 가상 알림 정책을 구현 완료로 기술하지 않는다. 메일 호출법과 중복 기준은 [06](06_BUSINESS_EMAIL_ALERT_POLICY.md)에 통합했다.

## 목차

- [1. 서로 다른 네 가지 수단](#1-서로-다른-네-가지-수단)
- [2. 파일 지도](#2-파일-지도)
- [3. 요청 한 건을 추적하는 순서](#3-요청-한-건을-추적하는-순서)
- [4. 현재 콘솔 로그 정책](#4-현재-콘솔-로그-정책)
- [5. INFO/WARNING/ERROR/CRITICAL의 해석](#5-infowarningerrorcritical의-해석)
- [6. log_failure_diagnostic 사용](#6-log_failure_diagnostic-사용)
- [7. 예외가 아닌 실패 결과](#7-예외가-아닌-실패-결과)
- [8. 이력·HITL·Redis 실패](#8-이력hitlredis-실패)
- [9. 오류 안내 처리 중 다시 실패하는 경우](#9-오류-안내-처리-중-다시-실패하는-경우)
- [10. 차단 전 답변 이력 저장 실패](#10-차단-전-답변-이력-저장-실패)
- [11. LLM 사용량 수집 원리](#11-llm-사용량-수집-원리)
- [12. 자격기준에 사용량 로그를 추가할 위치](#12-자격기준에-사용량-로그를-추가할-위치)
- [13. Langfuse 활성 조건과 한계](#13-langfuse-활성-조건과-한계)
- [14. observability 자체 오류](#14-observability-자체-오류)
- [15. 시간·토큰·추적 ID 읽는 법](#15-시간토큰추적-id-읽는-법)
- [16. 장애별 첫 확인 지점](#16-장애별-첫-확인-지점)
- [17. 운영 검증과 테스트](#17-운영-검증과-테스트)
- [로그를 직접 추가하는 실무 절차](#로그를-직접-추가하는-실무-절차)
  - [1. 로그 호출 위치와 예외 발생 위치를 구분한다](#1-로그-호출-위치와-예외-발생-위치를-구분한다)
  - [2. 예외를 잡는 곳에서는 traceback을 보존한다](#2-예외를-잡는-곳에서는-traceback을-보존한다)
  - [3. 원인과 후속 실패를 각각 읽는다](#3-원인과-후속-실패를-각각-읽는다)
  - [4. 로그가 안 보이는 경우의 확인 순서](#4-로그가-안-보이는-경우의-확인-순서)
  - [5. 한 요청의 관찰표를 만든다](#5-한-요청의-관찰표를-만든다)
- [부록. 함수 탐색 지도](#부록-함수-탐색-지도)

## 1. 서로 다른 네 가지 수단

| 수단 | 목적 | 호출만으로 메일 발송 여부 |
|---|---|---|
| logger.info/warning/error/critical | 콘솔·배포 로그 수집기 기록 | 자동 발송하지 않음 |
| log_failure_diagnostic | 실패 단계·근본 예외·확인 지점과 traceback | 원래 장애 메일을 자동 보장하지 않음 |
| capture_langfuse_error / timed / callback | trace/span/generation 관측 | 계측 실패를 별도 메일로 알리는 호출부는 존재 |
| notify_error / notify_bootstrap_error | 운영 알림 API 요청 | 해당 함수의 조건에 따라 즉시 시도 |

로그 레벨이 ERROR라고 모든 로그가 메일로 가는 logging.Handler 구조가 아니다. 반대로 코드가 WARNING을 남기면서 collect_error_mail을 기본 ERROR 레벨로 호출하면 메일은 시도된다. 콘솔 레벨과 메일 레벨을 따로 확인한다.

## 2. 파일 지도

| 파일 | 읽어야 할 함수/구역 |
|---|---|
| [observability.py](../../app/observability.py) | configure_logging, log_context, log_failure_diagnostic, timed, collect_llm_usage, callback, Langfuse 경계 |
| [api.py](../../app/api.py) | 오류 handler, SSE except, _safe_error_fallback, _save_blocked_answer_prefix |
| [mcp/client.py](../../app/mcp/client.py) | complete_step, transport/protocol/tool 오류 |
| [guardrail.py](../../app/guardrail.py) | process_text 실패와 fail-open/fail-closed |
| [history.py](../../app/history.py) | 읽기/쓰기 실패와 계속 처리 여부 |
| [hitl_store.py](../../app/hitl_store.py) | 복원/명령 실패 및 재개 중단 |
| [redis_connection.py](../../app/redis_connection.py) | 제한 재시도와 쓰기 완료 표식 |
| [error_mail.py](../../app/error_mail.py) | 알림 전송과 요청 식별자 |
| [trace_headers.py](../../app/trace_headers.py) | 분산 추적 헤더 수신·전달 |

## 3. 요청 한 건을 추적하는 순서

```text
request_id 수신
→ session_id / thread_id / 내부 user_id 문맥 바인딩
→ 직원정보 선조회
→ 입력 검사
→ 보정 / 마스터 분류
→ subagent 원선택 / 후처리
→ MCP 요청 / 결과 / output
→ answerability 또는 데이터 답변 판정
→ 최종 답변 / OUTPUT 검사
→ 이력 저장 / trace 최종 갱신 / SSE 종료
```

먼저 사용자에게 보인 현상과 request_id를 확보한다. 같은 session_id에 여러 요청이 있을 수 있으므로 session만으로 한 요청을 단정하지 않는다. thread가 업무 전환으로 바뀌는 경우도 있어 메일의 initial_thread_id와 현재 thread_id를 구분한다.

`log_context`는 ContextVar를 사용한다. 로그 필터가 request_id/session_id/thread_id를 채우고 user_id는 안정적인 지문으로 표시한다. 원문 사번과 로그 user_id 문자열을 그대로 대조하면 일치하지 않을 수 있다.

## 4. 현재 콘솔 로그 정책

`configure_logging`은 root handler와 app logger에 필터·formatter를 적용한다. Windows 출력 스트림은 지원되는 경우 UTF-8로 설정한다. Uvicorn이 먼저 만든 handler에도 적용하므로 basicConfig 한 번만 보고 판단하지 않는다.

| 구성요소 | 동작 |
|---|---|
| _RequestContextFilter | 요청 식별자 추가, 사용자 지문 처리 |
| _LogGuardrailFilter | 인자 정제, 마지막 출력 경계 추가 정제 |
| _CompactFlowInfoFilter | app INFO 중 `========`로 시작하는 상세 로그 숨김 |
| _ReadableMultilineFormatter | `|` 필드 줄바꿈, 구조값 표시, KST 시간, 예외 내용 보호 |

WARNING 이상은 compact INFO 필터의 숨김 대상이 아니다. 테스트 경로와 외부 logger도 같은 규칙으로 모두 숨겨지는 것은 아니다. 새 INFO가 보이지 않으면 로그 레벨뿐 아니라 prefix와 logger.name을 확인한다. 운영 흐름 로그는 `FLOW ...` 형식을 사용한다.

시간 포맷은 서버 OS timezone과 별개로 UTC+09:00이다. `datefmt`의 `%d`는 일(day)이고 logger 포맷 인자의 `%d`는 정수다. 날짜 객체와 dict는 logger의 `%s`로 전달하면 된다.

```python
logger.info("FLOW 조회 완료 | 기준일=%s | 건수=%d | 조건=%s", today.isoformat(), count, safe_parameters)
```

safe_parameters에는 토큰·원문 고객정보를 넣지 않는다. 마스킹 필터가 있다는 이유로 원본 전체를 기록하는 습관을 만들지 않는다.

## 5. INFO/WARNING/ERROR/CRITICAL의 해석

- INFO: 정상 경로의 시작·분류·종료·건수·시간. 무데이터는 일반적으로 업무 결과다.
- WARNING: 대체 경로로 계속 처리하거나 관측·추천질문·이력 일부를 포기한 상황. 업무 영향은 호출부를 읽는다.
- ERROR: 현재 업무 단계가 실패했거나 실패 결과가 만들어진 상황. 예외가 raise되는지 실패 반환으로 바뀌는지 확인한다.
- CRITICAL: 서비스 필수 초기화 같은 중대한 실패를 명시적으로 기록하는 경계. 모든 exception을 CRITICAL로 올리지 않는다.

`logger.exception`은 except 안에서 traceback을 붙이는 ERROR 기록이다. logging만 호출하면 예외를 다시 던지지 않는다. 원래 처리를 중단하려면 호출부에서 raise해야 한다. logger.error의 exc_info도 제어 흐름을 바꾸지 않는다.

## 6. log_failure_diagnostic 사용

이 함수는 stage, code_location, exc, likely_cause, corrective_action, retry_count, context를 받는다. 예외 체인의 가장 안쪽 원인을 따라가 유형을 함께 기록한다. context에는 비밀을 제거한 요약만 넣는다.

```python
try:
    result = await service.execute()
except Exception as exc:
    log_failure_diagnostic(
        stage="업무 데이터 정제",
        code_location="app/mcp/scenarios/example.py:build_output",
        exc=exc,
        likely_cause="MCP 응답 필드 또는 숫자 형식 불일치",
        corrective_action="응답 스키마와 output 필드 매핑 확인",
        context={"detail_code": detail_code},
    )
    raise
```

이것은 적용 위치 설명용 예시이며 example.py가 현재 프로젝트의 실행 파일이라는 뜻은 아니다. 실제 원래 예외 메일이 필요한 경계에서는 notify_error를 명시적으로 호출한다. 기존 상위 경계에서 발송한다면 하위에도 무조건 중복 추가하지 않는다.

formatter는 traceback 프레임을 유지하면서 예외 메시지 본문을 길이·지문으로 보호한다. 상세 오류 원문이 콘솔에 없다고 traceback 수집 자체가 실패한 것으로 보지 않는다.

## 7. 예외가 아닌 실패 결과

MCP HTTP 요청이 완료되어도 `isError=true` 또는 succeeded=false/outcome=ERROR일 수 있다. client의 `complete_step`은 이 실패 결과를 확인하여 메일을 호출한다. `except`에만 계측을 넣으면 이런 실패를 놓친다.

업무코드 1001은 succeeded=true/NO_DATA다. 정상 빈 조회를 ERROR로 집계하지 않는다. 다만 직원정보 선조회는 업무 진행에 필요한 공통 단계라서 그 1001을 별도 실패로 처리한다. 같은 코드라도 호출 목적에 따른 후처리가 다르다.

파싱 오류, 구조화 응답 누락, timeout, 도구 오류는 각각 다른 원인이다. `MCP 호출 실패` 제목 하나만 보고 서버 네트워크 문제로 단정하지 않는다. step_code, business_code, outcome과 예외 유형을 함께 확인한다.

## 8. 이력·HITL·Redis 실패

이력 저장 실패는 반환 False로 흡수되어 답변 처리를 이어가는 경로가 있다. 호출자가 예외만 감시하면 이 상황을 놓칠 수 있다. history 모듈의 자체 로그와 메일을 같이 본다.

HITL 상태는 다음 action을 재개하는 데 필수이므로 저장소 불능과 상태 부재/만료를 구분한다. `HitlStateStoreUnavailableError`와 `HitlStateNotFoundError`를 같은 장애로 해석하지 않는다. 다른 사번의 상태를 요청한 경우도 상태 부재처럼 처리될 수 있다.

Redis 연결 복구는 `ResilientRedis._retry`가 담당한다. 연결/timeout 계열은 총 3회 시도하고 추가 시도 전 0.2초, 0.5초 대기한다. 인증/권한 오류는 재시도하지 않는다. SDK 자체 retry는 0으로 설정하여 중첩을 피한다. SET/DEL은 완료 표식, 이력 EVAL은 dedupe 계약을 이용한다.

LLM_MAX_RETRIES=0과 MCP_MAX_RETRIES=0이어도 이 Redis 재시도가 사라지는 것은 아니다. 장애 시간 계산에서 각 계층의 timeout과 시도 횟수를 구분한다.

## 9. 오류 안내 처리 중 다시 실패하는 경우

`_safe_error_fallback`은 원래 오류를 사용자에게 안내할 문장을 OUTPUT 가드레일로 검사한다. 이 검사 자체가 실패할 수 있다. 따라서 “오류 안내문 검사 실패”는 원래 업무 장애와 별도의 두 번째 오류다.

- 원래 MCP가 실패했다.
- 오류 안내문을 만들었다.
- 가드레일 서버가 실패했다.
- 마지막 안전 문구로 응답한다.

이때 경고가 있었다고 원래 MCP 오류가 사라진 것이 아니다. 메일·trace에서 각 stage를 구분한다. 예외 없는 BLOCK 판정과 가드레일 서비스 통신 실패도 구분한다. fail-open이면 원문 통과, fail-closed이면 예외/차단 경로로 이어진다.

## 10. 차단 전 답변 이력 저장 실패

문서 RAG가 일부 문장을 통과시켜 이미 전송한 뒤 다음 문장에서 BLOCK이 발생할 수 있다. `_save_blocked_answer_prefix`는 검사 통과 후 실제로 보낸 부분만 assistant 이력에 저장한다. metadata에 partial=True, terminationReason=OUTPUT_BLOCK을 넣는다.

이 저장 중 예외가 발생하면 “차단 전 답변 이력 저장 실패” 메일과 경고가 남는다. 차단된 문장을 저장하려는 것이 아니다. content가 없거나 agent_code가 없으면 저장을 생략한다. 반환 False와 raise 예외 경로는 서로 다르므로 저장소 내부 로그도 함께 확인한다.

## 11. LLM 사용량 수집 원리

`create_llm_usage_callback`이 모델에 연결되어야 collect_llm_usage가 호출 결과를 수집할 수 있다. 콜백은 run_id별 시작 시간을 기록하고 on_llm_end에서 usage와 duration을 수집한다. Langfuse가 비활성이어도 로컬 사용량 기록과 로그는 별도로 동작할 수 있다.

`LlmUsageCollection.snapshot()` 결과:

| key | 의미 |
|---|---|
| call_count | 수집된 run 개수 |
| input_tokens | 모든 수집 호출이 제공한 경우 합계, 아니면 None |
| output_tokens | 같은 기준 |
| total_tokens | 같은 기준 |
| llm_seconds | 모든 duration이 있으면 합계, 아니면 None |

미제공을 0으로 바꾸지 않는다. None과 실제 0은 다르다. logger 인자는 `%s`를 사용하면 None에서도 포맷 오류가 없다. 중첩 collect_llm_usage는 가장 안쪽 collection을 사용하고 종료 시 이전 문맥을 복원한다. 바깥 수집기에 자동으로 모두 중복 합산되는 구조로 이해하면 안 된다.

## 12. 자격기준에 사용량 로그를 추가할 위치

현재 qualification.py에는 최종 답변용 collect_llm_usage 블록을 추가하지 않은 상태다. 기존 answer 모델에는 callback이 연결되어 있다. 아래는 필요한 경우 적용할 수정 예시이며 문서 작성 작업에서는 실행 코드를 변경하지 않는다.

삽입 위치는 `_stream_qualification_answer` 내부의 `context.llm.astream(...)` 전체다. 스트림 객체 생성만 감싸지 말고 끝까지 반복 소비하는 구간을 감싼다.

```python
from app.observability import collect_llm_usage

# 기존 try 안, llm None 검증 다음
has_answer_text = False
with collect_llm_usage() as usage_collection:
    async for chunk in context.llm.astream(
        [SystemMessage(content=system_prompt), HumanMessage(content=human_prompt)]
    ):
        chunk_text = _message_content_text(getattr(chunk, "content", ""))
        if chunk_text.strip():
            has_answer_text = True
        if chunk_text:
            yield chunk_text

usage = usage_collection.snapshot()
logger.info(
    "FLOW 자격기준 최종 답변 사용량 | 호출수=%s | 입력토큰=%s | 출력토큰=%s | 합계토큰=%s | LLM초=%s",
    usage["call_count"], usage["input_tokens"], usage["output_tokens"],
    usage["total_tokens"], usage["llm_seconds"],
)
if not has_answer_text:
    raise RuntimeError("자격기준 답변 생성 LLM이 빈 응답을 반환했습니다.")
```

기존 except/log_failure_diagnostic/raise는 유지한다. 이 예시는 정상 스트림 완료 시 집계한다. 중도 종료·예외에서도 반드시 로그가 필요하면 스트림 정리와 context 복원을 고려한 finally 경계를 별도로 설계한다. 소비를 완료하기 전 snapshot은 최종 사용량이 아닐 수 있다.

answerability 호출량은 이 블록에 포함되지 않는다. 필요하면 qualification_rag_output의 `context.answerability.is_answerable` 구간에 별도 collector를 둔다. 최종 생성과 근거 판정을 같은 이름으로 합치면 병목을 구분하기 어렵다.

## 13. Langfuse 활성 조건과 한계

configure_langfuse는 Settings로 받은 enabled/host/public key/secret key와 SDK 요구 버전을 확인한다. 현재 코드의 요구 SDK 버전은 4.14.0이다. 외부 최신 버전 권장이라는 뜻이 아니라 이 코드의 초기화 조건이다.

초기화 실패는 관측만 비활성화하고 업무를 계속하는 설계다. Langfuse를 false로 하면 원격 span/generation 관련 경로는 생략되지만 Python logger, 사용량 callback, 오류 메일, MCP, Redis의 오류까지 없어지지는 않는다.

관측 데이터는 원문을 그대로 저장하기보다 monitoring_snapshot과 요약 함수를 사용한다. MCP raw result 대신 결과 상태·건수·요약이 들어갈 수 있다. 원격 화면에 문서 원문이 없다는 이유로 문서 검색이 실행되지 않았다고 판단하지 않는다.

flush는 종료 시 수행하며, 요청의 end 이벤트가 원격 export 완료를 보증하지 않는다. SDK의 백그라운드 전송 실패와 업무 요청 성공은 별개다.

## 14. observability 자체 오류

_safe_langfuse_update, capture_langfuse_error, observation 종료, checkpoint, LLM 사용량 기록 등이 실패할 수 있다. 현재 코드에는 이런 실패를 collect_error_mail로 알리는 지점이 여러 개 있다. “관측 오류는 모두 콘솔만 남긴다”는 과거 제안과 다르다.

원래 예외를 기록하다가 기록용 SDK가 실패하면 원래오류 유형과 기록오류 유형을 따로 남긴다. 원격 관측 실패로 업무를 다시 실패시키지 않는 catch 경계가 있다. 메일 전송 실패 역시 경고로 끝나며 재귀적으로 메일을 보내지 않는다.

## 15. 시간·토큰·추적 ID 읽는 법

- 요청 duration은 사용자 요청 전체 경과 시간이다.
- 함수 timed 시간은 중첩 구간을 포함할 수 있어 합계가 요청 시간을 초과할 수 있다.
- LLM seconds는 callback의 모델 run 시간이다. 스트림 소비/출력 검사 방식의 영향을 이해해야 한다.
- token_usage의 미제공 값과 0을 구별한다.
- MCP request_id와 외부 X-Request-Id가 같은 필드라고 가정하지 않는다.
- traceparent 등은 모델/MCP에 전달하는 분산 추적 헤더이며 메일 인증 헤더가 아니다.

## 16. 장애별 첫 확인 지점

| 현상 | 순서 |
|---|---|
| INFO가 안 보임 | logger level → compact prefix → handler/filter |
| 로그에는 정상인데 사용자가 오류 | 최종 stream → OUTPUT 검사 → SSE 전송 경계 |
| 메일만 여러 개 | 실제 notify 호출수 → 예외 객체/ stage → 기동 여부 |
| MCP 무데이터가 장애로 잡힘 | 1001 정규화 → 직원조회 같은 필수 단계 후처리 |
| Langfuse false인데 오류 지속 | logger/Redis/MCP/메일 경로 분리 |
| 토큰 수가 None | 모델 usage 제공 여부 → callback 연결 → collector 범위 |
| action 재개 시 분류 로그 없음 | entry_stage와 재개 노드 확인 |
| 한 요청의 로그가 다른 요청과 섞임 | ContextVar 설정/해제와 비동기 작업 경계 확인 |

## 17. 운영 검증과 테스트

콘솔/KST/민감정보 정제는 test_logging_timezone.py, test_observability_guardrail.py를 확인한다. LLM 계측·trace는 test_langfuse_error_coverage.py, test_developer_trace.py, test_trace_headers.py를 확인한다. 부분 출력과 차단은 test_sentence_guardrail_streaming.py, test_rag_stream_guardrail_policy.py, test_guardrail_errors.py가 시작점이다.

실패 주입 테스트는 외부 메일·팩스·실제 고객 조회를 mock으로 대체한다. 업무 실패, 관측 실패, 알림 실패를 각각 주입하여 원래 예외와 반환 계약이 유지되는지 확인한다. ERROR 로그 개수와 사용자 장애 개수를 동일하게 세지 않는다.

## 로그를 직접 추가하는 실무 절차

이 절의 코드는 삽입 예시이며 런타임에 반영한 변경은 아니다. 먼저 해당 함수가 실제 실행되는지 진입 로그를 한 개 넣고, 그다음 분기 직전과 반환 직전에 추가한다. 진입 로그 없이 함수 끝에만 로그를 넣으면 조기 return, 예외, 다른 handler 선택을 구분할 수 없다.

### 1. 로그 호출 위치와 예외 발생 위치를 구분한다

현재 formatter의 `호출코드`는 logger를 호출한 모듈·함수·라인이다. 실제 원인 예외가 발생한 위치는 traceback에서 찾는다. helper를 거쳐 로그를 남기는 경우에는 두 위치가 다를 수 있다.

```python
from app.observability import logger

logger.info("[FLOW] lookup.start row_count=%s", len(grid_rows))
```

위 예시는 `grid_rows`가 정의된 함수에 넣는다. `%s`는 문자열뿐 아니라 숫자, dict, 날짜 객체도 문자열로 표시할 수 있다. `%d`는 정수 표시용이다. 날짜를 원하는 형식으로 표시하려면 날짜 객체에 `strftime("%Y-%m-%d")`를 적용한 뒤 `%s`로 넣는다. dict는 `%s`로 출력할 수 있지만 요청 헤더 전체나 고객 원문 전체를 출력하는 대신 필요한 키만 선택한다.

공통 helper에서 호출자의 위치가 필요한 경우 Python logging의 `stacklevel`을 이용할 수 있다. 아래 helper를 호출하면 호출한 쪽 위치를 기록한다. 여러 helper를 거치면 실제 호출 깊이에 맞춰야 한다.

```python
def log_flow(message: str, *args: object) -> None:
    logger.info(message, *args, stacklevel=2)
```

이는 logger의 위치 설정이다. 메일의 `_error_location()` 선택 규칙을 변경하는 기능은 아니다.

### 2. 예외를 잡는 곳에서는 traceback을 보존한다

```python
try:
    result = await perform_lookup()
except Exception:
    logger.exception("[MCP] lookup.failed")
    raise
```

`perform_lookup`은 설명용 이름이며 실제 호출로 바꾼다. `logger.exception`은 except 블록 안에서 사용하고 현재 예외 traceback을 기록한다. `raise`는 기존 실패 흐름을 유지한다. 기존 코드가 예외를 실패 결과로 바꾸는 구조라면 그 반환 구조를 유지하고 로그만 추가한다. 로그 예시를 붙이면서 무조건 raise하도록 바꾸면 업무 동작이 달라진다.

예외가 아닌 업무 실패 결과에는 현재 예외 traceback이 없다. 이런 곳에서 `logger.exception`을 호출하면 유효한 원인 traceback을 얻을 수 없다. 실패 코드·단계·결과 상태를 `logger.error`로 기록하고 메일 필요 여부는 `notify_error` 호출로 명시한다.

### 3. 원인과 후속 실패를 각각 읽는다

API의 오류 안내 처리 실패는 원래 오류 후 안내 생성·검사 등에서도 실패한 경우다. 원래 오류를 이 로그 하나로 대체해서 해석하면 안 된다. 동일 request_id에서 앞선 ERROR를 먼저 찾고, 안내 실패 로그의 예외 종류를 별도로 확인한다.

차단 전 답변 이력 저장 실패는 차단 과정에서 남길 답변 이력 저장이 실패한 경우다. 생성 답변의 차단 여부와 Redis 저장 성공 여부는 서로 다른 결과다. 이 로그가 없다고 정상 답변이라는 뜻은 아니고, 있다고 차단이 해제됐다는 뜻도 아니다.

### 4. 로그가 안 보이는 경우의 확인 순서

1. logger 이름과 실행 프로세스가 맞는지 확인한다. 다른 worker의 로그를 보고 있을 수 있다.
2. 함수 시작에 `[FLOW] 함수명.enter`를 남겨 실제 진입을 확인한다.
3. 해당 프로세스의 effective level이 INFO를 허용하는지 확인한다.
4. `========`로 시작하는 INFO는 현재 compact 필터에 의해 생략될 수 있으므로 예시는 `[FLOW]`로 시작한다.
5. action 재개인지 신규 질문인지 확인한다. 재개 지점 이전의 router 로그가 다시 찍히지 않는 것은 가능한 동작이다.
6. 조기 return 전에 분기 사유 로그를 넣는다. 함수 마지막 로그만으로 미실행을 판단하지 않는다.
7. 비동기 스트림은 실제 소비되어야 실행된다. generator 객체만 생성하고 순회하지 않으면 내부 로그가 없다.

### 5. 한 요청의 관찰표를 만든다

| 단계 | 최소 관찰값 | 원문 없이 판단할 수 있는 것 |
|---|---|---|
| 요청 진입 | request_id, session_id, thread_id 존재 여부 | 요청 범위 연결 여부 |
| 이력 조회 | 조회 성공 여부, 메시지 수 | 문맥 누락 여부 |
| refinement | 원질문과 보정질문 길이, 변경 여부 | 보정 실행 여부 |
| 분류 | master/detail, action 유무 | 선택한 업무 경로 |
| MCP | tool/step, outcome, page, 행 수 | 호출·페이지·무데이터 구분 |
| RAG | 검색 건수, 필터 후 건수 | 검색 실패와 정제 탈락 구분 |
| answerability | 판정값, 기준일 주입 여부 | 답변 차단 위치 |
| 답변 | answer_type, chunk 수, 출력 길이 | 고정/생성/빈 응답 구분 |
| 메일 | stage, 반환 bool, 내부 생략 사유 | API 성공과 발송 생략 구분 |

같은 사건을 여러 층에서 기록하더라도 서로 다른 단계명을 사용한다. '오류 발생'이라는 메시지만 반복하면 어떤 단계가 처음 실패했는지 알 수 없다. 원문 확인이 꼭 필요하면 제한된 개발 환경에서 마스킹한 값으로 재현하고, 토큰과 인증 헤더는 출력하지 않는다.

## 부록. 함수 탐색 지도

줄번호는 2026-11-19 작업본 기준의 탐색 보조값이다. 이후 변경 시 함수명을 검색하여 확인한다.

| 파일 | 함수 | 시작 줄 | 책임 |
|---|---|---:|---|
| [app/observability.py](../../app/observability.py) | `configure_logging` | 432 | 애플리케이션 시작 시 UTF-8 출력과 공통 로그 형식을 설정한다. |
| [app/observability.py](../../app/observability.py) | `log_context` | 1310 | 현재 요청의 로그에 공통 추적 식별자를 자동으로 붙인다. |
| [app/observability.py](../../app/observability.py) | `log_failure_diagnostic` | 1821 | 실패 원인과 운영자가 확인할 수정 지점을 여러 줄과 스택으로 남긴다. |
| [app/observability.py](../../app/observability.py) | `collect_llm_usage` | 1482 | 호출 단계별로 수집하고 정상 종료·예외 모두 이전 컨텍스트를 복원한다. |
| [app/observability.py](../../app/observability.py) | `LlmUsageCollection.snapshot` | 1461 | 본문의 호출·분기 계약 참고 |
| [app/observability.py](../../app/observability.py) | `LlmUsageCallbackHandler.on_llm_end` | 1529 | 본문의 호출·분기 계약 참고 |
| [app/observability.py](../../app/observability.py) | `configure_langfuse` | 473 | Settings가 전달한 값으로 Langfuse 4.14.0 클라이언트를 초기화한다. |
| [app/observability.py](../../app/observability.py) | `capture_langfuse_error` | 937 | 잡아서 복구한 오류도 기록한다. 요청 trace가 없으면 독립 오류 관측을 만든다. |
| [app/api.py](../../app/api.py) | `_safe_error_fallback` | 128 | 오류 답변 가드레일까지 실패해도 마지막 고정문구를 보장한다. |
| [app/api.py](../../app/api.py) | `_save_blocked_answer_prefix` | 2116 | 검사 후 전송된 청크 버퍼만 받는다. 차단/미검사 청크는 호출자가 포함하지 않는다. |
| [app/redis_connection.py](../../app/redis_connection.py) | `ResilientRedis._retry` | 32 | 본문의 호출·분기 계약 참고 |

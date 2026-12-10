# 01. 마스터 요청부터 서브에이전트·답변까지 인수인계

기준일: 2026-11-19. 현재 작업 폴더의 실행 코드와 프롬프트를 기준으로 다시 작성했다. 배포 서버나 외부 시스템의 실호출 검증 결과를 의미하지 않는다. 문서에 기재된 기본값은 환경변수·활성 버전·운영 MCP 계약과 구분한다.

## 목차

- [1. 읽는 순서와 담당 범위](#1-읽는-순서와-담당-범위)
- [2. 코드 지도](#2-코드-지도)
- [3. 기동 과정과 재시작이 필요한 변경](#3-기동-과정과-재시작이-필요한-변경)
- [4. 요청 계약](#4-요청-계약)
  - [4.1 헤더와 Body를 혼동하지 않는다](#41-헤더와-body를-혼동하지-않는다)
  - [4.2 직원정보 보강](#42-직원정보-보강)
- [5. 정상 신규 요청 흐름](#5-정상-신규-요청-흐름)
- [6. 이력 선택과 refinement](#6-이력-선택과-refinement)
- [7. 서브에이전트 활성 범위와 프롬프트](#7-서브에이전트-활성-범위와-프롬프트)
- [8. HITL은 새 분류와 다르다](#8-hitl은-새-분류와-다르다)
- [9. 실행과 결과 구조](#9-실행과-결과-구조)
- [10. 가드레일·SSE·저장](#10-가드레일sse저장)
- [11. 추적 헤더 전달](#11-추적-헤더-전달)
- [12. 인수자가 변경할 때의 순서](#12-인수자가-변경할-때의-순서)
- [13. 증상별 시작점](#13-증상별-시작점)
- [14. 인수 검증 체크리스트](#14-인수-검증-체크리스트)
- [15. 프론트 인수용 요청·SSE·재개 상세](#15-프론트-인수용-요청sse재개-상세)
- [16. 데이터가 어느 객체에 남는가](#16-데이터가-어느-객체에-남는가)
- [17. 신규 detail을 연결하는 순서](#17-신규-detail을-연결하는-순서)
- [상세 로그 삽입 가이드 — 기존 설명 복원 및 현행화](#상세-로그-삽입-가이드--기존-설명-복원-및-현행화)
  - [공통 흐름을 관찰하는 로그 가이드](#공통-흐름을-관찰하는-로그-가이드)
  - [이 문서의 기준](#이-문서의-기준)
  - [읽을 순서](#읽을-순서)
  - [요청 준비 단계 — api.py 우선](#요청-준비-단계--apipy-우선)
  - [LLM 단계 완료 직후 결과·시간·토큰 기록 — 적용 완료](#llm-단계-완료-직후-결과시간토큰-기록--적용-완료)
  - [마스터 내부 결과 — API에 없는 값만 해당 함수에서 기록](#마스터-내부-결과--api에-없는-값만-해당-함수에서-기록)
  - [세부시나리오 최종 결과 확인 위치](#세부시나리오-최종-결과-확인-위치)
  - [실제 직원정보 MCP의 결과가 필요할 때만 내부 위치 사용](#실제-직원정보-mcp의-결과가-필요할-때만-내부-위치-사용)
  - [HITL과 action — API 우선, 실제 입력 검증만 내부에서](#hitl과-action--api-우선-실제-입력-검증만-내부에서)
  - [실제 로그 흐름 예시](#실제-로그-흐름-예시)
  - [내부 동작과 프롬프트 참고](#내부-동작과-프롬프트-참고)
  - [문서 적용 체크리스트](#문서-적용-체크리스트)
- [부록. 함수 탐색 지도](#부록-함수-탐색-지도)
- [문서 작성 시 검증 범위](#문서-작성-시-검증-범위)

## 1. 읽는 순서와 담당 범위

이 문서는 공통 입구다. 업무별 실행은 [02 실적·수수료](02_PERFORMANCE_FEE_SCENARIO_TO_ANSWER.md), [03 자격기준](03_QUALIFICATION_SCENARIO_TO_ANSWER.md), [04 RP](04_RP_SCENARIO_TO_ANSWER.md)에서 이어서 읽는다. 장애 조사와 알림은 [05 로깅](05_ERROR_WARNING_CRITICAL_LOGGING.md), [06 오류 메일](06_BUSINESS_EMAIL_ALERT_POLICY.md)에 정리했다.

인수자는 먼저 다음 다섯 책임을 구분해야 한다.

| 계층 | 결정하는 것 | 결정하지 않는 것 |
|---|---|---|
| API | 헤더·사용자 정규화, 직원정보, 가드레일, SSE, 요청 수명주기 | 업무별 문서번호·그리드 집계 |
| refinement | 현재 질문과 허용된 이력의 의미 보존 보정 | 실제 MCP 호출·발급 가능 여부 |
| 마스터 분류 | 담당 에이전트 또는 예외 | 세부 업무 파라미터 전체 |
| 서브에이전트 | detail과 parameters, 복수 요청 matches | 고객 데이터 직접 조회·전송 |
| Python handler / answer | 실제 인자·호출·정제·답변 | 프롬프트 파일만으로 외부 시스템 연결 보장 |

## 2. 코드 지도

| 파일 | 핵심 역할 |
|---|---|
| [api.py](../../app/api.py) | 앱 생성, streaming 요청, graph 호출, token/action 종료 처리 |
| [models.py](../../app/models.py) | StreamingChatRequest, StreamingUser, humanInput |
| [employee_context.py](../../app/employee_context.py) | 사번 기반 직원명 보강 |
| [classifier.py](../../app/classifier.py) | 보정 LLM과 담당 분류 LLM을 분리 |
| [graph.py](../../app/graph.py) | 노드·조건 분기·상태 전달·HITL 재개 |
| [history.py](../../app/history.py) | 사용자/세션/에이전트별 대화 이력 |
| [hitl_store.py](../../app/hitl_store.py) | thread 기반 중단 상태 저장·복원 |
| [subagents/router.py](../../app/subagents/router.py) | manifest 기반 구조화 출력, 날짜 후처리 |
| [mcp/scenarios/registry.py](../../app/mcp/scenarios/registry.py) | detail → 실행/output/answer 함수 연결 |
| [answers.py](../../app/answers.py) | 고정답변·조회·RAG 분기 및 PreparedAnswer |
| [trace_headers.py](../../app/trace_headers.py) | 모델/MCP의 요청별 추적 헤더 |
| [streaming.py](../../app/streaming.py) | SSE 직렬화, 검사할 문장 버퍼 |

## 3. 기동 과정과 재시작이 필요한 변경

`create_app` 경계에서 메일러를 먼저 준비한다. 업무 Settings를 만들고 로깅·모델 HTTP 클라이언트·Langfuse·프롬프트·분류기·이력/HITL 저장소·서브에이전트·MCP·답변·가드레일 객체를 준비한다. lifespan에서 `MasterIntentGraph`를 생성한다. LangGraph checkpointer를 연결하지 않고 일반 Redis 또는 메모리 HITL 저장소를 사용한다.

종료 시 모델 HTTP 클라이언트, history, HITL, MCP, answer, guardrail 리소스를 닫고 Langfuse flush를 수행한다. 현재 종료 코드는 순차 await 구조다. 앞쪽 종료에서 예외가 발생하면 뒤쪽 종료가 반드시 수행된다고 가정하면 안 된다.

프롬프트는 객체 생성 시 로드되어 체인에 들어간다. Markdown만 저장했다고 실행 중인 워커에 반영되지 않는다. 프롬프트·manifest·고정답변·환경설정 변경 뒤에는 배포 환경의 모든 관련 워커를 재시작하고 활성 버전을 확인한다. 재시작 전후 테스트를 섞으면 수정 효과를 잘못 판단할 수 있다.

## 4. 요청 계약

### 4.1 헤더와 Body를 혼동하지 않는다

`StreamingChatRequest`의 현재 계약에서 session/request/access token은 Body가 아닌 아래 헤더에서 받는다.

| 값 | 입력 위치 | 용도 |
|---|---|---|
| 세션 | X-Genos-Session-Id | 대화 이력 범위 |
| 요청 ID | X-Request-Id | 로그·요청 추적 |
| 요청 access token | X-Genos-Access-Token | 업무 MCP bearerToken 구성 |
| 실제 사번 | Body user.id | 인증 사용자의 조회 범위 |
| 사용자명·부서 | Body user.name/deptcode/deptname | 이름 보강 전 사용자 정보 |
| 질문 | Body question | 내부 속성명은 message |
| 선택 업무 | Body agent_code | 이력 범위와 업무 전환 확인 |
| 중단 상태 | Body thread_id + humanInput | 재개 상태 탐색과 입력 검증 |
| 서비스 범위 | Body endpoint | 요청 프로젝트/저장 namespace 판단 |

`question`은 1~10,000자다. 호환 입력으로 `message`도 허용한다. 선택 식별자는 null·공백을 미지정으로 정규화하고 agent_code는 대문자로 만든다. JSON 문자열/bytes 또는 input envelope 해제는 모델의 `unwrap_input_envelope` 경계를 확인한다. 임의 필드를 Body에 추가해도 `extra=ignore` 때문에 의미 없이 버려질 수 있다.

예시 Body(식별자는 테스트용이며 필수 헤더는 별도 전송):

```json
{
  "question": "이번 달 실적 알려줘",
  "agent_code": "PERFORMANCE_FEE",
  "user": {"id": "TEST001", "name": null, "deptcode": null, "deptname": null}
}
```

실제 사번이 없는 경우 API가 세션 기반 익명 내부 식별자를 만들지만, 이 값을 직원조회용 실제 사번으로 간주하지 않는다. 요청 endpoint와 정규화된 프로젝트 범위를 이력/HITL 추적에서도 함께 확인한다.

### 4.2 직원정보 보강

업무 분류 전에 `enrich_user_context`를 호출한다. 조회 대상은 `user.id`이며 설정 비활성 또는 실제 사번 부재이면 생략한다. `build_employee_lookup_arguments`가 bearerToken과 설정된 사번 키를 만들고 공통 MCP 실행기가 session_id/employee_id도 붙인다.

정상 응답의 이름 필드는 `EMPLOYEE_LOOKUP_NAME_FIELDS`를 기준으로 대소문자 무시하여 찾는다. 최상위·data 객체/배열 및 objId/objVal 구조를 지원한다. 찾은 이름만 user.name에 덮어쓴다. 부서코드·부서명까지 MCP로 보강하는 구현은 아니다. 이름이 없는 정상 응답은 기존 이름을 유지한다.

조회 실패, execution 부재, SUCCESS 아님, 업무코드 1001, error 존재는 업무 진행을 중단시키는 예외다. 이름 캐시는 없으며 해당 HTTP 요청의 request_context에서 사용한다. 고정답변 이름 치환, 실적 답변 접두어, RAG 사용자 문맥으로 이어진다.

## 5. 정상 신규 요청 흐름

```text
HTTP 요청/추적 헤더 설정
→ 식별자·토큰·사용자 정규화
→ 직원정보 선조회
→ INPUT 가드레일
→ graph.start / NEW_CHAT
→ 선택 에이전트의 이력 조회
→ 의미 보정 LLM 1회
→ 담당 분류 LLM 1회
→ 선택 업무와 실제 업무 검증
→ 필요하면 업무 전환 action + HITL 저장
→ 최종 담당의 사용자 이력 저장
→ 서브에이전트 detail/parameters 분류
→ 고정답변 또는 Python MCP handler
→ 결과 정제 / 재검색 / answer prepare
→ OUTPUT 검사 + token·표·action 등 SSE
→ assistant 이력·추적 마무리
→ duration / token_usage / end
```

이 도식은 정상 경로다. 입력 차단, 분류 예외, HITL 대기, 무데이터, 검색 근거 없음은 각각 다른 분기이며 모든 요청이 MCP/최종 LLM까지 도달하지 않는다.

## 6. 이력 선택과 refinement

`graph._load_history`는 frontend_agent_code가 있을 때만 해당 에이전트의 최근 이력을 읽는다. 미선택이면 다른 에이전트의 최근 대화를 대신 사용하지 않는다. `_intent_history`와 classifier의 `_history_item_for_prompt`를 거쳐 실제 대화 본문을 사용하며 추천질문 metadata를 사용자 발화처럼 복원하지 않는다.

`CURRENT_ONLY`와 `HISTORY_ALLOWED`를 구분한다. 보정 LLM 입력에는 한국 현재 시각, 실제 이전 대화, 최근 사용자 지정 월 후보, 현재 질문이 포함된다. `active_month`는 보조 후보일 뿐 의미 판정기가 아니다.

보정 결과의 핵심은 refined_query/status/used_history/inherit_active_period다. COMPLETE가 아니거나 이력 없이 사용했다고 한 경우 원문으로 되돌리고 추가 보정 재시도를 하지 않는다. 확정 보정문의 기간 상속은 실제 이력 내 월 존재 여부 등 코드 검증도 거친다. 최종 담당 분류는 보정문을 받아 실행하며 그 결과가 보정문을 다시 고치지 않는다.

수수료 전환 문제를 위해 이 대화에서 임시 추가했던 특례는 사용자 요청으로 롤백된 상태다. 최신 수수료 대상 복원이 Python에서 강제 보장된다고 문서화하지 않는다. 분류가 틀리면 반드시 원문·보정문·선택 detail을 나누어 조사한다.

## 7. 서브에이전트 활성 범위와 프롬프트

현재 [registry.yaml](../../prompts/subagents/registry.yaml)에서 6개 업무(PERFORMANCE_FEE, QUALIFICATION, RP, FEE_POLICY, PRODUCT_GUIDE, TABLET)가 모두 enabled=true다. FEE_POLICY·PRODUCT_GUIDE·TABLET 상세는 [07](07_FEE_POLICY_SCENARIO_TO_ANSWER.md)·[08](08_PRODUCT_GUIDE_SCENARIO_TO_ANSWER.md)·[09](09_TABLET_SCENARIO_TO_ANSWER.md)을 본다. 마스터 분류 가능과 업무 실행 가능은 다른 상태다.

`SubagentPromptLoader`는 에이전트 active.yaml → 버전 manifest → prompt_files 순서로 읽는다. 선언하지 않은 버전 디렉터리의 Markdown도 정렬하여 뒤에 결합한다. 따라서 실험용 Markdown을 같은 디렉터리에 남기면 의도치 않게 프롬프트에 들어갈 수 있다.

`ScenarioSubagent`는 manifest에서 Pydantic 구조화 출력 스키마를 만든다. system은 결합된 프롬프트, human은 today·query·업무별 보강 정보다. QUALIFICATION은 서버 계산 검색 유형을, RP는 주소 추출용 original_query를 추가한다. 일반 RP 문서 분류는 보정 질문을 사용하고 원문 전용 규칙은 아파트 주소 추출에 적용된다.

LLM 원선택 뒤 후처리에서는 중복 detail 제거, detail 기준 부모 scenario 정정, 선언된 required_match_rules, parameters 정규화가 수행된다. QUALIFICATION 일반 신규/미성년만 출생 정보 기반 보정이 추가된다. 단일 명시 월은 closing_year_month에 반영하며 일자 지정이나 복수 기간은 별도 규칙을 따른다.

## 8. HITL은 새 분류와 다르다

`humanInput`에 실제 항목이 있으면 재개 요청이다. thread_id가 있다는 사실만으로 재개하지 않는다. 입력은 code와 input이며 같은 code에 order가 있는 입력을 여러 개 보낼 수 있다. 단일값/순서형 혼합은 거부한다.

| 내부 유형 | 재개 노드 | 의미 |
|---|---|---|
| AGENT_CODE_MISMATCH | _validate_agent_code_mismatch | 선택한 업무와 분류 업무의 전환 확인 |
| MCP_PARAMETER_REQUIRED | _validate_mcp_parameter_input | 주소구분·다음 페이지 등 action 입력 |

`resume`는 서비스 범위 thread 상태를 조회하고 expected_employee_id를 검증한다. 세션이 바뀌어도 같은 사용자의 재개가 가능하며 현재 세션을 이후 저장에 사용한다. 저장된 최초 토큰을 복원하지 않고 현재 요청의 request_context를 다시 넣는다.

HITL은 모든 단계를 처음부터 재실행하지 않는다. 따라서 action 재개 시 `ScenarioSubagent.classify`나 출생 분류 함수의 로그가 없을 수 있다. 승인 후 어느 노드로 갔는지는 `_route_entry`와 해당 검증 노드의 다음 분기를 확인한다.

RP 주소 재입력은 별도 사례다. `await_message_input` 문맥을 유지하고 다음 일반 채팅을 다시 분류·추출한다. 주소 텍스트를 humanInput으로 그대로 저장하는 방식과 구분한다.

## 9. 실행과 결과 구조

고정답변 등록 여부를 먼저 확인한다. 고정 detail이면 MCP 없이 사용자 문장을 만든다. 그 외에는 `SCENARIO_HANDLER_REGISTRY`에서 handler를 가져온다.

`ScenarioMcpHandlerContext.call`은 한 호출, `paginate`는 자동 연속 페이지, `call_many`는 복수 호출, `combine_results`는 최종 집계를 담당한다. `workflow_results`는 호출 원장이고 terminal은 답변에 쓸 결과다. 모든 원장 항목을 최종 데이터로 중복 합치지 않는다. 완료 함수는 원장에 기록된 terminal 객체와의 일치도 검증한다.

MCP client는 모든 arguments에 session_id·employee_id를 넣는다. HTTP 추적 헤더와 업무 arguments는 별개다. 1001은 succeeded=true/NO_DATA로 정규화하며 장애 ERROR와 다르게 처리한다. result 실패를 Python 예외가 없다는 이유로 정상으로 취급하지 않는다.

`AnswerPromptBundle.system_for`가 공통 rag/system.md와 detail별 지침을 합친다. 질문 보정 프롬프트·서브 분류 프롬프트·최종 답변 프롬프트는 별개다. 답변 말투를 바꾸려고 분류 프롬프트를 수정하지 않는다.

## 10. 가드레일·SSE·저장

INPUT 검사는 허용/차단을 판단한다. 허용 시 업무 처리는 사용자 원문을 유지한다. OUTPUT은 고정문·action 안내·최종 답변 경계에서 처리한다. RAG guard_each_chunk는 실제 토큰 하나마다 호출하는 것이 아니라 문장/줄 단위 버퍼를 거친다. 기본 버퍼 상한은 500자다.

부분 출력 뒤 차단되거나 스트림이 실패하면 이미 전달된 token을 네트워크에서 회수할 수 없다. 사용자에게 보낸 부분과 최종 이력 저장의 일치 여부를 점검한다. renderables 전체가 텍스트와 동일한 외부 검사 경로를 거친다고 가정하지 않는다.

대표 이벤트는 request_id, session_id, thread_id, token, action, duration, token_usage, end다. 표·출처·추천질문의 구체적 봉투는 api.py와 streaming.py를 기준으로 맞춘다. end는 응답 완료 표식이며 업무 조회 성공을 독립적으로 보증하지 않는다.

이력 저장은 에이전트별 본문과 metadata를 관리한다. HITL은 실행 재개에 필요한 최소 상태를 저장한다. access_token을 이력/HITL에 넣지 않는다. Redis 저장 자체에 외부 가드레일을 다시 호출하는 구조는 아니다.

## 11. 추적 헤더 전달

허용 헤더는 traceparent, tracestate, baggage 세 개다. ASGI 요청 헤더에서 수집하고 ContextVar로 요청 범위를 격리한다. traceparent 중복은 첫 값, 나머지는 쉼표 결합이다. 값의 W3C 형식 전체를 검증하는 모듈은 아니다.

모델 HTTP 클라이언트는 설정된 scheme/host/port가 같은 목적지에만 현재 헤더를 붙인다. 다른 목적지에는 제거한다. MCP client도 current_trace_headers를 사용한다. 오류 메일 HTTP 요청에는 이 헤더를 붙이지 않는다. 세 값이 Body 필드에만 있으면 이 미들웨어로 수집되지 않는다.

## 12. 인수자가 변경할 때의 순서

1. 사용자 문구 문제인지 분류 문제인지 실행 데이터 문제인지 구분한다.
2. 활성 registry·버전·실제 배포 파일을 확인한다.
3. 원문 → refined_query → master agent → subagent 원선택 → 후처리 detail → MCP tool/arguments → output → answer 순으로 최초 차이를 찾는다.
4. 최초 차이가 난 책임 계층만 수정한다. 예외 분류 오동작을 최종 답변 문구로 감추지 않는다.
5. 일반 질문, 후속 질문, 날짜만 입력, 주제 전환, action 재개를 함께 검증한다.
6. 변경 파일과 배포 워커 재시작을 기록한다. mock 통과와 실제 LLM 품질 확인은 별도 기록한다.

## 13. 증상별 시작점

| 증상 | 먼저 확인 | 흔한 오해 |
|---|---|---|
| 이전 질문이 안 이어짐 | agent_code·이력 개수·보정 모드 | thread만 있으면 모든 이력을 쓴다는 가정 |
| 옛 대상이 복원됨 | 원문/보정문·최근 사용자 순서 | 최종 handler에서 분류를 고칠 수 있다는 가정 |
| 직원조회가 먼저 실패 | 실제 user.id·도구 계약·1001 | 이름 없는 성공과 조회 실패를 동일시 |
| subagent 로그가 없음 | HITL entry_stage·가드레일·마스터 예외 | 함수가 반드시 매 요청 호출된다는 가정 |
| 수정한 프롬프트 미반영 | 활성 버전·재시작·모든 워커 | 파일 저장만으로 체인이 갱신된다는 가정 |
| 헤더 전달 안 됨 | 원 요청 HTTP 헤더·ContextVar·모델 목적지 | Body/메일 헤더와 혼동 |
| 응답이 고정문 | detail 고정 등록·NO_DATA·answerability | 고정문이면 모두 같은 실패라는 가정 |

## 14. 인수 검증 체크리스트

- 최초 질문/같은 에이전트 후속 질문/에이전트 미선택을 각각 실행한다.
- 업무 전환 승인·거절·만료 상태·다른 사번 재개를 확인한다.
- 직원명 있음/없음/1001/설정 비활성 경로를 확인한다.
- 조회 SUCCESS/NO_DATA/ERROR와 RAG 근거 없음 경로를 분리한다.
- OUTPUT 차단 전후, 스트림 중단, 이력 저장 실패를 검증한다.
- 모델/MCP 추적 헤더가 요청 사이에 섞이지 않는지 테스트한다.
- 설정의 LLM/MCP 재시도와 Redis 연결 복구를 구분한다. 기본 LLM/MCP retry=0이어도 Redis는 자체 제한 재시도가 있다.

관련 자동 테스트는 tests의 refinement, hitl, trace_headers, employee_context, streaming 관련 파일을 확인한다. 단위 테스트는 외부 운영 시스템의 계약과 실제 모델 선택을 보증하지 않는다.

## 15. 프론트 인수용 요청·SSE·재개 상세

현재 채팅 진입점은 POST /chat이다. /health는 상태 확인, /tester는 개발 확인 화면이다. Body만 복사해 보내지 말고 실제 필수 식별자·토큰 헤더를 같이 전달한다. 헤더 누락은 업무 분류 전 검증에서 끝날 수 있다.

외부 SSE는 네이티브 `event: token` 행이 아니라 다음 봉투다.

```text
data: {"event":"token","data":"답변 일부"}

```

즉, data 한 줄의 JSON 안 event를 보고 분기한다. action은 단일 객체이며 입력이 여러 개일 때 inputs 배열을 가진다. action의 code와 입력 필드의 inputCode를 구분한다. humanInput에는 입력용 code/input/order를 되돌려 보낸다. 내부 interrupt.context 전체를 프론트로 보내지 않는다.

주소구분 선택 후 요청 예시는 다음과 같다. thread_id는 받은 값을 그대로 쓰며 question도 요청 모델상 필요하다.

```json
{
  "question": "신주소",
  "thread_id": "받은-thread-id",
  "agent_code": "RP",
  "humanInput": [{"code": "SELECT_ADDRESS_TYPE", "input": "new"}],
  "user": {"id": "TEST001"}
}
```

실제 재개 결정에는 humanInput뿐 아니라 해당 사용자의 상태가 존재하는지도 사용한다. API는 상태가 맞지 않는 humanInput을 새 질문으로 전환하고 새 thread를 만들 수 있다. graph.resume를 직접 호출했을 때의 HitlStateNotFoundError와 API의 사전 전환을 구분한다.

일반 주소 재입력은 더 특별하다. INPUT_ADDRESS의 최신 pending 포인터를 사번·세션·서비스로 조회하고, 유효하면 예전 HITL/포인터를 지우고 새 thread의 일반 질문으로 처리한다. 이때 오래된 humanInput이 같이 왔어도 주소 일반입력 흐름을 우선한다. 기존 address_type만 request_context로 넘겨 새 subagent 결과의 아파트 match에 결합한다.

## 16. 데이터가 어느 객체에 남는가

| 객체 | 보관하는 의미 | 다음 소비자 |
|---|---|---|
| request_context | 이번 요청 토큰·서비스·사용자·RP pending | 직원조회·handler·답변 |
| MasterState.message | 현재 질문 원문 | 보정, RP 원문 추출 |
| classification.refined_query | 의미 보정 결과 | subagent와 이후 조회 |
| subagent.matches | detail별 parameters | 실행 반복·다중 답변 |
| McpExecutionResult | 성공/무데이터/오류, 실제 결과, workflow 정보 | output와 answers |
| ScenarioMcpOutput | 정제 data, answer/renderables, metadata | 답변 서비스 |
| ScenarioRagOutput | 문자열/async stream, 출처, 표, metadata | PreparedAnswer |
| PreparedAnswer | 최종 tokens와 검사 정책 | API의 SSE 소비 |
| Redis 이력 | 사용자/assistant 발화와 허용 metadata | 다음 질문의 문맥 |
| HITL graph_state | 재개에 필요한 최소 실행 상태 | 검증 노드부터 재시작 |

`raw_result`, `formatted_result`, `llm_markdown`, `renderables`는 같은 데이터의 별칭이 아니다. raw는 외부 계약, formatted는 시나리오 정제 결과, llm_markdown은 모델용 근거, renderables는 화면 표시다. 어느 단계에서 숫자나 문구가 바뀌었는지 이 순서대로 비교한다.

## 17. 신규 detail을 연결하는 순서

1. 업무가 기존 agent 책임인지 결정한다. 마스터 분류 추가가 필요한지 별도로 판단한다.
2. manifest에 scenario/detail/parameter 정의와 필요한 기본값을 등록한다.
3. 분류 지침에 포함·제외 경계와 가까운 반례를 함께 적는다.
4. 고정 안내이면 fixed_responses에 등록한다. 실행형이면 Python registry에 handler/output/answer를 연결한다.
5. 도구 arguments, response envelope, 실패/1001, pagination 종료 조건을 구현한다.
6. output은 데이터형과 표시형을 구분하고 답변 handler 계약에 맞춰 반환한다.
7. RAG이면 문서 매핑·점수·answerability·답변 지침을 함께 등록한다.
8. 추천질문과 action은 분류와 독립적으로 외부 계약을 확인한다.
9. schema 로딩, handler mock, 정상/오류/무데이터, 실제 LLM 분류 순으로 검증한다.
10. 서버를 재시작하고 배포본의 활성 버전을 확인한다.

manifest의 문자열 파라미터는 `_normalize_parameters`에서 null이 빈 문자열로 정규화될 수 있다. string_list는 공백/중복을 제거하고 기본값을 적용한다. downstream에서 항상 None일 것이라고 비교하지 않는다.

## 상세 로그 삽입 가이드 — 기존 설명 복원 및 현행화

이 절은 기존 문서의 단계별 삽입 위치와 코드 예시를 복원한 실무 가이드다. **문서용 적용 예시이며 이번 작업에서 실행 코드에 로그를 추가한 것은 아니다.** 각 블록의 파일·함수·삽입 전후를 함께 읽고 기존 return/raise와 업무 인자를 유지한다. 코드의 실제 함수명을 기준으로 찾고 이전 줄번호를 고정 위치로 사용하지 않는다.

`[MASTER]`, `[SUBAGENT]`, `[MCP]`, `[ANSWER]` 또는 `FLOW` 접두어는 현재 compact INFO 필터의 `========` 숨김 대상이 아니다. 같은 의미의 기존 logger가 있으면 교체하고 중복 출력하지 않는다. 원문·토큰·고객정보를 로그에 무조건 추가하지 말고 길이·건수·상태·필요한 안전한 업무값으로 확인한다. `%s`는 dict/날짜/None에도 사용할 수 있고 `%d`는 정수, `%.3f`는 숫자 시간에 사용한다.

### 공통 흐름을 관찰하는 로그 가이드

이하 내용은 위 동작을 관찰하기 위한 보조 자료다. 마스터 두 LLM 단계의 결과·토큰 통합 로그는 적용 완료 상태다. 서브 분류의 콜백 토큰 계측도 기존에 존재하지만, **서브 분류 후처리 완료 로그에 토큰을 합쳐 출력하는 수집 범위는 아직 추가하지 않았다.** 문서 확장이 해당 코드까지 변경했다는 뜻은 아니다.

### 이 문서의 기준

각 처리 결과를 확인할 수 있게 된 시점에 기록한다. API를 거쳐 돌아온 최종 결과를 과거 단계의 실시간 완료 로그처럼 표시하지 않는다.

| 정보 | 우선 기록 위치 | 이유 |
|---|---|---|
| 요청·HITL 선조회·컨텍스트 | api.py | 필요한 변수가 이미 있음 |
| 직원정보 보강 후 사용자 | api.py | 함수 반환값이 있음 |
| 실제 직원정보 MCP 성공·업무코드 | employee_context.py | API에는 원본 실행 결과가 반환되지 않음 |
| INPUT 판정·시간 | api.py | 호출 앞뒤에서 측정 가능 |
| 보정용 이력·보정 모드 | graph.py | API 최종 이력은 답변용 이력이라 서로 다름 |
| 보정 원본 결과·후처리 결과 | classifier.py | 해당 함수의 지역변수 |
| 보정·분류 결과와 LLM 시간·입출력 토큰 | classifier.py의 단계 완료 로그 | 콜백에서 수집한 값을 후처리 완료 후 함께 기록 |
| 최종 마스터 분류·선택 비교 | graph.py | 서브에이전트 실행 전 시점에 확인 |
| 실제 프론트 action 결과 | api.py | 그래프 반환값으로 확인 가능 |

로그 이름은 순번 대신 `[MASTER] 질문 보정 결과`, `[MASTER] 전환 판단`처럼 표시한다. 서브에이전트 내부 로그는 나중에 `[SUBAGENT]`로 구분한다. 공통 요청 준비를 별도로 `[API]`라고 나누지 않아도 된다.

#### 기존 관측 기능은 유지

trace_sink에는 logger를 추가하지 않는다. 기존 수집 기능은 그대로 둔다.

```python
# api.py: 기존 함수 그대로 유지
def trace_sink(payload: dict[str, Any]) -> None:
    _collect_stage_detail(stage_timings, payload)
```

기존 graph_task 생성과 await도 그대로 둔다. 그래프 전체 소요시간을 측정하는 try/finally나 종료 후 LLM 행을 순번으로 반복 출력하는 예시는 이 문서에서 제외했다.

#### 로그에 파일명·줄 번호 표시

가능하다. 현재 공통 `_LOG_FORMAT`에는 이미 `호출코드=%(module)s.%(funcName)s:%(lineno)d`가 있다. logger를 호출한 모듈·함수·줄 번호를 자동으로 표시한다.

파일 확장자까지 명확히 보고 싶다면 [observability.py](../../app/observability.py) 약 34행의 `_LOG_FORMAT`에서 해당 부분을 다음처럼 설정하는 방법이 있다. **설정 예시이며 지금 적용한 변경은 아니다.**

```python
_LOG_FORMAT = (
    "%(asctime)s %(levelname)s %(message)s | "
    "추적정보=request_id=%(request_id)s, session_id=%(session_id)s, "
    "thread_id=%(thread_id)s, user_id=%(user_id)s | "
    "호출코드=%(filename)s:%(lineno)d | 함수=%(funcName)s"
)
```

| 표기 | 의미 |
|---|---|
| `%(filename)s` | api.py 등 파일명 |
| `%(pathname)s` | 파일의 전체 경로가 필요할 때 사용 |
| `%(lineno)d` | logger 호출 지점의 줄 번호 |
| `%(funcName)s` | logger를 호출한 함수 |

기존 포맷터는 ` | `를 줄바꿈 목록으로 바꿀 수 있다. 파일·줄 정보는 그래도 표시된다. 이것은 **로그를 기록한 위치**이며 오류 발생 줄이나 실제 LLM 요청 위치를 자동으로 의미하지 않는다. 공통 LLM 콜백의 로그는 observability.py 위치가 나오므로 `단계=master.query_refinement` 등도 함께 본다. 직접 만든 로그 래퍼를 거치면 래퍼 위치가 나올 수 있으며 필요할 때 그 래퍼의 logger 호출에 stacklevel을 설정한다. 본 문서 예시는 직접 호출이므로 기본값을 사용한다.

#### 적용 전 공통 확인

- 기존 logger를 재사용한다. 새 로거를 만들지 않는다.
- INFO 레벨이 허용돼야 한다. `========`로 시작하는 INFO는 현재 필터에서 숨길 수 있으므로 새 로그에는 사용하지 않는다.
- 이전에 제안한 api.py 경로만 허용하는 필터를 직접 적용했다면 제거하거나 허용 범위를 조정해야 한다. 그렇지 않으면 이 문서의 내부 함수 로그가 차단된다. 현재 로컬 코드에 그 필터가 있다고 가정하지 않는다.
- 토큰·본문 마스킹 및 객체 요약은 별도 설정이다. logger.info를 추가하는 것만으로 비식별화가 해제되지는 않는다.
- 동일 의미의 기존 logger가 있다면 새 호출을 덧붙이기보다 메시지를 교체하는 편이 중복을 줄인다. 오류 관측 함수 전체를 삭제하지 않는다.
- api.py는 이미 perf_counter를 사용한다. 다른 파일에서 아래 시간 예시를 적용할 때 import가 없으면 추가한다.

```python
from time import perf_counter
```

### 읽을 순서

```text
요청 접수 → 필수 헤더 → 요청 범위 → HITL 선조회·재개 판단
→ 컨텍스트 → 직원정보 처리 → INPUT 검사
→ 보정용 이력 → 보정 모드
→ 보정 LLM 토큰 수집 → 보정 후처리 → 질문 보정 완료 로그(결과·시간·토큰)
→ 분류 LLM 토큰 수집 → 결과 객체 구성 → 마스터 분류 완료 로그(결과·시간·토큰) → 그래프 최종 분류
→ 선택 비교
   승인 필요: HITL 저장 → API action 확인
   진행 가능: 답변용 이력·질문 저장 → 서브에이전트 전달
→ 서브 분류 LLM → 공통 후처리 → 그래프 상태 결합 → 세부시나리오 확정
→ 고정답변 / MCP 실행 분기
```

정상 HITL 재개는 기존 분류를 복원하므로 신규 보정·마스터 LLM 단계를 다시 거치지 않는다. 실제 경로에 없는 로그가 안 나오는 것은 정상이다.

### 요청 준비 단계 — api.py 우선

#### 요청 모델 검증 완료

**삽입 파일: `app/api.py` / 위치:** stream_chat docstring 다음, trace_started_at 설정 전.

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] 요청 모델 검증 완료\n"
    f"질문: {body.message!r}\n"
    f"프론트 에이전트: {body.agent_code}\n"
    f"요청 thread_id: {body.thread_id}\n"
    f"endpoint: {body.endpoint}\n"
    f"humanInput: {body.human_input}\n"
    f"추가 입력 존재: {body.is_hitl_continuation}",
)
```

외부 question은 내부 body.message다. 모델에서 공백·빈 값·에이전트 대문자 변환 등을 처리한 이후다. HTTP 원시 JSON 출력은 아니다.

is_hitl_continuation은 humanInput 목록이 존재하는지만 뜻한다. 최종 재개 판정은 아래 실행 방식 로그에서 확인한다. 이 출력이 없다면 라우트 도달 여부와 API의 request_validation_error_handler(약 402행)를 확인한다.

#### 필수 헤더 확인

**삽입 파일: `app/api.py` / 위치:** if not access_token 오류 처리까지 끝난 뒤, AUTHORIZATION_VALIDATED checkpoint 전.

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] 필수 헤더 확인\n"
    f"요청 ID: {request_id}\n"
    f"세션 ID: {session_id}\n"
    f"Access Token 존재: {bool(access_token)}",
)
```

X-Request-Id와 X-Genos-Session-Id가 없으면 HTTP 400, X-Genos-Access-Token이 없으면 HTTP 401이다. 여기서는 존재 여부를 확인하며 별도 인증 서버로 토큰 유효성을 조회하지 않는다. 토큰 원문은 출력하지 않는다.

#### 요청 범위 확정

**삽입 파일: `app/api.py` / 위치:** employee_id = _resolve_employee_id(body.user, session_id) 바로 다음.

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] 요청 범위\n"
    f"요청 ID: {request_id}\n"
    f"thread_id: {thread_id}\n"
    f"endpoint: {normalized_endpoint}\n"
    f"프론트 에이전트: {normalized_agent}\n"
    f"사용자 식별자: {employee_id}",
)
```

thread가 없으면 UUID, endpoint가 없으면 설정 프로젝트 코드다. 마스터 등록 목록에 없는 에이전트 코드는 미선택 처리한다. 사번이 없으면 세션 기반 익명 식별자를 사용한다. thread는 뒤의 HITL 처리에서 바뀔 수 있다.

#### HITL 조회 결과 — 모두 api.py에서 확인

이전 두 필드 예시는 Redis 키와 원문 존재 여부만 확인했다. 이제 **API가 받은 상태**로 조회 thread·포인터 사용·HITL 유형·action·사번/세션 일치까지 확인한다. Redis 키를 재구성하거나 다시 GET하지 않는다.

**삽입 파일: `app/api.py` / 정확한 위치:** RP 대기 포인터 처리 분기가 끝난 뒤, 아래 기존 문장 바로 위.

```python
# 삽입 파일: app/api.py
hitl_state_matches_request = (
    # 기존 조건 유지
)
```

위는 검색용 문맥 예시다. 기존 할당을 바꾸는 것이 아니라 바로 앞에 다음 logger.info를 넣는다.

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] HITL 조회 결과\n"
    f"요청 ID: {request_id}\n"
    f"요청 thread_id: {body.thread_id}\n"
    f"조회 대상 thread_id: {pending_thread_id}\n"
    f"RP 포인터 조회 사용: {pointer_lookup_used}\n"
    f"조회 상태 존재: {pending_entry is not None}\n"
    f"HITL 유형: {pending_entry.hitl_type if pending_entry is not None else None}\n"
    f"사번 일치: {pending_entry.graph_state.get('employee_id') == employee_id if pending_entry is not None else False}\n"
    f"세션 일치: {pending_entry.graph_state.get('session_id') == session_id if pending_entry is not None else False}\n"
    f"RP 주소 일반입력 전환: {rp_apartment_pending}",
)
if pending_entry is not None:
    logger.info(
        f"[MASTER] 저장된 action: "
        f"{pending_entry.interrupt.get('action_code') if isinstance(pending_entry.interrupt, dict) else None}",
    )
```

| 주의점 | 설명 |
|---|---|
| 조회 결과와 현재 상태 | pending_entry는 받아 둔 객체다. 현재 Redis 잔존 여부가 아니다. |
| RP 일반입력 | 이전 HITL을 삭제했어도 pending_entry에는 조회 결과가 남을 수 있다. |
| 상태 없음 | None은 정상적인 조회 결과일 수 있다. |
| 통신 오류 | 예외가 나면 이 logger.info까지 도달하지 못할 수 있다. |
| RP 포인터 | 조회했다고 질문을 RP로 분류한 것은 아니다. 아직 마스터 분류 전이다. |
| 키 | pending_thread_id는 Redis 전체 키 문자열이 아니다. |

#### 최종 신규·재개 판단

**삽입 파일: `app/api.py` / 위치:** if body.is_hitl_continuation and not is_hitl_resume 전체 분기 완료 후, request_context = { 바로 위.

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] 실행 방식 확정\n"
    f"요청 ID: {request_id}\n"
    f"humanInput 존재: {body.is_hitl_continuation}\n"
    f"저장 상태 사번·세션 일치: {hitl_state_matches_request}\n"
    f"HITL 재개: {is_hitl_resume}\n"
    f"RP 주소 일반입력: {rp_apartment_pending}\n"
    f"최종 thread_id: {thread_id}",
)
```

| 조건 | 처리 |
|---|---|
| 추가 입력 + 상태 범위 일치 + RP 일반입력 아님 | 정상 resume |
| 추가 입력이 있으나 상태 없음·범위 불일치 | 새 thread의 신규 질문 |
| RP 주소 일반입력 전환 | 주소 구분 보존 후 신규 질문 |
| 추가 입력 없음 | 신규 질문 |

실제 resume 직전에 상태가 소실되면 신규 실행으로 바뀔 수 있다. 실행 경로 설명 절의 복구 경로를 참고한다.

#### 요청 컨텍스트 — 직원정보 조회 전

**삽입 파일: `app/api.py` / 정확한 위치:** request_context를 만들고 다음 기존 if문을 수행한 뒤, employee_lookup_started_at = perf_counter() 전.

```python
# 삽입 파일: app/api.py
if rp_apartment_pending is not None:
    request_context["rp_apartment_pending"] = rp_apartment_pending

# 아래 logger.info를 이 위치에 넣는다.
```

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] 요청 컨텍스트\n"
    f"요청 ID: {request_id}\n"
    f"endpoint: {request_context.get('endpoint')}\n"
    f"조직 구분: {request_context.get('recruitment_org_type_code')}\n"
    f"RP 주소 대기정보: {request_context.get('rp_apartment_pending')}\n"
    f"사용자 ID: {request_context['user'].get('id')}\n"
    f"부서코드: {request_context['user'].get('deptcode')}\n"
    f"부서명: {request_context['user'].get('deptname')}",
)
```

request_context에는 토큰이 있으므로 전체를 출력하지 않는다. 조직 구분은 S+6자리→11, K+7자리→12, U+6자리→13이다. 다른 형식은 None이며 여기서 예외로 처리하지 않는다.

#### 직원정보 처리 후 사용자 정보

**삽입 파일: `app/api.py` / 위치:** request_context['user'] = await enrich_user_context(...) 호출 완료 후, EMPLOYEE_CONTEXT_LOOKUP_COMPLETED checkpoint 전.

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] 직원정보 처리 후 컨텍스트\n"
    f"요청 ID: {request_id}\n"
    f"조회 기능 활성: {settings.employee_lookup_enabled}\n"
    f"요청 사번 존재: {bool(body.user is not None and body.user.id)}\n"
    f"사용자 ID: {request_context['user'].get('id')}\n"
    f"이름: {request_context['user'].get('name')}\n"
    f"부서코드: {request_context['user'].get('deptcode')}\n"
    f"부서명: {request_context['user'].get('deptname')}\n"
    f"처리시간(초): {perf_counter() - employee_lookup_started_at:.3f}",
)
```

기능 비활성·실제 사번 없음이면 조회를 생략한다. 실패해도 사용자 정보를 반환하며 계속한다. **직원정보 처리 후 로그가 출력됐다고 MCP 성공을 확정할 수 없다.** 이름도 Body에 이미 있었을 수 있다.

현재 직원정보 응답으로 보강하는 것은 이름뿐이다. deptcode·deptname은 최초 요청 값을 유지한다. 직원정보 MCP 원본 결과·업무 코드는 API로 반환되지 않으므로 이 예시에서 출력하지 않는다.

#### INPUT 가드레일·재개용 입력

**먼저 시간 측정:** 기존 input_decision = await guardrail_client.process_text(...) 할당만 아래처럼 감싼다. 기존 뒤쪽의 input_blocked·guarded_message·guarded_hitl_value 구성은 유지한다.

```python
# 삽입 파일: app/api.py
input_guardrail_started_at = perf_counter()
try:
    input_decision = await guardrail_client.process_text(
        body.message,
        role="user",
        process_type="INPUT",
        context=stream_guard_context("input.message"),
    )
except Exception as exc:
    logger.info(
        "[MASTER] INPUT 검사 예외 | 오류유형=%s | 소요시간=%.3f초",
        type(exc).__name__, perf_counter() - input_guardrail_started_at,
    )
    raise
else:
    input_guardrail_elapsed_seconds = perf_counter() - input_guardrail_started_at
```

**삽입 파일: `app/api.py` / 위치:** guarded_hitl_value = body.to_hitl_value() if is_hitl_resume else {} 할당이 끝난 다음. 실제 코드는 여러 줄의 타입 명시 할당이다.

```python
# 삽입 파일: app/api.py
logger.info(
    f"\n[MASTER] INPUT 검사·추가 입력 준비\n"
    f"요청 ID: {request_id}\n"
    f"가드레일 활성: {guardrail_client.enabled}\n"
    f"판정: {input_decision.action}\n"
    f"허용: {input_decision.allowed}\n"
    f"소요시간: {input_guardrail_elapsed_seconds:.3f}초\n"
    f"BLOCK 여부: {input_blocked}\n"
    f"원본 질문: {body.message!r}\n"
    f"그래프 전달 질문: {guarded_message!r}\n"
    f"재개용 입력: {guarded_hitl_value}",
)
```

PASS·MASK는 원본 질문으로 진행하고 BLOCK은 그래프를 실행하지 않는다. 검사 오류는 fail-open이면 계속, fail-closed이면 오류 처리한다. humanInput 자체는 별도 재검사하지 않는다. 검사 호출이 예외로 끝나면 INPUT 완료 로그까지 오지 않을 수 있다.


### LLM 단계 완료 직후 결과·시간·토큰 기록 — 적용 완료

질문 보정과 마스터 의도분류는 이제 **파싱·후처리가 끝난 직후** classifier.py의 기존 완료 로그에서 결과와 토큰을 함께 출력한다. API의 그래프 반환을 기다리거나 trace_sink에 로그를 넣을 필요가 없다.

#### 수집과 기록의 흐름

```text
classifier.py: 단계 타이머 시작 → collect_llm_usage() 범위 진입
→ LLM 호출
→ observability.py: on_llm_end에서 usage·LLM 시간 추출 및 수집함 기록
→ 구조화 응답 파싱 → 수집 범위 종료
→ classifier.py: 업무 후처리 → snapshot() → 기존 완료 logger.info
```

| 코드 위치 | 현재 역할 |
|---|---|
| [observability.py](../../app/observability.py) `LlmUsageCollection`, 약 1413행 | run_id별 토큰·시간 보관, 중복 호출 기록 방지, snapshot 합산 |
| 같은 파일 `collect_llm_usage()`, 약 1445행 | ContextVar로 수집 범위 분리, finally에서 이전 범위 복원 |
| 같은 파일 `on_llm_end`, 수집 부분 약 1498행 | 토큰·시간을 수집함에 기록한 뒤 기존 Langfuse 계측 유지 |
| 같은 파일 `on_llm_error`, 수집 부분 약 1527행 | 해당 오류 호출의 빈 토큰 정보와 측정 가능한 시간 기록 |
| [classifier.py](../../app/classifier.py) 약 186행 | 보정 타이머와 수집 범위 시작 |
| 같은 파일 약 253행 | 보정 후처리 이후 snapshot 및 완료 로그 |
| 같은 파일 약 273행 | 마스터 분류 타이머와 수집 범위 시작 |
| 같은 파일 약 324행 | IntentClassification 구성 이후 snapshot 및 완료 로그 |

행 번호는 이후 수정에 따라 달라질 수 있으므로 함수명과 로그 문자열도 함께 검색한다.

#### 수집값의 의미

- `input_tokens`, `output_tokens`, `total_tokens`: 수집 범위에서 콜백으로 보고된 호출의 사용량. 해당 항목이 누락된 호출이 있거나 호출이 없으면 `None`이며, 실제 0은 그대로 0이다.
- `llm_seconds`: 수집된 호출의 콜백 기준 경과시간 합계. 순수 모델 추론 시간만을 뜻하지 않는다.
- 단계소요시간: classifier.py에서 호출 전 시작하여 파싱·후처리 이후까지 측정한 경과시간이다.
- `call_count`: run_id 기준 수집 건수. snapshot에 포함되지만 현재 완료 로그에는 출력하지 않는다.

ContextVar의 수집 범위와 잠금을 사용하여 동시 요청을 분리한다. 공유 콜백의 단일 last_usage 속성을 사용하지 않는다. SDK 내부에서 별도 콜백 없이 재시도한 시도의 토큰까지 알 수 있는 것은 아니며, 서버와 콜백이 실제 제공한 값만 집계한다.

#### 기존 관측과의 관계

기존 `_log_llm_generation()`의 호출 단위 로그, Langfuse generation, emit_developer_trace, API 토큰 합산은 유지되어 있다. 새 단계 완료 로그를 통해 같은 토큰이 콘솔에 다시 보일 수 있지만, 이벤트를 다시 발행하지 않으므로 이 변경으로 요청 합산이 중복되지는 않는다.

`QueryRefinement`와 `IntentClassification` 모델에 토큰 필드를 추가한 것이 아니다. classifier.py의 지역변수 `refinement_usage`, `classification_usage`에서 읽는다. **적용 범위는 마스터의 질문 보정·의도분류 두 단계**이며, 다른 LLM 업무 단계의 후처리 완료 로그는 자동으로 추가되지 않는다.

LLM 응답 후 파싱이 실패하면 콜백 계측은 있어도 정상 단계 완료 로그는 없다. 기존 예외 진단과 raise를 유지하며, 실패를 완료로 기록하지 않는다.

### 마스터 내부 결과 — API에 없는 값만 해당 함수에서 기록

#### 보정용 대화이력

**위치:** [graph.py](../../app/graph.py) `_load_history()` 약 399행.

미선택 반환 전에:

```python
logger.info("[MASTER] 보정용 이력 조회 생략 | 사유=프론트 미선택")
```

기존 get_recent 호출 직전에 시간을 저장하고, 호출과 `_intent_history(history)` 완료 후 결과를 기록한다. 기존 호출을 추가로 한 번 더 실행하지 않는다.

```python
# 기존 history = await ... 바로 위
master_history_started_at = perf_counter()
```

```python
# history = _intent_history(history) 다음
logger.info(
    "[MASTER] 보정용 이력 반환 | 에이전트=%s | 메시지수=%d | 소요시간=%.3f초",
    frontend_code, len(history), perf_counter() - master_history_started_at,
)
```

실제 내용을 볼 필요가 있을 때만 다음 로그를 추가한다. 이력 메시지마다 나오므로 평소에는 개수만 남겨도 된다.

```python
for item in history:
    logger.info(
        "[MASTER] 보정용 이력 | 역할=%s | 내용=%s",
        item.get("role"), item.get("content"),
    )
```

프로젝트·사번·세션·프론트 에이전트 범위다. 저장소가 통신 실패를 빈 이력으로 바꿀 수 있으므로 0개만 보고 원래 기록이 없었다고 단정하지 않는다. 이 위치의 await가 예외면 반환 로그는 없다.

#### 보정 모드

**위치:** graph.py `_classify_intent_with_history()`의 context_mode 할당 다음.

```python
logger.info(
    "[MASTER] 보정 모드 결정 | 모드=%s | 이력수=%d",
    context_mode, len(history),
)
```

HISTORY_ALLOWED는 이력 사용이 허용됐다는 입력 조건이다. 실제 사용 여부 used_history와 구분한다. CURRENT_ONLY도 보정 LLM을 호출한다.

#### 보정 LLM의 원본 결과

**위치:** [classifier.py](../../app/classifier.py) `classify()`에서 `refinement = await self._refinement_chain.ainvoke(...)` 완료 직후, 기존 try 안. 원문 복원·기간 후처리보다 앞이다.

```python
logger.info(
    "[MASTER] 보정 원본 결과 | 상태=%s | 이력사용=%s | 기간계승=%s | 보정질문=%s",
    refinement.status.value,
    refinement.used_history,
    refinement.inherit_active_period,
    refinement.refined_query,
)
```

이 원본 결과 로그는 선택 사항이다. 단계 전체의 시간·토큰은 후처리 이후 기존 완료 로그에서 함께 확인한다. Structured Output 파싱이 실패하면 정상 refinement 객체가 없으므로 이 로그에는 도달하지 않는다. 기존 except의 log_failure_diagnostic와 raise는 유지한다.

#### 보정 후처리 결과 — 기존 로그에 적용 완료

**위치:** classifier.py의 원문 복원·기간 계승 후처리가 모두 끝난 다음, 분류 체인 호출 전. 아래 코드는 이미 적용되어 있으므로 추가로 복사하면 로그가 중복된다.

```python
refinement_tokens = refinement_usage.snapshot()
logger.info(
    "FLOW 질문 보정 완료 | 원본질문(가드레일처리후)=%s | "
    "보정질문(가드레일처리후)=%s | "
    "문맥상태=%s | 이력사용=%s | 입력토큰=%s | 출력토큰=%s | 총토큰=%s | "
    "LLM소요시간=%s초 | 단계소요시간=%.3f초",
    message,
    refinement.refined_query,
    refinement.status.value,
    refinement.used_history,
    refinement_tokens["input_tokens"],
    refinement_tokens["output_tokens"],
    refinement_tokens["total_tokens"],
    refinement_tokens["llm_seconds"],
    perf_counter() - refinement_started,
)
```

COMPLETE가 아니거나 이력이 없는데 used_history=True이면 원문으로 복원한다. 기간 계승 조건이면 최근 사용자 지정 월을 보완한다. 위 로그는 이러한 처리까지 반영한 최종 보정 결과다.

#### 마스터 분류 결과 — 기존 로그에 적용 완료

**위치:** classifier.py에서 structured 응답을 IntentClassification 객체로 변환한 직후. 아래 코드도 이미 적용되어 있다.

```python
classification_tokens = classification_usage.snapshot()
logger.info(
    "FLOW 마스터 분류 완료 | 단계=%s | 분류유형=%s | "
    "에이전트코드=%s | 보정질문(가드레일처리후)=%s | "
    "입력토큰=%s | 출력토큰=%s | 총토큰=%s | LLM소요시간=%s초 | 단계소요시간=%.3f초",
    stage_name,
    result.classification_type.value,
    result.agent_code,
    result.refined_query,
    classification_tokens["input_tokens"],
    classification_tokens["output_tokens"],
    classification_tokens["total_tokens"],
    classification_tokens["llm_seconds"],
    perf_counter() - classification_started,
)
```

이 로그 이후 graph.py에서 CONTEXT_REQUIRED를 EMPTY_QUERY로 변환할 수 있다. 따라서 다음 그래프 최종 분류 로그와 구분한다.

#### 최종 마스터 분류

**위치:** graph.py `_classify_intent_with_history()`에서 CONTEXT_REQUIRED를 EMPTY_QUERY로 바꾸는 블록이 끝난 후, `update = {...}` 바로 위.

```python
logger.info(
    "[MASTER] 최종 의도분류 | 유형=%s | 에이전트=%s | 최종질문=%s",
    result.classification_type.value,
    result.agent_code,
    result.refined_query,
)
```

이 위치는 **서브에이전트 실행 전**이다. API의 그래프 반환 후 출력과 다르다. 분류 결과·시간·토큰은 classifier.py의 완료 로그에서 이미 함께 기록한다. graph.py의 아래 로그는 추가 분류 변환을 확인하는 용도이며 수집함을 직접 전달받지는 않는다. API에서 같은 마스터 완료 로그를 다시 출력하지 않는다.

#### 프론트 선택 비교

**위치:** graph.py `_verify_selection()`에서 frontend_code와 frontend_agent_unselected를 준비한 다음.

```python
logger.info(
    "[MASTER] 전환 판단 | 프론트=%s | 분류=%s | 결과=%s",
    frontend_code,
    classification.agent_code,
    "바로 진행"
    if frontend_code is not None and frontend_code == classification.agent_code
    else "전환 승인 필요",
)
```

현재 미선택도 승인 대기다. 승인 필요이면 HITL 저장 후 해당 그래프 실행을 반환한다. 이 요청에서 서브에이전트 전달 로그가 없는 것이 정상이다.

#### 답변 생성용 과거 대화 조회와 현재 질문 저장

**위치:** graph.py `_persist_user_message()`.

기존 chat_history 조회 바로 위:

```python
answer_history_started_at = perf_counter()
```

`chat_history = _intent_history(chat_history)` 다음:

```python
logger.info(
    "[MASTER] 답변용 이력 반환 | 에이전트=%s | 메시지수=%d | 소요시간=%.3f초",
    classification.agent_code, len(chat_history),
    perf_counter() - answer_history_started_at,
)
```

기존 append_message 호출 직전·직후에 각각:

```python
user_history_save_started_at = perf_counter()
```

```python
logger.info(
    "[MASTER] 사용자 질문 저장 호출 반환 | 에이전트=%s | 소요시간=%.3f초",
    classification.agent_code, perf_counter() - user_history_save_started_at,
)
```

현재 함수는 저장 반환값을 검사하지 않으므로 저장 성공이 아닌 호출 반환으로 표시한다. 보정용 이력과 답변용 이력의 기준 에이전트도 다를 수 있다. 동일 작업을 두 번 수행하는 버그라고 단정하지 않는다.

#### 서브에이전트 전달 직전

**위치:** graph.py `_run_subagent()`에서 기존 `_subagent_router.classify(...)`를 호출하는 try 바로 위.

```python
logger.info(
    "[MASTER] 서브에이전트 전달 | 대상=%s | 전달질문=%s | RP원본별도전달=%s",
    classification.agent_code,
    classification.refined_query,
    classification.agent_code == "RP",
)
```

여기가 마스터 전달 경계다. 서브에이전트 이후의 상세 실행 로그는 별도 문서 범위이며, 이를 마스터 완료로 표시하지 않는다. LLM 종료 공통 로그에서 마스터 외 호출은 다른 stage로 나온다.

### 세부시나리오 최종 결과 확인 위치

**위치:** [graph.py](../../app/graph.py) `_run_subagent()`에서 RP 상태 결합과 기존 실행 완료 로그 이후, `return update` 직전. 아래는 선택적으로 추가할 예시이며 이번에는 실행 코드에 넣지 않았다. 실제 실행에 전달될 모든 matches를 한 로그로 확인한다.

```python
logger.info(
    "[MASTER] 세부시나리오 최종 확정 | 에이전트=%s | 프롬프트버전=%s | 매칭=%s",
    result.agent_code,
    result.prompt_version,
    [
        {
            "시나리오": item.scenario_code,
            "세부시나리오": item.detail_scenario_code,
            "파라미터": item.parameters,
        }
        for item in result.matches
    ],
)
```

기존 포맷터는 중첩 객체를 요약할 수 있다. 실제 표시 정책과 별개로 이 위치에 해당 데이터가 존재한다는 의미다. 원문 노출·마스킹 정책을 이 문서 수정으로 바꾸지는 않는다.

서브 LLM 시간·토큰은 기존 콜백 stage `subagent.<agent_code 소문자>.classification`에서 확인한다. 마스터 classifier.py의 지역 수집값을 서브 결과에 재사용하면 안 된다. 서브 단계 완료 로그에 토큰까지 합치려면 router.py의 해당 호출에도 별도 collect_llm_usage 범위를 적용해야 한다.

### 실제 직원정보 MCP의 결과가 필요할 때만 내부 위치 사용

API의 직원정보 처리 로그는 전체 함수 시간과 사용자 정보다. **실제 MCP succeeded·outcome·business_code가 필요할 때만** [employee_context.py](../../app/employee_context.py)의 `enrich_user_context()`를 사용한다.

기존 executor.execute를 감싸는 try 바로 위:

```python
employee_mcp_started_at = perf_counter()
```

execute 완료 다음, 같은 try 안:

```python
logger.info(
    "[MASTER] 직원정보 MCP 반환 | 성공=%s | 결과=%s | 업무코드=%s | 소요시간=%.3f초",
    getattr(execution, "succeeded", None),
    getattr(execution, "outcome", None),
    getattr(execution, "business_code", None),
    perf_counter() - employee_mcp_started_at,
)
```

기존 except Exception as exc의 시작 부분:

```python
logger.info(
    "[MASTER] 직원정보 MCP 예외 | 오류유형=%s | 소요시간=%.3f초",
    type(exc).__name__, perf_counter() - employee_mcp_started_at,
)
```

기존 오류 기록과 `return enriched`는 유지한다. 직원정보 조회는 fail-open이므로 새 raise를 넣지 않는다. 오류 응답이 정상 반환되면 예외 로그가 아니라 반환 로그의 succeeded·outcome을 확인한다. 조회가 생략되면 이 MCP 로그는 없다.

API 전체 처리 시간과 MCP 호출 시간은 포함 관계다. 두 값을 합산하지 않는다. 전체 함수 시간만 필요하면 API 로그만 유지하고 이 선택 로그는 생략할 수 있다.

### HITL과 action — API 우선, 실제 입력 검증만 내부에서

#### 프론트로 반환할 입력 요구사항

**위치:** api.py의 `result = await graph_task` 다음. 기존 그래프 호출 코드를 감싸거나 재호출하지 않는다.

```python
if isinstance(result.interrupt, dict):
    logger.info(
        "[MASTER] 추가 입력 요청 | 유형=%s | action=%s | 안내=%s",
        result.interrupt.get("type"),
        result.interrupt.get("action_code"),
        result.interrupt.get("message"),
    )
if result.agent_switch_cancelled:
    logger.info("[MASTER] 에이전트 전환 취소")
```

이것은 실제 SSE 전송 성공 확인이 아니라 반환된 요구사항이다. API 입력 로그의 humanInput은 사용자의 응답이고 result.interrupt는 서버가 새로 요구하는 입력이다.

#### 재개 입력 검증

검증 결과 자체가 필요하면 graph.py `_validate_agent_code_mismatch()`의 `decision, errors = validate_switch_agent(...)` 바로 다음에:

```python
logger.info(
    "[MASTER] 전환 입력 검증 | 결정=%s | 오류=%s",
    decision, errors,
)
```

yes는 저장된 분류로 진행, no는 취소, 잘못된 입력은 다시 대기한다. 정상 재개에서는 새 보정·마스터 분류 로그가 나오지 않는다.

#### 상태 소실로 신규 실행하는 경우

api.py의 invoke_graph 안 except HitlStateNotFoundError에서 새 thread를 설정한 뒤:

```python
logger.info(
    "[MASTER] HITL 상태 소실로 신규 처리 | 이전thread=%s | 새thread=%s",
    previous_thread_id, thread_id,
)
```

이 경우에는 신규 보정·분류가 다시 실행된다. 상태 없음과 Redis 통신 장애는 다른 오류다.

### 실제 로그 흐름 예시

```text
[MASTER] 요청 모델 검증 완료
[MASTER] 필수 헤더 확인
[MASTER] 요청 범위
[MASTER] HITL 조회 결과
[MASTER] 실행 방식 확정
[MASTER] 요청 컨텍스트
[MASTER] 직원정보 MCP 반환 | 소요시간=...
[MASTER] 직원정보 처리 후 컨텍스트 | 처리시간=...
[MASTER] INPUT 검사·추가 입력 준비 | 소요시간=...
[MASTER] 보정용 이력 반환
[MASTER] 보정 모드 결정
FLOW 질문 보정 완료 | 보정질문=... | 입력토큰=... | 출력토큰=... | 총토큰=... | LLM소요시간=... | 단계소요시간=...
FLOW 마스터 분류 완료 | 에이전트코드=... | 입력토큰=... | 출력토큰=... | 총토큰=... | LLM소요시간=... | 단계소요시간=...
[MASTER] 최종 의도분류
[MASTER] 전환 판단
```

이후 경로:

| 상황 | 이어지는 로그 |
|---|---|
| 프론트와 일치 | 답변용 이력 → 질문 저장 호출 반환 → 서브에이전트 전달 → 세부 분류·후처리 → 상태 결합 → 실행 분기 |
| 미선택·불일치 | API의 추가 입력 요청 |
| INPUT BLOCK | INPUT 이후 마스터 LLM 로그 없음 |
| 마스터 예외 | 최종 의도분류 이후 전달 로그 없음 |
| 정상 yes 재개 | 보정·분류 없이 검증 → 답변용 이력·저장 → 전달 |
| 상태 소실 복구 | 신규 처리 로그 이후 보정·분류 다시 수행 |

동시 요청은 서로 출력이 섞일 수 있으므로 request_id 추적 필드를 유지한다. 모든 줄이 한 요청의 순서라고 가정하지 않는다. 같은 단계의 기존 logger와 새 예시를 동시에 남기면 중복되므로 출력 호출만 정리한다.

### 내부 동작과 프롬프트 참고

| 항목 | 위치·의미 |
|---|---|
| 요청 모델 | [models.py](../../app/models.py): question은 내부 message, humanInput 존재가 재개 후보 |
| 프롬프트 로딩 | [prompt_loader.py](../../app/prompt_loader.py): 서버 초기화 때 구성 |
| 기본 버전 | [active.yaml](../../prompts/intent-classification/active.yaml), INTENT_PROMPT_VERSION으로 변경 가능 |
| 구성 | [manifest.yaml](../../prompts/intent-classification/v1/manifest.yaml) |
| 보정 프롬프트 | [refinement.md](../../prompts/intent-classification/v1/router/refinement.md) |
| 분류 프롬프트 | [system.md](../../prompts/intent-classification/v1/router/system.md), [agents.md](../../prompts/intent-classification/v1/router/agents.md), 업무 정의 |
| 이력 | 프론트 기준 보정용 이력과 최종 업무 기준 답변용 이력 구분 |
| 기간 | 한국 현재시각은 보정 LLM에 제공, 최근 단일 월 후보는 사용자 발화 기준 |
| HITL | 일반 저장소로 상태를 복원하며 LangGraph Checkpointer를 사용하지 않음 |
| Redis | [redis_connection.py](../../app/redis_connection.py)의 공통 재시도 사용 |

마스터 분류 체인에 frontend_agent_code를 인자로 넣더라도 현재 메시지 템플릿에는 그 값을 출력하는 변수가 없다. 실제 LLM 입력과 인자 딕셔너리 존재를 구분한다. 프론트 코드는 Python 선택 비교에서는 사용된다.

### 문서 적용 체크리스트

- 질문 보정·마스터 분류의 토큰 수집과 완료 로그는 적용되어 있다. 나머지 추가 로그 예시는 필요한 경우 안내 위치에 적용한다.
- API에 있는 값은 API에서 사용하고, 값이 없는 경우만 내부 함수에 기록한다.
- 순번과 그래프 전체 시작·종료 시간 로그를 추가하지 않는다.
- 종료 후 stage_timings를 반복 출력하는 LLM 요약은 추가하지 않는다.
- 보정·분류는 classifier.py의 기존 완료 로그에 결과·시간·토큰을 함께 기록한다. 동일 완료 로그를 추가로 복사하지 않는다.
- trace_sink의 수집, Langfuse 기록, 오류 진단, 기존 raise·return은 유지한다.
- 모델 콜백 완료와 구조화 결과 검증 완료는 다르다. 실패 시 업무 결과 로그가 없을 수 있다.
- MCP·가드레일 시간은 경과시간이며 원격 서버의 순수 처리시간이 아니다. 재시도 대기가 포함될 수 있다.
- 파일·줄 번호는 로그 호출 위치다. 실제 장애 위치는 traceback으로 확인한다.
- INFO 허용 여부, api.py 전용 필터의 잔존 여부, 기존 요약·마스킹 정책을 확인한다.

## 부록. 함수 탐색 지도

줄번호는 2026-11-19 작업본 기준의 탐색 보조값이다. 이후 변경 시 함수명을 검색하여 확인한다.

| 파일 | 함수 | 시작 줄 | 책임 |
|---|---|---:|---|
| [app/api.py](../../app/api.py) | `create_app` | 289 | 설정, 프롬프트, LLM, Redis, 그래프를 조립해 FastAPI 앱을 만든다. |
| [app/api.py](../../app/api.py) | `_resolve_employee_id` | 2236 | Redis 범위에 사용할 사번 또는 세션별 익명 식별자를 반환한다. |
| [app/api.py](../../app/api.py) | `_derive_recruitment_org_type_code` | 2253 | 사원번호 형식으로 유치조직구분코드를 계산한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._route_entry` | 366 | 신규 요청과 Redis HITL 유형에 맞는 시작 Edge를 선택한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._load_history` | 399 | 선택된 에이전트의 이력만 조회한다. 미선택 시 이력을 사용하지 않는다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._classify_intent_with_history` | 443 | 동일 범위 이력으로 먼저 보정한 질문을 최종 분류한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._verify_selection` | 564 | 프론트 선택 코드와 분류 결과를 비교해 전환 확인 여부를 결정한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._validate_agent_code_mismatch` | 658 | 에이전트 코드 불일치 팝업에서 받은 OK 입력을 검증한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._validate_mcp_parameter_input` | 721 | Python action으로 받은 값을 대기 중인 match 파라미터에 반영한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._run_subagent` | 1093 | 마스터가 선택한 에이전트의 시나리오와 파라미터를 분류한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph._call_mcp` | 1402 | 세부 시나리오별 Python handler로 MCP 도구를 호출한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph.start` | 1854 | 새 질문에 대한 stateless 그래프 실행을 시작한다. |
| [app/graph.py](../../app/graph.py) | `MasterIntentGraph.resume` | 1893 | 일반 Redis 상태를 복원해 HITL 검증 Edge부터 새로 실행한다. |
| [app/classifier.py](../../app/classifier.py) | `GenOSIntentClassifier.classify` | 157 | 현재 질문 또는 같은 에이전트 범위 이력을 사용하는 분류를 실행한다. |
| [app/employee_context.py](../../app/employee_context.py) | `enrich_user_context` | 115 | 직원정보를 조회해 ``user.name``을 채운 새 dict를 반환한다. |

## 문서 작성 시 검증 범위

2026-11-19에 handover 파일 수 6개, 문서 내부/상호/소스 링크, 목차 앵커, Python 예시 문법, JSON 예시 문법을 확인했다. 활성 마스터·서브에이전트·답변 프롬프트 로딩과 구조화 스키마 생성, 자격기준 문서의 만 나이/검색 유형 예시는 로컬 함수로 확인했다. 외부 LLM·MCP·Redis 운영 호출과 실제 사용자 분류 품질은 검증하지 않았다.

메일 mock 테스트 전체 및 선택 실행은 완료되지 않아 중단했으며 통과 결과로 기록하지 않는다. 실제 메일은 발송하지 않았다. 함수 탐색 지도와 detail 연결표는 현재 코드에서 대조하여 작성했고, 실행 코드·프롬프트 변경은 이번 문서 작업에 포함하지 않았다.

다음 인수자는 문서를 읽은 뒤 통제된 테스트 환경에서 업무별 검증표를 실행하고, 실제 배포 버전·기준일·입력·선택 detail·결과를 기록해야 한다. 이 문서의 검산용 날짜를 서버의 오늘 날짜 상수로 복사하지 않는다.

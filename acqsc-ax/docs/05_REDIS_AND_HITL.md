# Redis 대화 이력, HITL 상태, 연결 복구

기준: 2026-10-28. 근거: [history.py](../app/history.py), [hitl_store.py](../app/hitl_store.py), [redis_connection.py](../app/redis_connection.py), [graph.py](../app/graph.py).

## 1. 현재 저장 방식

이 프로젝트는 **일반 Redis 명령을 사용하는 자체 저장소**다. RedisJSON·RediSearch가 없어도 사용 가능하다. JSON 문자열을 Redis String 값으로 저장하는 것과 RedisJSON 모듈을 사용하는 것은 다르다.

LangGraph는 실행 순서를 관리하지만 `builder.compile()`에 checkpointer를 연결하지 않는다. `interrupt`라는 내부 상태 필드가 있다고 LangGraph의 `interrupt()`를 쓰는 것도 아니다. 상태를 저장하고 HTTP 요청을 종료한 뒤, 다음 요청에서 복원한 상태로 그래프를 새로 실행한다.

## 2. 세 가지 저장 목적

| 종류 | 목적 | 저장 구조·범위 |
|---|---|---|
| 대화 이력 | 질문 보정·답변 문맥 | project/employee/session/agent별 List |
| 메시지 dedupe | 같은 메시지 중복 저장 방지 | project/employee/session/message ID별 String |
| HITL | 전환 승인·필수 입력·다음 페이지 이어가기 | project/thread별 JSON String |

대화 이력이 남아 있어도 HITL이 만료되면 action을 그대로 재개할 수 없다. HITL이 있다고 전체 대화 이력이 자동 복원되는 것도 아니다.

## 3. 대화 이력 키와 내용

```text
{project}:{history_prefix}:{employee_id}:{session_id}:{AGENT_CODE}
{project}:{history_prefix}:dedupe:{employee_id}:{session_id}:{message_id}
```

각 메시지는 role, content, message_id, project_code, employee_id, agent_code, created_at, metadata를 포함하는 JSON이다. `get_recent()`은 최근 limit개를 읽는다. 마스터는 선택 업무의 이력만 읽으며, 미선택 시 다른 업무를 자동으로 찾아 쓰지 않는다.

사용자 메시지 저장은 graph의 `_persist_user_message()`, 답변 저장은 API의 답변 완료 경로가 담당한다. 저장소가 추가로 외부 가드레일을 호출하지 않는다. 화면에 전달한 답변과 전처리 결과를 저장하는 경로이므로, 가드레일 OFF 상태에서도 저장은 가능하다.

저장은 Lua EVAL 안에서 dedupe 확인, RPUSH, dedupe SET, 이력 EXPIRE를 처리한다. `CHAT_HISTORY_LIMIT`은 조회 개수이며 저장 List의 최대 길이를 의미하지 않는다. 신규 메시지 저장 시 이력 TTL이 다시 시작된다.

## 4. HITL 저장 객체

`RedisHitlStateStore.save()`는 `HitlStateEntry.model_dump_json()`을 저장한다. 주요 형태는 아래와 같다. 실제 graph_state 필드는 대기 유형별로 다르다.

```json
{
  "project_code": "acqsc",
  "thread_id": "<대기 작업 ID>",
  "hitl_type": "AGENT_CODE_MISMATCH",
  "graph_state": {
    "thread_id": "<대기 작업 ID>",
    "message_id": "<메시지 ID>",
    "employee_id": "<사번>",
    "session_id": "<세션>",
    "frontend_agent_code": "RP",
    "classification": {"refined_query": "...", "classification_type": "AGENT", "agent_code": "PERFORMANCE_FEE"}
  },
  "interrupt": {"type": "AGENT_CODE_MISMATCH", "action_code": "SWITCH_AGENT", "message": "...", "fields": [], "context": {}},
  "created_at": "<UTC 시각>",
  "updated_at": "<UTC 시각>"
}
```

키는 `{project}:{hitl_prefix}:{thread_id}`다. 아파트 주소 입력 대기는 같은 사용자·세션에서 대기 thread를 찾기 위한 별도 포인터도 사용한다. 포인터의 사용자·세션 식별값은 해시되며 이것은 Langfuse userId 정책과 다른 부분이다.

## 5. 어디서 어떤 상태를 저장하는가

| 함수 | 책임 |
|---|---|
| `graph._save_hitl_state()` | 재개에 필요한 상태만 골라 저장소 호출 |
| `graph._save_post_answer_hitl_state()` | 페이지 답변 후 NEXT_PAGE 등 후속 대기 저장 |
| `RedisHitlStateStore.save()` | JSON 직렬화·TTL·실제 저장 |
| `RedisHitlStateStore.get()` | GET 후 JSON 검증 및 복원 |
| `graph.resume()` | 사용자·세션 검증, 현재 입력·요청 문맥 주입, 그래프 재실행 |
| `graph._clear_hitl_state()` / store.delete | 완료·거절된 상태 정리 |

`AGENT_CODE_MISMATCH`는 승인 후 사용자 이력 저장·서브 분류로 진행한다. `MCP_PARAMETER_REQUIRED`는 입력값을 검증한 뒤 해당 MCP 처리로 이어진다. 재개는 일반적으로 마스터 보정·의도분류를 다시 실행하지 않는다. 아파트의 일반 question 주소 재입력은 별도 경로이므로 모든 후속 요청을 동일하게 설명하지 않는다.

## 6. 저장하지 않는 것과 남기는 것

access token과 전체 request_context는 HITL에서 복원하지 않는다. 재개 요청의 현재 토큰·직원정보를 사용한다. MCP 원문 전체는 `_hitl_mcp_result()` 등에서 제외한다. 다만 재개·답변 조합에 필요한 가공 결과나 실행 원장은 남을 수 있으므로 ‘MCP 관련 값은 하나도 저장하지 않는다’는 설명은 부정확하다.

아파트 다음 페이지에는 주소, 주소 구분, page_number, next key 등 최소 조건을 남긴다. 조회한 전체 표 원문을 다시 Redis에 넣는 방식은 아니다.

## 7. 없어진 상태와 Redis 장애

| 상황 | 의미·처리 |
|---|---|
| 정상 GET 결과 None | 키가 없거나 만료됨 |
| 사용자·세션 불일치 | 다른 요청의 상태를 재개하지 않음 |
| JSON 복원 실패 | 손상 또는 스키마 불일치, 저장소 오류 |
| 연결/타임아웃 재시도 소진 | HitlStateStoreUnavailableError |

Redis 장애를 ‘신규 요청’으로 무조건 바꾸지 않는다. 실제 상태가 있는데 조회만 실패한 경우 잘못된 업무를 실행할 수 있기 때문이다. API에는 상태 소실·잘못된 humanInput에 대한 신규 요청 fallback 경로가 있지만 연결 장애와 같은 의미는 아니다.

대화 이력 저장소는 다른 실패 정책을 사용한다. 연결 오류를 재시도한 뒤에도 읽기에 실패하면 빈 이력으로 계속하고, 쓰기 실패는 False 및 오류 기록으로 처리하는 경로가 있다. 따라서 이력 장애로 문맥 보정이 약해질 수 있다. 반면 HITL 장애는 이미 대기 중인 업무를 잘못 실행하지 않도록 저장소 오류로 전달한다. 저장된 JSON 자체의 검증 실패는 단순 연결 오류 fallback과 별도로 확인한다.

## 8. 연결 풀과 재시도

history와 HITL은 각각 `create_redis_client()`로 클라이언트를 만든다. 풀은 재사용하며, HITL의 연결 복구가 별도 history 풀의 모든 연결을 미리 복구한다는 보장은 없다.

| 설정 | 코드 기본값 |
|---|---|
| socket_connect_timeout | 5초 |
| socket_timeout | 5초 |
| health_check_interval | 30초 |
| socket_keepalive | true |
| 공통 시도 횟수 | 최초 포함 최대 3회 |
| 추가 시도 간 대기 | 0.2초, 0.5초 |
| redis-py 내부 Retry | 0회, 중복 재시도 방지 |

REDIS_URL의 쿼리 옵션이 있으면 redis-py URL 우선순위가 적용된다. health check는 30초마다 돌아가는 별도 상시 작업이 아니라 일정 시간이 지난 후 다음 명령 시 확인하는 기능이다.

ConnectionError, Redis TimeoutError, ConnectionResetError, BrokenPipeError를 재시도한다. 인증·권한 오류, 잘못된 자료형, 일반 ResponseError, 취소는 재시도로 덮지 않는다. redis-py가 실패 소켓을 정리하고 다음 시도에서 다시 연결한다. 전체 풀을 닫아 다른 요청을 중단시키지 않는다.

## 9. 쓰기 재시도 중복 방지

HITL SET·DEL은 Lua에서 실제 작업과 완료 표식을 함께 처리한다. 표식은 `<대상키>:retry:<작업 UUID>`, TTL 300초이며 숫자 결과만 저장한다. 같은 작업의 재시도는 같은 UUID를 사용한다. 응답만 유실된 뒤 늦게 재시도하여 새 상태를 다시 덮거나 지우는 일을 줄인다.

이력 저장은 기존 message_id dedupe를 사용한다. 첫 저장이 성공하고 응답만 끊겼다면 재시도가 False를 반환할 수 있다. 이는 ‘새로 추가하지 않았다’는 뜻이지 반드시 원래 메시지가 없다는 뜻은 아니다.

현재 구현은 일반 단일 Redis 클라이언트 기준이다. Redis Cluster의 여러 key hash slot이나 failover를 모두 검증한 구현으로 간주하지 않는다. ACL은 EVAL 및 Lua가 사용하는 GET/SET/DEL/EXISTS/RPUSH/EXPIRE, 조회 LRANGE/SCAN, 필요한 key 패턴을 허용해야 한다. 완료 표식의 축출·유실·만료 이후까지 절대적인 중복 방지를 보장하지 않는다.

## 10. TTL과 장애 확인

코드 기본값은 history 3,600초, HITL 3,600초, dedupe 86,400초다. 실제 배포 환경변수는 별도이며 이력 8시간 정책이면 `REDIS_HISTORY_TTL_SECONDS=28800`을 적용한다. 대기 시간이 길다고 무조건 dedupe TTL을 같은 값으로 맞출 필요는 없다.

`connection closed by server`는 흔히 유휴 소켓이 서버나 중간 네트워크에서 닫힌 경우 나타난다. 코드만 보고 서버 원인으로 확정하지 말고 Redis idle timeout, 방화벽/LB, 서버 재시작, 연결 한도와 같은 시간대 로그를 대조한다. 재연결은 연결을 복구하며 TTL로 지워진 데이터까지 복구하지 않는다.

운영 확인은 유휴 시간 이후 조회, 연결 장애 후 재시도, HITL 승인 재개, 완료 후 상태 삭제, TTL 만료를 각각 재현하여 수행한다. 코드에 재시도가 있다는 사실만으로 실제 Redis의 Lua·ACL·장애 복구가 검증된 것은 아니다.

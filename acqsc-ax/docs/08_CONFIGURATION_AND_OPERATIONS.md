# 애플리케이션 설정, 실행, 운영 점검

기준: 2026-10-28. 실제 설정의 우선순위는 [config.py](../app/config.py)와 실행 진입점을 기준으로 한다. 아래 기본값을 운영 서버의 적용값으로 오해하지 않는다.

## 1. 로컬 실행

프로젝트 루트에서 의존성을 설치하고 환경변수를 준비한 뒤 실행한다.

```powershell
python -m pip install -r requirements.txt
python main.py
```

`main.py` 직접 실행의 PORT 기본값은 8080이다. `.env` 파일이 있다는 사실만으로 모든 실행 방식에서 자동 로딩되는 것은 아니다. 현재 Settings는 os.getenv를 읽으므로 실행 환경에서 주입되었는지 확인한다. 운영 비밀값은 Secret 등으로 관리한다.

`/health`로 앱 기동 상태를 확인한다. 이것이 LLM·MCP·Redis·가드레일의 전체 end-to-end 성공 검증을 대신하지는 않는다. `/tester`에서 실제 연계 확인을 수행할 때 테스트 사번과 승인된 데이터만 사용한다.

## 2. 주요 설정

| 환경변수 | 코드 기본값 | 의미 |
|---|---|---|
| PROJECT_CODE | acqsc | Redis 프로젝트 범위 |
| GENOS_URL | 설정 파일의 기본 호스트 | LLM/MCP 게이트웨이 공통 기반 URL |
| GENOS_SERVING_ID / GENOS_MODEL | config.py 참조 | LLM 서비스와 모델 |
| GENOS_BEARER_TOKEN | 없음 | LLM 인증. 미설정 시 분류기 초기화 실패 |
| INTENT_PROMPT_VERSION | 없음 | 미지정 시 active.yaml |
| LLM_TIMEOUT_SECONDS | 60 | LLM 요청 제한시간 |
| LLM_MAX_TOKENS | 4096 | 모델 최대 생성 토큰 |
| LLM_MAX_RETRIES | 0 | SDK 재시도 횟수 |
| MCP_BACKEND | http | 실제 HTTP 또는 명시적인 테스트 backend |
| MCP_ID | 없음 | http backend에서 필수 |
| MCP_BEARER_TOKEN | 없음 | 별도 MCP 인증 설정 |
| MCP_TIMEOUT_SECONDS / MCP_MAX_RETRIES | 30 / 0 | MCP HTTP 제한시간·연결 재시도 |
| CHAT_HISTORY_BACKEND | memory | redis/memory/empty 선택 |
| CHAT_HISTORY_LIMIT | 10 | 조회 메시지 개수 |
| REDIS_URL | redis://localhost:6379/0 | 저장소 접속 URL |
| REDIS_HISTORY_KEY_PREFIX | chat:history | 대화 키 접두사 |
| REDIS_HISTORY_TTL_SECONDS | 3600 | 저장 후 이력 유지 초 |
| REDIS_DEDUPE_TTL_SECONDS | 86400 | 메시지 중복 방지 유지 초 |
| HITL_STATE_BACKEND | memory | HITL 저장 방식 |
| REDIS_HITL_KEY_PREFIX / REDIS_HITL_TTL_SECONDS | hitl:state / 3600 | 대기 상태 접두사·유효시간 |
| EMPLOYEE_LOOKUP_ENABLED | true | 직원정보 선조회 |
| EMPLOYEE_LOOKUP_MCP_TOOL_NAME | test_tool | 직원정보 도구명 |
| EMPLOYEE_LOOKUP_EMPLOYEE_ID_ARGUMENT | employee_id | 도구의 사번 인자명 |
| EMPLOYEE_LOOKUP_NAME_FIELDS | config.py의 후보 목록 | 응답의 이름 필드 후보 |

가드레일 설정은 [06](06_GUARDRAIL_AND_ERRORS.md)을 따른다. 문자열 환경변수는 from_env에서 int/float/bool로 변환한다. 가드레일 OFF와 fail-open은 구분한다.

LLM 기본 URL은 `{GENOS_URL}/api/gateway/rep/serving/{GENOS_SERVING_ID}/v1`, MCP URL은 `{GENOS_URL}/api/gateway/mcp/{MCP_ID}/mcp`다. 현재 별도 MCP_URL 설정은 없다. thinking을 활성화하는 extra_body는 현재 공통 llm_client_options에 없다. 모델 서버가 지원하는 옵션을 연동할 때만 별도로 추가한다.

## 3. Langfuse 설정의 예외

루트 `Settings.from_env()`는 public/secret key를 환경에서 읽지만 enabled/host/auth_check_on_startup은 `DEFAULT_LANGFUSE_*` 상수에서 읽는다. 루트 main.py 실행에서 LANGFUSE_HOST 환경변수만 바꿨는데 적용되지 않으면 이 부분을 확인한다.

이 문서는 `main.py → app.api.create_app() → Settings.from_env()` 실행 경로를 기준으로 한다. Langfuse 주소 변경은 실제 Settings 값과 `DEFAULT_LANGFUSE_*` 상수의 연결을 확인한다.

## 4. 복호화

루트 config의 `decrypt_key()`는 GENOS_BEARER_TOKEN_CIPHER와 DAMO_DECRYPT_URL 사용 시 requests.post로 복호화한다. 평문과 암호문을 동시에 주면 오류다. 복호화 실패 시 입력된 암호문 자체를 원래 값으로 반환하는 정책이 있다. 이 fallback은 인증 성공을 보장하지 않는다.

여기서 설명하는 복호화 범위는 `app/config.py`의 GenOS 토큰 처리다. 다른 키까지 같은 방식으로 자동 복호화한다고 가정하지 않는다. 실제 비밀값을 문서나 코드에 기록하지 않는다.

## 5. 메모리와 Redis

memory는 프로세스 안에만 남는다. 재시작하면 상태가 사라지고 복제본·worker 사이에 공유되지 않는다. 여러 프로세스로 서비스하면서 사용자 요청이 다른 worker에 도착하면 HITL을 못 찾을 수 있다. 운영 공유 상태는 Redis로 설정한다.

이력 8시간은 28,800초, 3일은 259,200초다. history TTL, HITL TTL, dedupe TTL은 서로 다른 정책이다. 실행 중인 프로세스에 주입된 환경변수를 확인하고 코드 기본값을 실제 적용값처럼 쓰지 않는다.

## 6. 코드 변경 후 적용

문서와 기능 설명의 기준은 `main.py`, `app/`, `prompts/`, `static/`, `tools/`다. 실행 파일과 프롬프트를 변경한 뒤에는 애플리케이션을 재시작하고 실제로 사용하는 프로세스가 변경된 경로를 읽는지 확인한다. 프롬프트는 기동 시 로더가 결합하므로 파일만 편집하고 이미 실행 중인 객체가 자동 갱신되었다고 판단하지 않는다.

`python main.py` 실행의 기본 포트는 8080이며 `PORT`로 변경한다. 독립 Langfuse 모니터는 별도 Python 프로세스이므로 에이전트 포트와 다를 수 있다. 두 화면의 연결 방식은 [모니터링과 tester](07_LANGFUSE_AND_MONITOR.md)를 참고한다.

## 7. 소스 기준 기능 확인 절차

자동 검증 파일이 준비되어 있다고 가정하지 않는다. 아래 절차로 요청·분기·실제 결과를 확인하고, 확인하지 않은 항목은 미검증으로 기록한다.

| 변경 대상 | 확인 방법 | 기대 결과 |
|---|---|---|
| 설정·기동 | 앱 재시작 후 `/health` 조회 | 필요한 저장소·가드레일·MCP 설정 확인 |
| 질문 보정·분류 | `/tester`에서 독립 질문과 생략 질문 입력 후 Langfuse 확인 | 원문 의미와 이전 문맥에 맞는 보정·분류 |
| MCP 인자 | 지정 기간/기간 미지정 질문을 각각 실행 | 실제 인자가 handler 기본값·명시값과 일치 |
| HITL | action 발생 후 정상값·잘못된 값·거절 입력 | 재개·재입력·종료가 각각 구분됨 |
| 아파트 조회 | 주소 없음·주소명·아파트명·다음 페이지 요청 | 주소 추출·입력 대기·페이지 분기가 계약과 일치 |
| 가드레일 | 승인된 검증 환경에서 PASS/BLOCK/검사 장애 확인 | 허용·정책 차단·장애 문구가 구분됨 |
| SSE | Network의 응답 이벤트 확인 | token, 필요한 action, token_usage, end 계약 확인 |
| 관측 | 같은 사번·session으로 모니터 조회 | 분류·도구 요약·오류·최종 답변 확인 |

실제 LLM/MCP 호출은 외부 연계와 데이터를 사용한다. 코드 검토만으로 실행 성공을 표시하지 않으며, 기능 동작 확인과 LLM 답변품질 평가는 구분한다.

## 8. 장애별 확인 순서

| 증상 | 확인 순서 |
|---|---|
| 기동 실패 | 환경 필수값 → manifest 경로/참조 → handler 등록 → 키 설정 |
| HITL 조회 불가 | cause의 Redis 오류 → 연결 재시도 → ACL/EVAL → TTL·범위 |
| 보정에 이전 내용 없음 | frontend agent → 이력 조회 개수 → context_mode → 보정 상태 |
| MCP 오류 | request ID → 최종 인자 → transport/JSON-RPC/business code → parser |
| 문서가 있어도 답변불가 | 실제 content → score 타입/임계값 → answerability |
| 답변이 늦음 | LLM 생성 시간 → 반복 MCP → OUTPUT 검사 시간 → 관측 마감 |
| Langfuse 누락 | SDK 활성 상태 → 실제 호스트·키 → exporter 로그 → 조회 조건 |
| SSE end 미수신 | 브라우저 취소 → 프록시 버퍼링·timeout → 서버 예외·종료 |

현재 CORS는 api.py에서 넓게 허용하는 설정이다. 운영 게이트웨이의 허용 정책과 동일하지 않다. 로컬 모니터 CORS 문제는 Python 중계 사용 여부를 먼저 확인한다.

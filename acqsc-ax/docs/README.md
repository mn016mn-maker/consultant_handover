# SC_AX 개발·운영 인수인계 문서

기준일: **2026-10-28**. 현재 작업 폴더의 코드와 활성 프롬프트를 대조했다. 운영 서버의 배포본·외부 MCP·LLM·Redis 실호출 결과를 인증하는 문서는 아니다.

Handover 6개 문서는 **2026-11-19** 현재 코드 기준으로 현행화했다. 아래 일반 문서의 기존 기준일과 구분한다. 기존 06·07 메일 문서는 Handover 06으로 통합했다.

## 처음 읽는 순서

1. **시스템 구조**에서 용어와 전체 실행 흐름을 이해한다.
2. **API/SSE**에서 실제 요청과 action 재개 형식을 확인한다.
3. **프롬프트/분류 → MCP/시나리오**를 읽으며 원문이 도구 인자로 바뀌는 과정을 따라간다.
4. **Redis/HITL → 가드레일 → Langfuse와 tester**에서 상태·출력·운영 추적의 경계를 확인한다.
5. 실적 종합조회 사례를 따라 코드의 입력부터 최종 답변까지 한 번 추적한다.
6. 기능을 바꿀 때는 유지보수 가이드와 전체 시나리오 목록을 함께 사용한다.

## 문서 목록

| 문서 | 내용 |
|---|---|
| [01 시스템 구조와 요청 흐름](01_SYSTEM_AND_REQUEST_FLOW.md) | 용어, 폴더 지도, 기동, 신규 요청, 분류, 실행, 종료 |
| [02 API와 SSE](02_API_AND_SSE.md) | 헤더/Body, 이벤트, 전환 승인, 주소 입력, 페이지 재개, 오류 |
| [03 프롬프트와 라우팅](03_PROMPTS_AND_ROUTING.md) | 보정 모드, 이력, 상대기간, 카드명, detail 추출, 수정 지점 |
| [04 MCP와 시나리오](04_MCP_AND_SCENARIOS.md) | tool arguments, 파싱, 반복 조회, 데이터 답변, 아파트, 문서 RAG |
| [05 Redis와 HITL](05_REDIS_AND_HITL.md) | 키, 저장 형태, TTL, 재개, 삭제, 풀, 재시도, ACL |
| [06 가드레일과 오류](06_GUARDRAIL_AND_ERRORS.md) | 실제 검사 범위, 원문 유지, 문장 버퍼링, BLOCK, fallback |
| [07 Langfuse·모니터·tester](07_LANGFUSE_AND_MONITOR.md) | 기록 항목, 조회 API, Python 중계, 모니터 화면, tester 사용·한계 |
| [08 설정과 운영](08_CONFIGURATION_AND_OPERATIONS.md) | 설정 기본값, 실행, 복호화, 기능 확인 절차, 장애 진단 |
| [09 유지보수 가이드](09_MAINTENANCE_GUIDE.md) | 변경 위치, detail 추가/제거, 고정답변, action, 추천질문 |
| [10 전체 시나리오 목록](10_SCENARIO_CATALOG.md) | 6개 업무의 41개 detail, 활성 여부, parameter, handler, prompt |
| [Handover 01 마스터 요청부터 답변까지](handover/01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md) | API·직원정보·보정·분류·HITL·MCP·SSE·추적 헤더 |
| [Handover 02 실적·수수료](handover/02_PERFORMANCE_FEE_SCENARIO_TO_ANSWER.md) | 실제 실행 연결·코드 선조회·페이지·폐기 집계·데이터 답변·접근 제한 |
| [Handover 03 자격기준·만나이](handover/03_QUALIFICATION_SCENARIO_TO_ANSWER.md) | 출생 파싱·한국 기준일·검색 분류·생일 확인·RAG·answerability |
| [Handover 04 RP](handover/04_RP_SCENARIO_TO_ANSWER.md) | 문서/고정답변 경계·전기 전환·주소 원문 추출·일반 재입력·NEXT_PAGE |
| [Handover 05 로깅·관측](handover/05_ERROR_WARNING_CRITICAL_LOGGING.md) | INFO 필터·실패 진단·사용량 수집·Langfuse·부분 답변 저장·장애 조사 |
| [Handover 06 오류 메일 통합](handover/06_BUSINESS_EMAIL_ALERT_POLICY.md) | notify_error·notify_bootstrap_error·즉시 발송·중복·식별자·템플릿·운영 검증 |
| [Handover 07 수수료기준](handover/07_FEE_POLICY_SCENARIO_TO_ANSWER.md) | 유치조직 판정·lookup_scope 문서 선택·카드 행 선택 LLM·doc 단위 RAG |
| [Handover 08 상품안내](handover/08_PRODUCT_GUIDE_SCENARIO_TO_ANSWER.md) | detail 8개·search_card_product 인자·카드명 재조회·혜택 관련성 판정·답변 규칙 |
| [Handover 09 태블릿](handover/09_TABLET_SCENARIO_TO_ANSWER.md) | FAQ 문서 doc 단위 RAG·고정답변 3개·비밀번호 초기화 유치조직 분기 |

## 현재 코드에서 반드시 구분할 사항

- 마스터는 6개 업무를 분류하지만 활성 서브에이전트는 PERFORMANCE_FEE/RP/QUALIFICATION 3개다.
- HITL은 일반 Redis String 기반 자체 구현이다. LangGraph checkpointer는 연결하지 않았다.
- RP 복합환산 handler는 남아 있지만 현재 RP manifest에는 해당 detail이 없다.
- 원천징수 조회/팩스 handler는 보존되어 있지만 현재 고정답변이 우선한다.
- 가드레일은 INPUT/OUTPUT의 허용 여부를 판단하고 허용 시 원문을 유지한다. humanInput, Redis 저장, Langfuse 기록에 별도 외부 재검사를 하지 않는다.
- renderables를 담는 변수 이름이 guarded_renderables여도 현재 구조 자체를 전수 검사하는 것은 아니다.
- Langfuse에는 MCP 원문 대신 요약을 기록한다. 최종 갱신 호출은 end 이전이며 원격 export 완료와는 다르다.
- 일부 MCP 도구명·문서번호는 개발 기본값이다. 실제 운영 연계 여부를 별도로 확인한다.
- 이 문서 안의 날짜·사번·토큰 예시는 계약 설명용이며 코드 기본값이나 실데이터가 아니다.

## 문서 정리 범위

기존 docs Markdown **36개를 12개로 재구성**했다. 오래된 문서 34개를 제거하고 주제별 문서 10개를 새로 작성했다. README와 실적 종합조회 상세 문서는 현재 내용과 링크를 보완했다. 중복된 action/MCP/수정 가이드, 과거 정리 결과, 제거된 평가·CSV·개발 trace 화면 설명을 통합했다.

설명 범위는 `main.py`, `app/`, `prompts/`, `static/`, `tools/`의 실제 코드다. 별도 자동 검증 폴더나 배포 구성·복사본이 존재한다고 가정하지 않는다. 모니터링과 tester 화면은 이 범위에 포함한다. 문서만 수정하며 다른 폴더나 실행 코드를 삭제·변경하지 않는다.

## 기존 문서의 통합 위치

아래 파일명은 삭제·통합 이력을 알리기 위한 텍스트이며, 삭제한 파일로 연결하지 않는다.

| 기존 파일 | 현재 문서 | 정리 이유 |
|---|---|---|
| `01_ARCHITECTURE_AND_EXECUTION_FLOW.md` | [01](01_SYSTEM_AND_REQUEST_FLOW.md) | 주제별 현재 구현으로 통합 |
| `02_FRONTEND_INPUT_OUTPUT_CONTRACT.md` | [02](02_API_AND_SSE.md) | 주제별 현재 구현으로 통합 |
| `03_MCP_PAYLOAD_AND_OUTPUT_CUSTOMIZATION.md` | [04](04_MCP_AND_SCENARIOS.md) | 주제별 현재 구현으로 통합 |
| `04_PROMPT_AGENT_SCENARIO_CUSTOMIZATION.md` | [03](03_PROMPTS_AND_ROUTING.md) / [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `05_CONFIGURATION_STATE_AND_OPERATIONS.md` | [08](08_CONFIGURATION_AND_OPERATIONS.md) / [05](05_REDIS_AND_HITL.md) | 주제별 현재 구현으로 통합 |
| `06_EVALUATION_AND_VERIFICATION_GUIDE.md` | [08](08_CONFIGURATION_AND_OPERATIONS.md) | 과거 평가·정리 기록 대신 현재 검증·운영 안내로 통합 |
| `07_CUSTOMIZATION_TRACEABILITY_MATRIX.md` | [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `08_FRONTEND_AND_SCENARIO_OUTPUT_CUSTOMIZATION_COOKBOOK.md` | [02](02_API_AND_SSE.md) / [04](04_MCP_AND_SCENARIOS.md) | 주제별 현재 구현으로 통합 |
| `09_RECOMMENDED_QUESTIONS_CUSTOMIZATION.md` | [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `10_MULTI_STEP_ACTION_AND_MCP_WORKFLOW.md` | [04](04_MCP_AND_SCENARIOS.md) / [05](05_REDIS_AND_HITL.md) / [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `11_SOLO_CUSTOMIZATION_RUNBOOK.md` | [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `12_AI_GUARDRAIL_INTEGRATION.md` | [06](06_GUARDRAIL_AND_ERRORS.md) | 주제별 현재 구현으로 통합 |
| `13_DEVELOPMENT_TRACE_CONSOLE.md` | [07](07_LANGFUSE_AND_MONITOR.md) | 과거 trace 전송·화면 설명 대신 현재 관측 구조로 교체 |
| `14_SEQUENTIAL_MCP_WORKFLOW.md` | [04](04_MCP_AND_SCENARIOS.md) | 주제별 현재 구현으로 통합 |
| `15_FUNCTION_FIRST_MCP_INPUT_OUTPUT.md` | [04](04_MCP_AND_SCENARIOS.md) | 주제별 현재 구현으로 통합 |
| `16_RESULT_DRIVEN_ACTION_RESUME.md` | [05](05_REDIS_AND_HITL.md) / [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `17_SCENARIO_RESULT_AND_ACTION_POLICY.md` | [04](04_MCP_AND_SCENARIOS.md) / [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `18_REDIS_HITL_STORAGE_AND_DELETION.md` | [05](05_REDIS_AND_HITL.md) | 주제별 현재 구현으로 통합 |
| `19_CURRENT_CODE_AUDIT_AND_CLEANUP.md` | [01](01_SYSTEM_AND_REQUEST_FLOW.md) / [08](08_CONFIGURATION_AND_OPERATIONS.md) | 과거 평가·정리 기록 대신 현재 검증·운영 안내로 통합 |
| `20_RP_DETAIL_SCENARIO_ADDITION_GUIDE.md` | [09](09_MAINTENANCE_GUIDE.md) / [10](10_SCENARIO_CATALOG.md) | 주제별 현재 구현으로 통합 |
| `21_RAG_AUTOMATIC_SEARCH_PIPELINE.md` | [04](04_MCP_AND_SCENARIOS.md) | 주제별 현재 구현으로 통합 |
| `22_LANGFUSE_4_14_OBSERVABILITY.md` | [07](07_LANGFUSE_AND_MONITOR.md) | 주제별 현재 구현으로 통합 |
| `23_MASTER_EXCEPTION_TO_SUBAGENT_FIXED_RESPONSE_MIGRATION.md` | [03](03_PROMPTS_AND_ROUTING.md) / [09](09_MAINTENANCE_GUIDE.md) | 과거 변경 제안 대신 현재 활성 분류·고정답변 계약으로 교체 |
| `24_SUBAGENT_DETAIL_REMOVAL_GUIDE.md` | [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `25_SUBAGENT_DETAIL_ADDITION_GUIDE.md` | [09](09_MAINTENANCE_GUIDE.md) | 주제별 현재 구현으로 통합 |
| `26_QUERY_REFINEMENT_UNSUPPORTED_AND_FLOW_LOGGING.md` | [03](03_PROMPTS_AND_ROUTING.md) / [07](07_LANGFUSE_AND_MONITOR.md) | 주제별 현재 구현으로 통합 |
| `action_object_contract.md` | [02](02_API_AND_SSE.md) | 주제별 현재 구현으로 통합 |
| `CLEANUP_EVALUATION_AND_CSV_TRACE.md` | [08](08_CONFIGURATION_AND_OPERATIONS.md) | 과거 평가·정리 기록 대신 현재 검증·운영 안내로 통합 |
| `customer_fixed_guidance.md` | [03](03_PROMPTS_AND_ROUTING.md) / [10](10_SCENARIO_CATALOG.md) | 과거 변경 제안 대신 현재 활성 분류·고정답변 계약으로 교체 |
| `guardrail_controls_and_trace_details.md` | [06](06_GUARDRAIL_AND_ERRORS.md) / [07](07_LANGFUSE_AND_MONITOR.md) | 주제별 현재 구현으로 통합 |
| `langfuse_query_api.md` | [07](07_LANGFUSE_AND_MONITOR.md) | 주제별 현재 구현으로 통합 |
| `redis_connection_recovery.md` | [05](05_REDIS_AND_HITL.md) | 주제별 현재 구현으로 통합 |
| `scenario_answer_prompts.md` | [03](03_PROMPTS_AND_ROUTING.md) / [04](04_MCP_AND_SCENARIOS.md) | 주제별 현재 구현으로 통합 |
| `handover/01_COMMON_SCENARIO_ENTRY.md` | [01](01_SYSTEM_AND_REQUEST_FLOW.md) / [02](02_API_AND_SSE.md) / [03](03_PROMPTS_AND_ROUTING.md) | 주제별 현재 구현으로 통합 |

## 문서 유지 방법

기능을 바꾸면 해당 주제 문서와 시나리오 목록을 같은 변경에서 갱신한다. 신규 기능마다 독립된 변경이력 MD를 계속 늘리지 않는다. 상세 사례는 복잡한 흐름을 설명해야 할 때만 추가한다. 경로 링크와 활성 여부를 검사하고, 실제 운영 검증과 코드 검토를 구분해 기록한다.

## 이번 정리에서 확인한 사항

- 문서 내부의 로컬 링크 대상 존재 여부와 Markdown 코드 블록 닫힘을 검사했다.
- Python 예제는 구문 검사를 수행했다. 원격 API 예제를 실호출하지 않았다.
- 실제 마스터·서브에이전트·답변 프롬프트 로더를 실행하여 활성 업무 3개와 detail 35개를 확인했다. 비활성 업무 6개 detail까지 포함한 문서 목록은 41개다. (2026-12-10 FEE_POLICY·PRODUCT_GUIDE·TABLET 활성화 후: 활성 업무 6개, detail 48개)
- 수정 전후 해시 비교로 업무 코드·프롬프트 등 문서 외 파일의 변경이 없음을 확인했다.
- 문서만 변경했으므로 업무 기능 테스트나 운영 LLM/MCP/Redis 연계 검증을 새로 수행했다고 주장하지 않는다.

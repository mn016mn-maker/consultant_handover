# 시스템 구조와 요청 실행 흐름

기준: 2026-10-28 작업 폴더의 코드. 운영 서버의 배포 상태나 실제 외부 호출 성공을 의미하지 않는다.

## 1. 이 프로그램이 하는 일

카드 모집인의 질문을 받아 업무를 분류하고, 필요한 데이터를 MCP로 조회한 뒤 답변을 SSE로 보낸다. 질문이 불명확하면 대화 이력으로 보정한다. 선택한 업무와 질문의 업무가 다르거나 추가 입력이 필요하면 사용자 응답을 기다린다.

LLM은 질문 보정, 의도분류, 세부 시나리오 분류, 일부 답변 생성에 사용한다. 모든 답변을 LLM이 생성하는 것은 아니다. 고정답변, 데이터 조회, 문서 검색 답변이 각각 존재한다.

| 용어 | 이 프로젝트에서의 의미 |
|---|---|
| 마스터 분류 | 질문을 PERFORMANCE_FEE 같은 업무 에이전트로 배정 |
| 서브에이전트 분류 | 해당 업무 안의 scenario/detail과 조회 parameters 선택 |
| scenario | 관련된 세부 기능의 묶음. 예: PERFORMANCE_SUMMARY |
| detail | 실제 처리 단위. 예: PERFORMANCE_SUMMARY_TOTAL |
| MCP | 외부 도구 호출 계약. 데이터 조회나 문서 검색에 사용 |
| RAG | 조회한 문서를 근거로 LLM이 답변하는 처리 |
| HITL | 사용자의 선택·추가 입력을 받은 후 이어서 처리하는 기능 |
| SSE | 한 HTTP 응답 안에서 이벤트를 순서대로 전달하는 형식 |
| trace/span | 요청 전체와 내부 단계의 관측 기록. 실행 상태 저장소와 다름 |

## 2. 디렉터리 지도

실제 애플리케이션 실행 코드, 프롬프트, tester 및 모니터 화면만 설명한다. 아래 표가 이 문서의 코드 탐색 범위다.

| 위치 | 책임 | 처음 볼 파일 |
|---|---|---|
| `main.py` | 앱 생성 및 Uvicorn 실행 | [main.py](../main.py) |
| `app/api.py` | 요청 검증, 서비스 조립, 가드레일, SSE, 응답 이력, Langfuse 마감 | [api.py](../app/api.py) |
| `app/graph.py` | 업무 실행 순서와 HITL 분기 | [graph.py](../app/graph.py) |
| `app/classifier.py` | 보정 LLM과 마스터 분류 LLM | [classifier.py](../app/classifier.py) |
| `app/subagents/` | 세부 시나리오 분류와 고정답변 | [router.py](../app/subagents/router.py) |
| `app/mcp/scenarios/` | 시나리오별 도구 인자, 호출 순서, 결과 파싱, 답변 생성 | [registry.py](../app/mcp/scenarios/registry.py) |
| `app/history.py`, `app/hitl_store.py` | 대화와 대기 상태 저장 | [상태 문서](05_REDIS_AND_HITL.md) |
| `prompts/` | 질문 보정·분류·답변 지침과 manifest | [프롬프트 문서](03_PROMPTS_AND_ROUTING.md) |
| `static/intent_tester.html` | 질문 전송, SSE 수신, action 추가 입력 화면 | [tester 화면 코드](../static/intent_tester.html) |
| `static/langfuse_monitor.html` | Langfuse 기록 조회·단계별 상세 화면 | [모니터 화면 코드](../static/langfuse_monitor.html) |
| `tools/langfuse_monitor.py` | 모니터 화면 제공 및 원ㅛ격 조회 API의 Python 중계 | [중계 코드](../tools/langfuse_monitor.py) |

화면 실행 방법과 현재 지원 범위는 [모니터링·tester 사용 안내](07_LANGFUSE_AND_MONITOR.md)를 따른다.

## 3. 기동 시 구성되는 객체

`main.py → create_app()` 순서로 시작한다. `create_app()`은 Settings, 프롬프트 로더, 마스터 분류기, history/HITL 저장소, 서브에이전트 라우터, MCP 실행기, 답변 서비스, 가드레일, 추천질문 레지스트리를 조립한다.

`MasterIntentGraph.__init__()`은 LangGraph 노드와 조건부 Edge를 연결하고 `builder.compile()`을 실행한다. **checkpointer 인자는 없다.** 각 HTTP 요청은 별도 그래프 실행이다. 이전 요청은 자체 HITL 저장소에서 필요한 상태를 복원하여 이어간다.

기동 시 프롬프트 manifest도 검증한다. 등록되지 않은 detail, 중복 코드, 존재하지 않는 parameter, 고정답변도 handler도 없는 활성 detail은 기동 오류의 원인이 된다.

## 4. 정상 신규 요청의 전체 순서

```mermaid
flowchart TD
    A[POST /chat] --> B[본문·필수 헤더·식별자 확인]
    B --> C[HITL 대기 상태 및 재개 여부 확인]
    C --> D[직원정보 보강 및 INPUT 검사]
    D --> E[선택 업무의 대화 이력 조회]
    E --> F[질문 보정 LLM]
    F --> G[마스터 업무 분류 LLM]
    G --> H{선택 업무와 일치?}
    H -->|다름 또는 미선택| I[상태 저장 / SWITCH_AGENT / 종료]
    H -->|일치| J[질문 이력 저장]
    J --> K[서브에이전트 detail·parameter 분류]
    K --> L{고정답변 등록?}
    L -->|예| M[고정 문구 선택]
    L -->|아니오| N[MCP handler 및 결과 파싱]
    N --> O[답변 준비 또는 추가 입력 대기]
    M --> P[OUTPUT 검사]
    O --> P
    P --> Q[SSE 답변 / 필요시 action]
    Q --> R[답변 이력 / 관측 마감 / token_usage / end]
```

위 도식은 핵심 흐름이다. 입력 오류, BLOCK, 업무 범위 예외, 사용자 거절, 추가 입력 대기에서는 일부 단계를 생략한다. **모든 요청이 MCP와 답변 LLM까지 실행되는 것은 아니다.**

### 4.1 API 진입

`StreamingChatRequest`가 외부 `question`을 내부 `message`로 정규화한다. 필수 헤더는 API에서 검사한다. `thread_id`가 없으면 생성하며, `endpoint`는 프로젝트 범위로 사용한다. `user.id`가 없으면 현재 코드는 세션 기반 내부 식별자를 만드는 경로가 있으나 실제 모집인 데이터 조회가 가능하다는 뜻은 아니다.

대기 상태 확인은 그래프 실행보다 앞에서 발생할 수 있다. 따라서 첫 질문처럼 보이는 요청도 HITL Redis에 접근할 수 있다. 직원정보 보강은 `enrich_user_context()`가 담당한다. 설정과 실제 사번 유무에 따라 생략하며, 조회 실패를 기록하고 계속하는 경로가 있다.

### 4.2 대화 조회와 보정

`_load_history()`는 프론트에서 선택한 업무 범위의 최근 메시지를 조회한다. **업무 미선택이면 다른 업무의 최근 대화를 임의로 가져오지 않는다.** 메시지 개수 상한은 `CHAT_HISTORY_LIMIT`이다. 10은 메시지 10개이며 정상적인 user/assistant 쌍이라면 약 5회 왕복이다.

보정과 마스터 분류는 `GenOSIntentClassifier.classify()` 안의 서로 다른 LLM 호출이다. 보정은 원문의 의미와 생략된 문맥을 복원하고, 마스터는 보정된 문장을 업무 코드로 분류한다. 이력 허용과 실제 사용은 다른 값이다. 자세한 계약은 [03](03_PROMPTS_AND_ROUTING.md)을 따른다.

### 4.3 업무 선택 확인

`_verify_selection()`은 프론트 코드와 마스터 결과를 비교한다. 일치하면 진행한다. 불일치하거나 미선택이면 `SWITCH_AGENT`를 만든다. 이때 출력에 목표 agent가 보이더라도 전환이 승인됐다는 뜻은 아니다. 목표 업무를 표시하면서 action을 보낼 수 있다.

`yes`가 오면 저장된 분류 결과로 이어간다. `no`는 후속 업무 실행 없이 종료하는 분기다. 잘못된 값은 같은 action의 재입력을 요청한다.

### 4.4 서브에이전트와 MCP

`_run_subagent()`는 선택된 업무의 활성 라우터를 호출한다. `SubagentResult.matches`에 세부 시나리오별 parameter가 담긴다. 하나의 질문에 독립 요청이 여러 개면 여러 match가 가능하며, 고정적으로 2개만 허용하는 구조는 아니다.

`_call_mcp()`는 각 match를 순서대로 처리한다. 고정답변 등록 여부를 먼저 확인하므로 registry에 handler가 남아 있어도 실행되지 않을 수 있다. 그 외는 registry의 handler에 `ScenarioMcpHandlerContext`를 전달한다. handler 내부의 반복 조회·페이지 조회는 한 detail 안의 여러 MCP 호출이다.

### 4.5 답변과 종료

`AnswerService.prepare()`에서 고정답변, 오류/NO_DATA, 일반 데이터, 전용 answer handler, RAG batch를 구분한다. 답변은 graph 내부에서 모두 완성되는 것이 아니라 **그래프 결과를 받은 API의 답변 단계에서 생성될 수도 있다.**

API가 OUTPUT 검사 후 token을 전송하고, 가능한 경우 답변 이력과 추천질문을 처리한다. 정상 경로에서 Langfuse 최종 갱신 호출은 `end`보다 앞이다. SDK의 실제 원격 반영은 비동기이므로 `end`나 화면 표시와 저장 완료를 같은 시점으로 보지 않는다.

## 5. 현재 활성 범위

| 업무 | 마스터 분류 | 서브에이전트 실행 |
|---|---|---|
| PERFORMANCE_FEE | 가능 | 활성: 조회·고정답변·데이터 기반 LLM |
| RP | 가능 | 활성: 문서 RAG·아파트 조회·고정답변 |
| QUALIFICATION | 가능 | 활성: 자격기준 문서 RAG·고정답변 |
| FEE_POLICY | 가능 | 활성: 판매가능 상품·수수료기준 문서 RAG(doc 단위)·고정답변 |
| PRODUCT_GUIDE | 가능 | 활성: 카드상품 조회(`search_card_product`) RAG·카드명 되묻기 |
| TABLET | 가능 | 활성: FAQ 문서 RAG(TABLET_ISSUE)·고정답변 3개 |

프롬프트가 존재한다고 실제 MCP handler가 구현·활성화된 것은 아니다. 현재 목록과 연결 함수는 [시나리오 목록](10_SCENARIO_CATALOG.md)에 있다. 운영 서버가 다른 버전이면 이 표와 다를 수 있다.

## 6. 코드 탐색 순서

처음에는 `api.create_app/stream_chat → graph.start → _route_entry → _load_history → _classify_intent_with_history → _verify_selection → _persist_user_message → _run_subagent → _call_mcp → AnswerService.prepare → SSE` 순서로 읽는다.

특정 답변이 잘못되면 원본 질문, 보정 질문, 마스터 agent, detail, 추출 parameters, 실제 MCP arguments, outcome, output_handler 결과, 최종 답변 순으로 비교한다. 조회 기간은 질문 텍스트만 보고 판단하지 말고 실제 전송 arguments까지 확인해야 한다.

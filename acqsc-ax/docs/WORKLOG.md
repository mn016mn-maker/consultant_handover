# 업무일지 (Worklog)

Claude, GPT, Antigravity가 작업 내역과 다음 모델 전달사항을 누적 기록하는 문서입니다.

---

### [2026-12-08 13:11] | Antigravity
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: `AGENTS.md`의 업무일지 규칙에 따라 `docs/WORKLOG.md` 파일을 최초 생성하고, 작업일지 자동 생성 및 기록 테스트 항목을 추가함.
- **확인 / 테스트 결과**: `AGENTS.md` 규칙 확인, `docs/WORKLOG.md` 미존재 확인 후 신규 생성 및 포맷 검증 완료 (코드 변경이 없어 별도 빌드/유닛 테스트는 미실행).
- **다음 모델 전달사항**: 작업일지 테스트 완료 상태이며 별도 남은 이슈 없음. 이후 작업부터는 기존 기록 아래에 새 항목을 이어서(append) 작성하면 됨.

### [2026-12-08 13:11] | GPT
- **작업 공간 / 브랜치**: acqsc-ax / main
- **수행 내용**: 기존 Antigravity 기록을 읽고 업무일지에 GPT 테스트 항목을 추가함.
- **확인 / 테스트 결과**: 기존 바이트 보존과 새 항목의 네 필드를 확인함. 문서 기록만 다뤄 코드 테스트는 생략함.
- **다음 모델 전달사항**: 테스트 완료. 이후 작업은 이 항목 아래에 이어서 기록할 것.

### [2026-12-08 13:12] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: `AGENTS.md` 규칙에 따라 기존 업무일지(Antigravity, GPT 항목)를 읽고, Claude 작업일지 테스트 항목을 추가함. 코드 변경 없음.
- **확인 / 테스트 결과**: 기존 항목을 수정하지 않고 맨 아래에 append했으며 네 필드 양식을 지킴. 문서만 바꿔서 코드 테스트는 실행하지 않음.
- **다음 모델 전달사항**: Antigravity, GPT, Claude 세 모델의 작업일지 테스트를 마쳤고 남은 이슈는 없음. 참고로 작업 트리에 아직 커밋하지 않은 코드 변경(`app/domain.py`, `app/mcp/scenarios/performance_fee.py`, `app/subagents/router.py`, 관련 테스트 파일)이 있으니, 다음 작업 전에 이 변경의 의도를 확인할 것.

### [2026-12-08 17:08] | GPT
- **작업 공간 / 브랜치**: acqsc-ax / main
- **수행 내용**: 자격기준 문서 검색의 HTTP 200 및 result.isError 응답 처리, 체크포인트 재사용과 재시도 적용 위치를 검토함.
- **확인 / 테스트 결과**: MockTransport로 기존 MCP 오류 반환 및 Langfuse 상태 테스트 1건 통과. 운영 호출 및 재시도 구현은 검토 범위 밖임.
- **다음 모델 전달사항**: 구현 시 자격기준 검색의 현재 차수만 재시도하고 업무코드 1001 우선 처리 및 최종 체크포인트 1건을 유지할 것.

### [2026-12-08 17:12] | GPT
- **작업 공간 / 브랜치**: acqsc-ax / main
- **수행 내용**: 사용자 관측 경로 result.content[0].text[0].isError와 클라이언트가 읽는 원본 result.isError를 구분하고 succeeded 할당 위치를 확인함.
- **확인 / 테스트 결과**: client.py의 응답 추출 및 모델 생성 코드를 확인함. 위치 확인 요청으로 별도 테스트는 실행하지 않음.
- **다음 모델 전달사항**: 중첩 플래그를 읽는 로직은 현재 로컬 클라이언트에 없음. 원본 응답과 execution.result의 경로를 구분할 것.

### [2026-12-08 17:13] | GPT
- **작업 공간 / 브랜치**: acqsc-ax / main
- **수행 내용**: 자격기준에서 succeeded=False 반환 후 자동 재호출 여부를 검토함.
- **확인 / 테스트 결과**: 호출 반환부와 2차 검색 조건을 코드로 확인함. 동작 설명 요청으로 별도 테스트는 실행하지 않음.
- **다음 모델 전달사항**: 중첩 오류를 실패로 매핑해도 자동 재시도는 시작되지 않음.

### [2026-12-08 17:16] | GPT
- **작업 공간 / 브랜치**: acqsc-ax / main
- **수행 내용**: qualification.py에 검색 결과 오류 판별을 추가하고 scenario_runtime.py에서 판별 후 같은 검색을 한 번 재호출하도록 구현함. test_mcp_function_handlers.py에 HTTP 모의 응답 회귀 테스트를 추가함.
- **확인 / 테스트 결과**: 함수형 MCP, 응답 호환성, Langfuse 상태, 답변 실패 계약 관련 테스트 35건 통과. MockTransport로 POST 횟수, 재호출 인자, 최종 상태, 체크포인트 재사용을 확인함.
- **다음 모델 전달사항**: 자격기준 1·2차 각 검색에서 succeeded=False 또는 중첩 불리언 isError=true이면 한 번 재시도함. NO_DATA 제외. 운영 MCP 호출은 미실행.

### [2026-12-08 17:21] | Antigravity
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: 직전 GPT 작업(`app/mcp/scenarios/qualification.py`, `app/mcp/scenario_runtime.py`, `tests/test_mcp_function_handlers.py`)의 코드 변경분과 `app/mcp/client.py`, `app/graph.py`, `app/observability.py`, `app/error_mail.py` 연동 영향을 코드 리뷰함. 코드 수정은 수행하지 않음.
- **확인 / 테스트 결과**: `python -m pytest tests/test_mcp_function_handlers.py tests/test_mcp_response_compatibility.py tests/test_mcp_langfuse_result_status.py tests/test_answer_failure_contract.py` 실행 결과 35건 통과 확인.
- **다음 모델 전달사항**: ① `_qualification_search_error`가 `execution.result["content"]`(= `result.structuredContent.content`)만 조회하므로, 실제 운영 MCP 응답이 표준 MCP 형식(`result.content[0].text`와 `result.structuredContent`가 형제 키)이면 중첩 `isError`를 감지하지 못함 — 실제 운영 원본 응답 JSON 경로 확인 필수. ② 1회차 실패 후 2회차 성공 시에도 `client.py`에서 즉시 오류 메일 발송 및 Langfuse `FAILED` span 기록이 발생하며, 반대로 2회차 중첩 `isError` 최종 실패 시 `MCP 도구 호출` span은 `COMPLETED`로 남음. ③ `graph.py`가 `trace_callback`을 넘기지 않아 `MCP함수재시도` 트레이스가 운영 로그에 남지 않으므로 명시적 `logger.warning` 추가 권장. ④ 재시도 시 동일 `request_id` 재사용, `rp.py`(`databricks_hybrid_search`) 적용 여부 및 `content`/`text` 다중 요소 스키마도 함께 확인 필요.

### [2026-12-08 17:41] | GPT
- **작업 공간 / 브랜치**: acqsc-ax / main
- **수행 내용**: 사용자 요청으로 자격기준 재시도 구현 및 테스트를 되돌림.
- **확인 / 테스트 결과**: 대상 세 파일이 HEAD와 일치함을 확인했고 관련 테스트 34건 통과.
- **다음 모델 전달사항**: 자격기준 검색은 재시도 추가 이전 상태임.

### [2026-12-09 16:00] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: `docs/handover/07_LOCAL_TO_INTERNAL_CODE_SYNC_AND_DEPLOY.md`를 새로 작성함. 로컬 핵심 로직 수정 → sasung 메일 전송 → 사내에서 VS Code Select for Compare 비교 → 사내 코드에 맞게 수정 → 환경변수·config 설정 후 `uvicorn main:app --reload` → `/tester` 테스트 → 개발계 배포 순서를 단계별로 정리함. 코드 변경 없음.
- **확인 / 테스트 결과**: `main.py`, `app/config.py`(`Settings.from_env`, `DEFAULT_LANGFUSE_*` 상수, MCP_ID·토큰 검증), `app/api.py`의 `/tester`·`/health` 라우트, `.env.example`과 문서 내용이 맞는지 확인함. python-dotenv가 설치되어 있어 `--env-file`을 쓸 수 있음을 확인함. 문서 작업이라 pytest는 실행하지 않음.
- **다음 모델 전달사항**: 메일 주소, 배포 방식·브랜치, 개발계 주소, Secret 관리 위치, 롤백 방법은 저장소에 정보가 없어 문서에 `【사내 확인】`으로 비워 둠. 사용자에게 받아 채워야 함. `README.md`의 handover 표에는 07을 아직 연결하지 않음.

### [2026-12-09 16:06] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: 사용자 정정에 따라 `docs/handover/07_LOCAL_TO_INTERNAL_CODE_SYNC_AND_DEPLOY.md`를 다시 정리함. (1) 상단과 1장에 "로컬 코드는 실제로 작동하는 코드가 아니다"를 명시함. (2) uvicorn 실행과 `/tester` 확인을 로컬 단계에서 빼고, 사내로 옮겨 코드를 수정한 뒤 하는 단계(6장)로 옮김. (3) 메일 이름을 sasung에서 samsung으로 고침. 사내에서 수정이 많이 필요한 것이 정상이라는 점과, 사내에서 추가로 고친 내용을 WORKLOG에 기록하는 절차도 넣음.
- **확인 / 테스트 결과**: 문서에 "sasung" 표기가 남아 있지 않음을 확인함. 문서 작업이라 코드 테스트는 실행하지 않음.
- **다음 모델 전달사항**: 로컬 코드는 실행 검증본이 아니므로 "로컬에서 동작 확인 완료"로 기록하지 말 것. `【사내 확인】` 칸(samsung 메일 주소, 배포 방식·브랜치, 개발계 주소, Secret 위치, 롤백 방법)은 아직 비어 있음.

### [2026-12-09 16:08] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: 사용자 요청으로 `docs/handover/LOCAL_TO_INTERNAL_CODE_SYNC_AND_DEPLOY.md`(사용자가 07 번호를 빼고 이름을 바꾼 파일)에서 WORKLOG·AI 작업 방식 관련 내용을 지움. 2-1 작업 전, 2-4 제외 표의 WORKLOG·`.agent/`·`AGENTS.md`·`CLAUDE.md` 행, 7-3, 체크리스트, 실수 표를 "사내 수정분을 로컬 작업본에 맞춘다"는 중립 표현으로 바꿈.
- **확인 / 테스트 결과**: 문서에 WORKLOG·AGENTS·CLAUDE·.agent 표기가 남지 않았음을 grep으로 확인함. 문서 작업이라 코드 테스트는 실행하지 않음.
- **다음 모델 전달사항**: WORKLOG 방식은 사용자 개인 방식이므로 인수인계 문서에 넣지 말 것. 인수자가 AI를 어떤 형태로 쓸지는 정해지지 않음.

### [2026-12-09 16:17] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: 사용자 요청으로 `docs/handover/LOCAL_TO_INTERNAL_CODE_SYNC_AND_DEPLOY.md`에서 pytest 관련 내용을 모두 지움(2-3 로컬 확인, 메일 양식의 tests 파일, 5-2 테스트 반영·pytest 실행, 7-1 체크 항목, 체크리스트). 6-2 환경변수 절은 "사내 인수인계 문서를 참조한다"로 바꾸고, 변수 예시·`.env`/`--env-file` 방법·변수별 주의 표와 실수 표의 MCP_ID·토큰·`.env` 행을 지움. 배포 표의 Secret 관리 위치도 사내 인수인계 문서 참조로 바꿈.
- **확인 / 테스트 결과**: 문서에 pytest, tests/, env-file, MCP_ID, GENOS_ 표기가 남지 않았음을 grep으로 확인함. 문서 작업이라 코드 테스트는 실행하지 않음.
- **다음 모델 전달사항**: 사용자는 pytest를 쓰지 않으므로 인수인계 문서에 pytest 절차를 넣지 말 것. 사내 환경변수 상세는 사내 인수인계 문서에 있으므로 이 문서에는 참조만 둘 것.

### [2026-12-09 16:19] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: `docs/handover/LOCAL_TO_INTERNAL_CODE_SYNC_AND_DEPLOY.md` 2-1 작업 전 1번 항목 아래에 "인계 시점 상태" 경고를 추가함. 사내 수정분을 로컬에 매번 맞춰 두지 못해 현재 로컬 코드와 사내 코드가 같은 파일이라도 다를 수 있다는 점과, 작업 전에 사내본과 먼저 비교하라는 안내를 넣음.
- **확인 / 테스트 결과**: 문서 작업이라 코드 테스트는 실행하지 않음.
- **다음 모델 전달사항**: 로컬 코드는 사내 최신본과 다를 수 있음. 로컬 코드를 사내 기준 코드로 가정하지 말 것.

### [2026-12-09 16:26] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: 사용자가 알려준 실제 config 수정 절차로 `docs/handover/LOCAL_TO_INTERNAL_CODE_SYNC_AND_DEPLOY.md`를 고침. 6-2에 "암호화 값이 아닌 실제 값을 넣는다(복호화 서버가 내부 주소)"를 추가함. 6-3을 사내 기준 두 곳의 수정으로 바꿈: `decrypt_key`(38라인)의 `notify_bootstrap_error` 주석 처리(개발계 메일이 실제로 발송되므로), `genos_mcp_url`(274·275라인)을 외부 주소로 변경. 테스트 후 원복하고 배포한다는 경고도 넣음. 내가 추측해서 넣었던 Langfuse 상수 내용은 지움. 6-4에 기동 시 복호화 오류는 무시해도 된다는 안내, 7-1·8장 체크리스트에 구체적인 원복 항목, 9장에 관련 실수 3건을 추가함.
- **확인 / 테스트 결과**: 로컬 `app/config.py`에서 `decrypt_key`의 `notify_bootstrap_error`는 37라인, `genos_mcp_url`은 301~306라인으로 사내 줄 번호와 다름을 확인함. 그래서 문서에는 사내 기준 줄 번호와 함수 이름으로 찾으라는 안내를 같이 적음. 문서 작업이라 코드 테스트는 실행하지 않음.
- **다음 모델 전달사항**: 외부 MCP 주소 값은 사내 인수인계 문서 참조로만 적음. config 테스트용 수정은 배포 전 반드시 원복해야 함.

### [2026-12-09 16:29] | Claude
- **작업 공간 / 브랜치**: `C:\Users\user\Desktop\Project\acqsc-ax` / `main`
- **수행 내용**: 사용자 요청으로 `docs/handover/LOCAL_TO_INTERNAL_CODE_SYNC_AND_DEPLOY.md`에서 `/health` 확인 내용을 모두 지움. 6-5 기동 확인 절을 삭제하고 기존 6-6 /tester 절을 6-5로 바꿈. 흐름 요약, 배포 표, 7-2 배포 후 절차, 체크리스트, 실수 표의 `/health` 표기와 6-6 참조도 함께 고침.
- **확인 / 테스트 결과**: 문서에 health·6-6 표기가 남지 않았음을 grep으로 확인함. 문서 작업이라 코드 테스트는 실행하지 않음.
- **다음 모델 전달사항**: 사용자는 `/health` 확인을 하지 않으므로 인수인계 문서에 넣지 말 것.

### [2026-12-10 09:57] | Claude
- **작업 공간 / 브랜치**: `consultant_handover/acqsc-ax` / `ccr-72e4a631-hvl1qj`
- **수행 내용**: 별도 작업본(consultant_agent)의 FEE_POLICY·PRODUCT_GUIDE 서브에이전트를 이 저장소에 병합하고 활성화함.
  - 프롬프트: `subagents/fee-policy/v1`, `answer-generation/v1/rag/fee_policy`, `rag/product_guide`를 작업본 내용으로 교체. `subagents/product-guide/v1`은 작업본 v4 내용으로 교체(사내 v1과 같은 구성, `active.yaml`은 v1 유지, `scenarios/01_card_product_guide.md` 삭제). intent-classification은 `agents/fee_policy.md`, `agents/product_guide.md`만 작업본 것으로 교체하고 router·manifest는 그대로 둠. answer-generation `manifest.yaml`은 `scenario_answer_prompts.PRODUCT_GUIDE`에 detail 7개만 추가. `subagents/registry.yaml`에서 두 업무 enabled=true(TABLET은 false 유지).
  - product-guide manifest `card_names` 설명의 YAML 문법 오류(`\"PLATINUM\"]"` 의 따옴표 하나)를 고침. 작업본 v4 manifest에도 같은 오류가 있어 작업본 자체는 읽히지 않는 상태임.
  - 코드: `app/mcp/scenarios/fee_policy.py`, `product_guide.py` 추가. 두 파일의 답변 manifest 키를 `scenario_answer_prompts`로 바꾸고, 공통 `system_for()`가 이미 붙인 세부 지침은 다시 붙이지 않게 함. `contracts.py`의 `ScenarioRagOutputItem`에 `parameters` 필드 추가, `answers.py`에서 전달. `registry.py`에 handler 9개 등록(모두 `answer_stream_policy="guard_each_chunk"`). `fixed_responses.py`에 RAG 고정답변 7개와 FEE_POLICY 무데이터 응답 추가. `api.py`에서 상품안내 판정기 2개 등록.
  - 테스트: `test_fee_policy_scenarios.py`, `test_product_guide_scenarios.py`, `fixtures/product_guide_qa.csv` 추가(reranker 인자 제거). `test_current_configuration.py` 활성 집합, `test_scenario_answer_prompts.py` 문구 변경과 등록·중복 방지 확인 추가.
  - 문서: `01_SYSTEM_AND_REQUEST_FLOW.md`, `10_SCENARIO_CATALOG.md`(두 업무 절 재작성), `handover/01`, `README.md` 갱신. `handover/07_FEE_POLICY…`, `08_PRODUCT_GUIDE…` 추가.
- **확인 / 테스트 결과**: 로컬 전체 테스트 491 passed, 21 failed. 실패 21건은 작업 전에도 실패하던 테스트이며, 새로 실패한 테스트는 없음. 이번에 옮긴 두 업무 테스트는 110 passed, 1 skipped(MCP_server 연동). 사내 MCP·GenOS 연동과 `/tester`는 확인하지 못함.
- **다음 모델 전달사항**: 사내 MCP에 `search_card_product`, `databricks_search_vdb`, `get_recruiter_info`가 있어야 함. `fee_policy.py` 상단 문서번호가 사내 값과 같은지 확인 필요. `agents/fee_policy.md`를 작업본 것으로 교체하면서 기존 분류 규칙(점수 반영 시점, 수수료 다 나와, 일반 수수료기준, 효율 수수료 차월 등)이 빠졌으므로 사내 `/tester`로 PERFORMANCE_FEE·FEE_POLICY 경계를 확인할 것. `SubagentPromptLoader`가 manifest에 없는 md도 붙이므로 product-guide v1의 `card_name_retry.md`, `benefit_relevance.md`가 서브에이전트 분류 프롬프트에도 들어감(작업본과 같은 동작). RAG 고정답변 NO_DOCUMENTS 문구는 작업본 것을 씀. QUALIFICATION·RP처럼 `MCP_NO_DATA_MESSAGE`로 맞출지는 정해지지 않음.

### [2026-12-10 11:03] | Claude
- **작업 공간 / 브랜치**: `consultant_handover/acqsc-ax` / `ccr-72e4a631-hvl1qj`
- **수행 내용**: 별도 작업본(consultant_agent)의 TABLET 서브에이전트를 병합하고 활성화함. 이로써 6개 업무가 모두 enabled=true임.
  - 프롬프트: `subagents/tablet/v1/system.md`, `answer-generation/v1/rag/tablet/tablet_issue.md`, `intent-classification/v1/agents/tablet.md`를 작업본 것으로 교체(사용자 결정). answer-generation manifest는 TABLET_ISSUE가 이미 등록돼 있어 바꾸지 않음. `subagents/registry.yaml`에서 TABLET enabled=true.
  - 코드: `app/mcp/scenarios/tablet.py` 추가(수정 없음, `context.system_prompt`를 그대로 씀). `registry.py`에 `TABLET_ISSUE` 등록(`guard_each_chunk`). `fixed_responses.py`에 RAG 고정답변 2개, 고정답변 3개(GREETING_MESSAGE_CONFIRMATION, PASSWORD_CHANGE, PASSWORD_RESET), TABLET_ISSUE 무데이터 응답 추가. PASSWORD_RESET은 사용자 지정 문구: 기본·10·12 "비밀번호 초기화는 지점으로 문의 부탁드립니다.", 13 "로그인 화면에서 '비밀번호 초기화'버튼을 눌러서 진행해주세요".
  - 테스트: `test_tablet_scenarios.py` 추가(reranker 인자 제거, PASSWORD_RESET 문구 기대값을 새 문구로 바꿈). `test_current_configuration.py` 활성 집합에 TABLET 추가.
  - 문서: `01_SYSTEM_AND_REQUEST_FLOW.md`, `10_SCENARIO_CATALOG.md`(TABLET 절), `handover/01`, `README.md` 갱신, `handover/09_TABLET_SCENARIO_TO_ANSWER.md` 추가.
- **확인 / 테스트 결과**: 로컬 전체 테스트 507 passed, 21 failed. 실패 21건은 작업 전에도 실패하던 테스트이며, 새로 실패한 테스트는 없음. 태블릿 테스트는 16 passed. 사내 MCP·`/tester`는 확인하지 못함.
- **다음 모델 전달사항**: 작업본에서는 `tablet_issue.md`가 실행 경로에 연결되지 않았지만 이 저장소에서는 `system_for()`로 연결되므로, 사내 `/tester`로 FAQ 원문 그대로 답하는지 확인할 것. `agents/tablet.md` 교체로 "접수번호로 실제 접수·심사 상태 조회 → PERFORMANCE_FEE ACCESS_RESTRICTION" 규칙이 빠짐. TABLET·PRODUCT_GUIDE 서브에이전트 프롬프트의 `UNSUPPORTED` 지시는 이 저장소 출력 스키마(MATCHED만 허용)와 맞지 않음(사용자가 작업본 기준 유지로 결정). 유치조직구분코드는 api.py에서 일반이 11로 만들어지며, 11은 PASSWORD_RESET 매핑에 없어 기본 문구로 처리됨. `tablet_issue.md`가 가리키는 「특수 케이스」 절과 도구는 파일·코드에 없음(내부망 원문 그대로).

### [2026-12-10 15:00] | Claude
- **작업 공간 / 브랜치**: consultant_handover / ccr-72e4a631-hvl1qj
- **수행 내용**:
  - `app/mcp/scenarios/tablet.py`를 내부망 코드로 교체 완료. 사용자가 올린 1~63행(a06343e)에 사진으로 받은 64~474행을 줄 번호 그대로 이어 붙였다(tablet_document_search 1·2차 payload, tablet_document_character_count, tablet_second_search_decision, tablet_rag_output, preprocess_tablet_documents, _filter_tablet_documents, _tablet_batch_query, _stream_tablet_answer, _message_content_text).
  - 1~63행 오타 2곳만 수정: 54행 문서번호 문자열 닫는 따옴표 누락(SyntaxError), 57행 `TABLET_ANSWERABILITY_CHECK_ENABLES` → `..._ENABLED`(232행 사용 이름과 맞춤). 값(False)은 그대로.
  - `app/mcp/scenarios/helpers.py`에 `html_to_markdown()` 추가(내부망 helpers 구현이 없어 표준 라이브러리로 새로 작성).
  - `registry.py` TABLET_ISSUE rag_output_handler를 `tablet.tablet_rag_output`(code `tablet.tablet_rag_output.v1`)로 변경.
  - `tests/test_tablet_scenarios.py`를 내부망 동작 기준으로 재작성(1·2차 payload, 2차 판단, 점수 임계값, answerability 스위치, 스트림).
  - 문서: `docs/handover/09_TABLET_SCENARIO_TO_ANSWER.md` TABLET 전용 절(흐름·검색 인자·2차 검색·전처리·점수 필터·답변·로그·변경 위치) 갱신, `docs/10_SCENARIO_CATALOG.md` handler 이름 갱신.
- **확인 / 테스트 결과**: `import app.api` 정상. 태블릿 테스트 17건 통과. 전체 테스트 508 passed / 21 failed — 실패 21건은 작업 전 기준선과 동일(신규 실패 없음). 내부 MCP·GenOS 실제 호출은 미검증.
- **다음 모델 전달사항**:
  - graph `_apply_rag_batch_second_search()`는 아직 QUALIFICATION·RP만 처리한다. TABLET 2차 검색을 쓰려면 이 분기에 `tablet.tablet_second_search_decision` / `tablet.tablet_document_character_count`를 추가해야 한다(미반영).
  - `preprocess_tablet_documents()`는 result None일 때 `0`을 반환해 이후 필터에서 TypeError가 난다(내부망 코드 그대로 유지).
  - `_stream_tablet_answer()`는 documents[0]의 content만 LLM에 넣는다. 2차(chunk 30건)를 연결하면 나머지 chunk가 빠진다.
  - tablet.py의 `_NO_DOCUMENTS_ANSWER`/`_NOT_ANSWERABLE_ANSWER`와 fixed_responses.py의 TABLET RAG·무데이터 문구가 서로 다르다.
  - `split_text` import는 사용되지 않음(내부망 그대로).

### [2026-12-10 16:00] | Claude
- **작업 공간 / 브랜치**: consultant_handover / ccr-72e4a631-hvl1qj
- **수행 내용**:
  - `app/mcp/scenarios/fee_policy.py` 1~812행(파일 docstring부터 `_document_type()`까지)을 사용자가 보낸 내부망 사진 기준으로 맞춤. 813행 이후(카드 행 선택·전처리·RAG output·스트리밍)는 아직 사진을 받지 못해 기존 코드 유지.
  - 바뀐 점: `perf_counter`·`collect_llm_usage` import 추가, 판매가능 상품 문서번호 `ULD_2026000241…` → `ULD_2026000217…`(일반/제휴/복합 1·2·3), `dense_weight` 문자열 "0.5" → 실수 0.5, `top_k` 문자열 → 정수 1, `get_recruiter_info` arguments에서 bearerToken 제거, 유치조직 판정·모집인정보 반환·문서 검색 시작/반환 로그를 `[SUBAGENT] [MCP]` 형식 + 소요시간으로 교체, `fee_policy_document_search()`의 `조회 분기 판정` 로그 제거, `_result_rows()`가 결과 없음일 때 `0` 반환(내부망 그대로).
  - 내부망 1~812행에 없는 `ANSWER_PROMPT_MANIFEST_KEY` 상수를 제거하고, 813행 이후 사용처는 문자열 `"scenario_answer_prompts"`로 바꿈.
  - `tests/test_fee_policy_scenarios.py` top_k 기대값을 정수로 변경. `docs/handover/07_FEE_POLICY_SCENARIO_TO_ANSWER.md` 문서번호·인자·bearerToken·로그 안내 갱신.
- **확인 / 테스트 결과**: 사진의 함수·상수 시작 줄 번호(69, 150, 262, 341, 413, 631, 683, 757, 810 등)가 모두 일치. FEE_POLICY 테스트 45건 통과. 전체 508 passed / 21 failed — 실패는 작업 전 기준선과 동일.
- **다음 모델 전달사항**:
  - fee_policy.py 813행 이후 내부망 사진을 받으면 같은 방식으로 이어 맞출 것.
  - `_result_rows()`가 `0`을 돌려주면 `_labeled_rows()`(for 문)와 `_resolve_item_rows()`에서 TypeError가 난다. 결과 None은 보통 앞 단계에서 걸러지지만 확인 필요.
  - 사진 3장(83~125행)은 흐려서 판매가능 상품 문서번호 `ULD_20260002170000000001~3_00`의 자릿수를 사용자에게 재확인 받을 것.

### [2026-12-10 06:10] | Claude
- **작업 공간 / 브랜치**: consultant_handover / ccr-72e4a631-hvl1qj
- **수행 내용**:
  - `app/mcp/scenarios/fee_policy.py` 813~1412행(카드 행 선택 → `_resolve_item_rows` → 문서 전처리 → `fee_policy_document_rag_output` → `_stream_fee_policy_answer` → `_message_content_text`)을 내부망 사진 그대로 옮김. 이로써 파일 전체(1412행)가 내부망과 같은 줄 구성.
  - 바뀐 점: `fee_policy_answer_system_prompt()`·`fee_policy_detail_prompts()` 제거(시스템 프롬프트는 `context.system_prompt` 그대로 사용), `select_card_rows()`의 로그·토큰 수집 제거, 미확인 카드 안내 문구의 카드명 인용을 백틱으로, 고정답변·답변가능성 판단 로그를 `[ANSWER]` 형식 + 소요시간으로, human 메시지에 현재 요청 사용자 정보 추가, 답변 스트리밍에 `collect_llm_usage()` 토큰 로그와 `finally` 종료 로그 추가.
  - 테스트: `test_fee_policy_scenarios.py`의 `AnswerPromptTests`를 "context.system_prompt를 그대로 쓴다" 확인으로 교체, 미확인 카드 문구 기대값을 백틱으로 변경. `test_scenario_answer_prompts.py`의 중복 방지 테스트에서 제거된 함수 대신 `system_for()` 결과에 지침이 한 번만 들어가는지 확인.
  - 문서: `docs/handover/07_FEE_POLICY_SCENARIO_TO_ANSWER.md` 시스템 프롬프트·human 메시지·로그 설명 갱신.
- **확인 / 테스트 결과**: 사진의 줄 번호(814, 817, 845, 846, 860, 882, 914, 948, 979, 999, 1010, 1019, 1028, 1121, 1176, 1179, 1192, 1283, 1393, 1401, 1412)가 모두 일치. `import app.api` 정상. 전체 507 passed / 21 failed — 실패 21건은 작업 전 기준선과 동일.
- **다음 모델 전달사항**:
  - `_result_rows()`가 결과 없음일 때 `0`을 반환하면 `_resolve_item_rows()`의 리스트 컴프리헨션에서 TypeError가 난다. 현재는 `fee_policy_document_rag_output()`이 result None을 먼저 걸러 실제로는 타지 않음.
  - `_stream_fee_policy_answer()` finally 로그의 인자 들여쓰기가 어긋나 있으나 동작에는 영향 없음(내부망 그대로).
  - 판매가능 상품 문서번호 `ULD_2026000217…` 자릿수는 사용자 재확인 대기.

### [2026-12-10 06:30] | Claude
- **작업 공간 / 브랜치**: consultant_handover / ccr-72e4a631-hvl1qj
- **수행 내용**:
  - `app/graph.py` `_apply_rag_batch_second_search()`에 내부망 사진대로 TABLET 분기 추가: 대상 집합에 `"TABLET"` 추가, `elif agent_code == "TABLET"`에서 `tablet.tablet_second_search_decision()` / `tablet.tablet_document_character_count` 사용, import에 `tablet` 추가.
  - `docs/handover/09`, `07`의 2차 검색 연결 설명 갱신.
  - 사용자 확인: 판매가능 상품 문서번호 `ULD_2026000217…` 맞음.
- **확인 / 테스트 결과**: `import app.api` 정상. 전체 507 passed / 21 failed — 실패는 작업 전 기준선과 동일.
- **다음 모델 전달사항**:
  - 내부망 사진에서 이 함수의 재검색 판단 로그는 `[SUBAGNET] [MCP] 재검색 판단 | 에이전트 : %s | 본문글자수 : %d | 임계값 : %d | 1차전체성공 : %s | 이미2차 : %s | 재검색 : %s` 한 줄 형식으로 바뀌어 있으나, 인자 부분(1229행 이후)이 사진에 없어 반영하지 않음. 이 함수 1225행 이후 사진을 받으면 로그를 맞출 것.
  - `_stream_tablet_answer()`는 documents[0]만 쓰므로 2차(chunk 30건) 결과 중 첫 chunk만 답변에 들어간다.

### [2026-12-10 06:50] | Claude
- **작업 공간 / 브랜치**: consultant_handover / ccr-72e4a631-hvl1qj
- **수행 내용**:
  - `app/mcp/scenarios/product_guide.py` 56~857행을 내부망 사진 기준으로 맞춤(1~55행은 사용자 확인상 동일). 858행 이후는 사진을 받기 전이라 기존 코드 유지.
  - 바뀐 점: `perf_counter`·`collect_llm_usage` import, `_ANSWER_HINT_PARAMETERS`에 `card_brand` 추가, `ANSWER_PROMPT_MANIFEST_KEY` 주석 문구, `product_guide_card_search()` 로그를 `[SUBAGENT] [MCP]` 형식으로 바꾸고 1차·재조회 반환 로그를 새 함수 `_log_search_return()`으로 남김(재조회 실패 경고 로그 제거), `_retry_card_title()`에 후보 판정 소요시간 로그 추가·판정 제목이 후보에 없을 때 경고 로그 제거, `product_search_payload()`가 `{"data": [결과]}` 형태를 풀어서 읽음.
  - `docs/handover/08_PRODUCT_GUIDE_SCENARIO_TO_ANSWER.md` 1차 조회·재조회 로그 설명과 `product_search_payload` 설명 갱신.
- **확인 / 테스트 결과**: 사진의 줄 번호(57, 82, 192, 203, 222, 338, 360, 366, 389, 392, 394, 416, 438, 462, 468, 559, 590, 611, 668, 675, 685, 700, 726, 771, 801, 807, 821, 843, 857)가 모두 일치. `import app.api` 정상. 전체 507 passed / 21 failed — 실패는 작업 전 기준선과 동일.
- **다음 모델 전달사항**:
  - product_guide.py 858행 이후 사진을 받으면 이어서 맞출 것. 현재 `collect_llm_usage`는 import만 되어 있고 아직 쓰이지 않음(뒷부분에서 쓰일 것으로 보임).
  - 내부망 `_log_search_return()` 정의 앞뒤에 빈 줄이 하나뿐(PEP8 두 줄 아님) — 사진 그대로 둠.

### [2026-12-10 07:20] | Claude
- **작업 공간 / 브랜치**: consultant_handover / ccr-72e4a631-hvl1qj
- **수행 내용**:
  - `app/mcp/scenarios/product_guide.py` 858~1724행을 내부망 사진 기준으로 맞춤. 이로써 파일 전체(1724행)가 내부망과 같은 줄 구성.
  - 바뀐 점: 혜택 관련성 판정·반영, 묶음 판정, 본문 제한, 검색 카드명 확인, 결과 가공, 고정답변 로그를 `[ANSWER] ... | 에이전트=PRODUCT_GUIDE` 한 줄 형식으로 교체. 본문 없는 혜택 경고·묶음 일부 실패 경고·카드 수 제한 경고·조회 결과 사용 불가 오류 로그 제거. `_filter_irrelevant_benefits()`에 판정 소요시간 로그 추가. `product_guide_answer_prompt()`에서 `base_system_prompt` 인자 제거, 중복 방지는 `_stream_product_guide_answer()`에서 "합친 규칙이 system_prompt 에 그대로 있으면 붙이지 않음"으로 바꿈. `_stream_product_guide_answer()`에서 LLM 없을 때의 테스트용 대체 답변 제거(RuntimeError), 빈 응답 검사·`collect_llm_usage()` 토큰 로그·종료 로그 추가.
  - 테스트: `test_scenario_answer_prompts.py`의 중복 방지 테스트를 새 함수 시그니처에 맞게 수정(세부 시나리오 하나일 때 포함 확인).
  - 문서: `docs/handover/08_PRODUCT_GUIDE_SCENARIO_TO_ANSWER.md` 로그·프롬프트 결합 설명 갱신.
- **확인 / 테스트 결과**: 사진의 줄 번호(892, 900, 914, 1000, 1032, 1063, 1080, 1125, 1136, 1159, 1162, 1188, 1228, 1282, 1310, 1316, 1367, 1390, 1420, 1439, 1505, 1538, 1562, 1612, 1618, 1644, 1706, 1713, 1724)가 모두 일치. `import app.api` 정상. 전체 505 passed / 23 failed — 기준선 21건 외에 새 실패 2건(`test_product_guide_scenarios.py`의 `test_all_chunks_failing_caps_cards_and_sends_no_card_list`, `test_a_failed_judgement_keeps_the_result_but_drops_search_notes`).
- **다음 모델 전달사항**:
  - 새 실패 2건은 내부망 코드의 실제 버그 때문이다: 판정 묶음이 모두 실패하면 `matched`가 None인데 `_filter_irrelevant_benefits()` 판정 로그가 `len(matched)`를 먼저 계산해 TypeError. 사용자 결정 전까지 내부망 코드 그대로 둠(고치면 `len(matched or ())`).
  - 세부 시나리오가 둘 이상인 PRODUCT_GUIDE 요청은 `system_for()`가 detail별 제목을 끼워 넣어 포함 검사가 실패하므로 답변 규칙이 system prompt에 두 번 들어간다.
  - `split_text` import는 이제 쓰이지 않음(내부망 그대로).

### [2026-12-11 09:23] | Claude
- **작업 공간 / 브랜치**: consultant_handover / ccr-72e4a631-hvl1qj
- **수행 내용**: TABLET·FEE_POLICY·PRODUCT_GUIDE 서브에이전트 동작 점검만 수행(코드 변경 없음). 사용자 결정: `_filter_irrelevant_benefits()`의 `len(matched)` 버그는 내부망과 같게 두고 고치지 않음.
- **확인 / 테스트 결과**:
  - `import app.api` 정상. `prompts/subagents/registry.yaml`에서 세 에이전트 enabled, `SubagentPromptLoader().load_all()`로 세 번들 로드, `_create_output_model()` 스키마 생성 정상.
  - manifest의 prompt_files·`card_name_retry.md`·`benefit_relevance.md`, answer-generation의 detail 프롬프트 10개, `rag/fee_policy/card_row_selection.md` 모두 존재.
  - registry 연결: TABLET_ISSUE·FEE_CONVERSION_CRITERIA·PRODUCT_GUIDE 8개 detail 모두 handler+rag_output 등록. TABLET 고정답변 3개(GREETING_MESSAGE_CONFIRMATION, PASSWORD_CHANGE, PASSWORD_RESET)는 fixed_responses에 등록. 마스터 intent-classification에 세 에이전트 포함.
  - 관련 테스트 7개 파일: 152 passed / 10 failed. 실패 중 8건은 기존 기준선(PERFORMANCE_FEE·RP·action resume 관련), 2건은 위 내부망 버그(PRODUCT_GUIDE 판정 묶음 전부 실패 경우).
- **다음 모델 전달사항**: 남은 알려진 한계 — (1) PRODUCT_GUIDE 혜택 판정 LLM 묶음이 모두 실패하면 TypeError로 해당 답변 실패, (2) PRODUCT_GUIDE detail 2개 이상이면 답변 규칙이 system prompt에 중복, (3) TABLET 답변은 documents[0]만 사용. 모두 내부망과 동일하게 유지.

### [2026-12-11 09:48] | Claude
- **작업 공간 / 브랜치**: consultant_handover / claude/tablet-subagent-scenarios (master에서 새로 분기)
- **수행 내용**: 내부망 사진 기준으로 TABLET 서브에이전트 시나리오 프롬프트 3개를 그대로 옮김.
  - `prompts/subagents/tablet/v1/scenarios/01_tablet_issue.md` (116행): 선택 범위 7개 유형, 혼동하기 쉬운 경우, 대표 질문, 선택하지 않는 범위, 파라미터.
  - `02_greeting_message_confirmation.md` (39행), `03_password_management.md` (38행).
- **확인 / 테스트 결과**: 사진의 줄 번호(01: 16·34·46·63·83·97·108·116, 02: 9·20·29·38, 03: 12·22·29·34·38)와 일치. TABLET 번들 로드·스키마 생성 정상. `test_tablet_scenarios.py`, `test_current_configuration.py`, `test_scenario_answer_prompts.py`: 33 passed / 6 failed — 실패 6건은 모두 기존 기준선(PERFORMANCE_FEE·RP).
- **다음 모델 전달사항**: 01의 93행 `"DB I/O ACCESS ERROR"` 따옴표 형태는 사진이 흐려 추정함. master에는 아직 합치지 않음.

### [2026-12-11 09:52] | Claude
- **작업 공간 / 브랜치**: consultant_handover / claude/tablet-subagent-scenarios
- **수행 내용**: 사용자 요청으로 `prompts/subagents/{product-guide,tablet,fee-policy}/v1/manifest.yaml`의 모든 detail `recommended_questions`를 `[]`로 변경(PRODUCT_GUIDE 8개, TABLET 4개, FEE_POLICY 1개). 질문 항목 외 다른 줄은 변경 없음.
- **확인 / 테스트 결과**: YAML 파싱 시 13개 detail 모두 빈 배열. `create_recommended_question_registry()` 정상 생성(빈 배열 허용). 전체 테스트 505 passed / 23 failed — 직전과 동일(기준선 + PRODUCT_GUIDE 내부망 버그 2건).
- **다음 모델 전달사항**: 이 세 에이전트 답변에는 추천 질문이 붙지 않는다. master에는 아직 합치지 않음.

### [2026-12-11 10:02] | Claude
- **작업 공간 / 브랜치**: consultant_handover / claude/tablet-subagent-scenarios
- **수행 내용**: 내부망 사진 기준으로 마스터 의도분석 에이전트 프롬프트 3개를 그대로 옮김.
  - `prompts/intent-classification/v1/agents/tablet.md` (55→72행): 긴 줄을 사진대로 나누고, 선택하지 않는 경우에 "`태블릿` 없이도 TABLET" 표현 목록(62~70행)과 카드명+발급 옵션 구분(71~72행) 추가.
  - `fee_policy.md` (64→93행): 대상 없는 일반 수수료 질문은 PERFORMANCE_FEE(35~38행), RP 현재 점수 조회는 PERFORMANCE_FEE(40~45, 71~72행), 실제 데이터 조회 문구, 판매 가능 여부 표현·`수수료 다 줘?`·`알피` 규칙(85~93행) 추가.
  - `product_guide.md` (46→58행): 카드명+브랜드·발급 옵션은 PRODUCT_GUIDE, 카드명+실적기준·할인 기준도 PRODUCT_GUIDE(51~58행) 추가.
- **확인 / 테스트 결과**: 사진의 줄 번호(tablet 14·30·44·49·62·71·72, fee_policy 30·40·47·66·71·85·89·90·93, product_guide 27·35·37·44·51·56·58)와 일치. 전체 테스트 505 passed / 23 failed — 직전과 실패 목록 동일.
- **다음 모델 전달사항**: fee_policy.md 37행 "일반 수수료 FAQ 문의"의 FAQ는 사진이 흐려 추정함. master에는 아직 합치지 않음.

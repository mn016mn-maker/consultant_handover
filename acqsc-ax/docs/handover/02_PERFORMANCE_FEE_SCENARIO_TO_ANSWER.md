# 02. 실적·수수료 조회와 답변 인수인계

기준일: 2026-11-19. 현재 로컬 코드 기준이다. `test_tool`과 예시 파라미터가 남은 경로는 운영 연동 완료로 기술하지 않는다. 공통 흐름은 [01](01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md), 실패 관측은 [05](05_ERROR_WARNING_CRITICAL_LOGGING.md), 메일은 [06](06_BUSINESS_EMAIL_ALERT_POLICY.md)을 참고한다.

## 목차

- [1. 업무 범위와 책임](#1-업무-범위와-책임)
- [2. 주요 수정 위치](#2-주요-수정-위치)
- [3. 조회 detail별 실제 실행](#3-조회-detail별-실제-실행)
- [4. 실적 종합조회 입력 계약](#4-실적-종합조회-입력-계약)
- [5. 복합환산의 선조회와 코드별 페이지](#5-복합환산의-선조회와-코드별-페이지)
- [6. 자동 pagination과 사용자 NEXT_PAGE의 차이](#6-자동-pagination과-사용자-next_page의-차이)
- [7. output context와 데이터 계약](#7-output-context와-데이터-계약)
- [8. 폐기 환산실적·회입수수료 집계의 현재 상태](#8-폐기-환산실적회입수수료-집계의-현재-상태)
- [9. 정렬·표시를 변경하는 원칙](#9-정렬표시를-변경하는-원칙)
- [10. 데이터 답변 LLM](#10-데이터-답변-llm)
- [11. 고정답변과 무데이터](#11-고정답변과-무데이터)
- [12. 고객 정보 접근 제한](#12-고객-정보-접근-제한)
- [13. 원천징수 팩스 잠재 경로](#13-원천징수-팩스-잠재-경로)
- [14. 장애 조사 순서](#14-장애-조사-순서)
- [15. 인수 테스트 목록](#15-인수-테스트-목록)
- [16. 마스터코드 정제·집계의 계약 확인 예시](#16-마스터코드-정제집계의-계약-확인-예시)
- [17. 집계 검산 사례](#17-집계-검산-사례)
- [상세 로그 삽입 가이드 — 기존 설명 복원 및 현행화](#상세-로그-삽입-가이드--기존-설명-복원-및-현행화)
  - [단계별 logger.info 삽입 가이드](#단계별-loggerinfo-삽입-가이드)
- [폐기 집계가 비는 경우의 로그 삽입과 해석](#폐기-집계가-비는-경우의-로그-삽입과-해석)
  - [숫자·정렬 문제를 재현하는 최소 입력](#숫자정렬-문제를-재현하는-최소-입력)
- [부록 A. 현재 manifest와 Python 연결 대조표](#부록-a-현재-manifest와-python-연결-대조표)
- [부록. 함수 탐색 지도](#부록-함수-탐색-지도)

## 1. 업무 범위와 책임

PERFORMANCE_FEE는 로그인한 모집인 본인의 실적·점수·건수·수수료·공제 등을 조회하거나 전용 고정안내를 제공한다. 공식 수수료율·인정 조건의 문서 설명은 FEE_POLICY와 구분한다. 고객별 상세정보·타 모집인 정보 요구는 접근 제한 detail로 보낸다.

전체 흐름은 다음과 같다.

```text
마스터 PERFORMANCE_FEE
→ manifest 기반 matches/parameters
→ 고정답변 등록 확인
→ 실행 handler의 도구명·인자 구성
→ context.call / paginate / combine_results
→ output_handler의 그리드 정제·집계·표
→ answer_handler의 detail별 데이터 근거 LLM
→ DATA_GROUNDED / NO_DATA / NOT_ANSWERABLE
→ 공통 OUTPUT 검사와 SSE
```

호출 인자, 집계, 화면 표시, 자연어 답변은 별도 책임이다. formatter를 바꾼다고 MCP 조회 범위가 달라지지 않으며 프롬프트만 바꿔도 외부 도구가 구현되는 것은 아니다.

## 2. 주요 수정 위치

| 위치 | 역할 |
|---|---|
| [performance-fee system](../../prompts/subagents/performance-fee/v1/system.md) | 전체 분류 경계 |
| [manifest](../../prompts/subagents/performance-fee/v1/manifest.yaml) | scenario/detail/parameters/추천질문 |
| [시나리오 지침](../../prompts/subagents/performance-fee/v1/scenarios) | 업무별 분류·접근 제한 |
| [performance_fee.py](../../app/mcp/scenarios/performance_fee.py) | 입력·실행·output·answer 함수 |
| [registry.py](../../app/mcp/scenarios/registry.py) | 실제 handler 연결 |
| [scenario_runtime.py](../../app/mcp/scenario_runtime.py) | 원장·pagination·체크포인트·집계 |
| [client.py](../../app/mcp/client.py) | HTTP·공통 식별자·오류/1001 정규화 |
| [fixed_responses.py](../../app/subagents/fixed_responses.py) | 고정안내·무데이터 |
| [답변 프롬프트](../../prompts/answer-generation/v1/rag/performance_fee) | 정제 데이터 설명 방식 |

## 3. 조회 detail별 실제 실행

| detail | 함수 / step | 호출 형태 | 기간 미입력 시 현재 구현 |
|---|---|---|---|
| PERFORMANCE_SUMMARY_TOTAL | performance_summary_total / PERFORMANCE_SUMMARY | performance_get_summary 1회 | 당월 |
| COMPOSITE_CONVERSION_SCORE | composite_conversion_score | 목록 선조회 → 코드별 전체 페이지 → combine | 당월 |
| COMPOSITE_CONVERSION_EXCLUDED | composite_conversion_excluded / EXCLUDED_PAGES | 자동 paginate | 당월 |
| UNREGISTERED_MEMBER_SUMMARY | unregistered_member_summary / UNREGISTERED_SUMMARY | test_tool 1회 | 당월 |
| DISPOSAL_FEE_SUMMARY | disposal_fee_summary / DISPOSAL_SUMMARY | test_tool 1회 | 전월 |
| FEE_ITEM_DETAILS | fee_item_details / FEE_ITEMS | test_tool 1회 | 전월 |
| WITHHOLDING_TAX | withholding_tax | 함수는 존재하나 고정안내 우선 | 함수 자체는 전년도 |
| WITHHOLDING_TAX_FAX_SEND | withholding_tax_fax_send | 함수/action은 존재하나 고정안내 우선 | 함수 자체는 전년도 |

기간은 helper의 month_value/month_and_reference_date와 subagent의 명시 월 후처리까지 함께 확인한다. 이 handler들은 date.today()를 사용하므로 서버 OS 날짜와 한국 날짜 차이를 점검할 필요가 있다. 자격기준의 ZoneInfo 날짜 계산과 동일한 구현은 아니다.

## 4. 실적 종합조회 입력 계약

`performance_summary_total`은 다음 arguments를 만든다.

| key | 원천 |
|---|---|
| bearerToken | 현재 request_context.access_token |
| arOgDvC | request_context.recruitment_org_type_code |
| clWkYm | 계산한 마감월 |
| bsdt | 기준일 |
| atrRgno | context.employee_id |
| session_id / employee_id | 공통 MCP 실행기에서 추가 |

사용자 문장 속 사번을 임의로 실제 조회 사번에 덮어쓰지 않는다. 실제 인증 사용자는 API에서 확정한다. 개발 도구명을 교체할 때 argument 이름뿐 아니라 result envelope·business code·output 파서까지 함께 검증한다.

## 5. 복합환산의 선조회와 코드별 페이지

첫 `COMPOSITE_SCORE_PARAMETERS` 호출로 코드 목록을 얻는다. 현재 도구명은 test_tool이며 param1/param2를 전달한다. 선조회 실패면 즉시 terminal로 반환한다. `_composite_score_parameter_rows`에서 코드/코드명을 정규화하고 개발용 override가 있는 경우 해당 경로도 확인한다.

각 코드는 `COMPOSITE_SCORE_PAGES_0000`처럼 인덱스 기반 step을 사용한다. code 문자열에 특수문자가 있어도 추적 ID가 깨지지 않도록 하기 위함이다. 코드마다 context.paginate를 실행하고 max_pages=1000, error_policy=continue를 사용한다.

continue는 모든 오류를 무시한다는 뜻이 아니다. 한 코드의 NO_DATA 때문에 다른 코드를 포기하지 않도록 하고, succeeded=false/outcome=ERROR/disabled/error가 확인되면 handler가 그 결과를 반환한다. 마지막 코드 결과만 반환하지 않고 `COMPOSITE_SCORE_DETAILS`로 합친다. 전체가 1001이면 최종도 NO_DATA가 되도록 집계한다.

마스터코드 정규화의 공통 진입점은 `parameters_from_lookup`다. 실제 응답 구조 변경 시 `_normalize_lookup_codes`까지 확인한다. 단순히 raw_result가 코드 배열이라고 가정하지 않는다.

## 6. 자동 pagination과 사용자 NEXT_PAGE의 차이

실적의 `context.paginate`는 하나의 요청 안에서 다음 키가 끝날 때까지 자동 호출한다. RP 아파트의 NEXT_PAGE는 한 페이지 답변 뒤 사용자 승인을 받는 별도 흐름이다.

`_all_next_key_arguments`가 다음 키를 수집하고 runtime이 반복·종료를 관리한다. runtime의 max_pages는 1~1000이다. 상한에 도달하면 execution 메타데이터의 truncated/stopReason을 확인한다. 부분 집계가 정상 전체 집계로 오인되지 않게 한다.

output은 공통 항목과 그리드를 나누어 읽는다. 여러 페이지의 반복 합계 행까지 더하면 중복 집계된다. 원장의 체크포인트 재사용과 새 호출도 구분해야 한다. 재개 시 무효화해야 하는 step은 action의 invalidate_step_codes 계약을 사용한다.

## 7. output context와 데이터 계약

output_handler에는 raw_result, data_items(), execution, workflow_results와 parameters 등이 제공된다. `results_for(step_code)`로 특정 선행 결과를 찾을 수 있다. 모든 원장을 순서만으로 해석하지 말고 안정적인 step_code와 성공 상태를 확인한다.

`extract_paged_grid_data(context)`는 다음을 반환한다.

```python
{
    "commonItems": [...],  # 첫 페이지 공통 항목
    "gridRows": [...],     # 모든 페이지 no1Grid를 행 dict로 펼침
    "pageCount": ...,
}
```

no1Grid의 내부 objId/objVal 필드를 딕셔너리로 만들고 `_page`를 붙인다. nextkey와 gridct는 화면 공통 데이터에서 제외한다. `_function_call.index`는 페이지 식별에 쓰인다. 실제 응답에서 그리드 이름·중첩 구조가 바뀌면 `_flatten_grid_field_rows`와 이 함수를 함께 수정한다.

## 8. 폐기 환산실적·회입수수료 집계의 현재 상태

중요: `disposal_fee_summary_output`에는 마스터코드 기반 집계가 구현되어 있지만, `disposal_fee_summary`는 현재 `DISPOSAL_SUMMARY` 1회만 호출한다. `DISPOSAL_MASTER_CODES` 선조회와 paginate를 자동 실행하는 코드가 이 handler에 연결되어 있지는 않다. output만으로 선조회가 생기지 않는다.

output은 성공한 DISPOSAL_MASTER_CODES 결과를 찾고 parameters_from_lookup으로 정제한다. 코드명이 있는 코드만 code_names/totals 대상으로 만든다.

| 그리드 필드 | 집계 |
|---|---|
| trnCausDvC | 마스터 code와 매칭 |
| 행 1개 | 해당 코드 건수 +1 |
| dsuTrnCvtPc | 점수 합계 |
| trnFe | 수수료 합계 |

숫자는 쉼표를 제거하고 빈 값은 0으로 간주한 뒤 Decimal로 계산한다. 유효하지 않은 숫자 문자열은 변환 오류가 될 수 있다. 모르는 코드의 행은 집계에서 제외한다.

표는 코드명/건수/점수/수수료 네 컬럼이다. `if count or score or fee`로 세 값이 모두 0인 코드만 제외한다. 점수와 수수료가 0이어도 실제 행 한 개가 있으면 count=1이므로 남는다. 현재 코드에는 수수료 내림차순 정렬이나 `건/점/원` 접미어 formatting이 반영되어 있지 않다. 대화 중 예시로 제시한 코드를 실제 구현과 혼동하지 않는다.

lookup과 그리드가 없고 비집계 결과이면 기존 2컬럼 output으로 fallback한다. 반면 그리드가 있는데 lookup이 없다면 code_names가 비어 집계 표가 비어질 수 있다. 운영 연결 시 반드시 선조회 성공 결과와 동일 step_code를 전달해야 한다.

## 9. 정렬·표시를 변경하는 원칙

집계 단계에는 Decimal/int를 유지한다. 숫자 기준 정렬 후 표시용 문자열을 만든다. `1,000원` 같은 문자열을 먼저 만든 뒤 정렬하면 숫자 순서가 깨진다. 단위를 붙일 때 LLM에 전달하는 llm_markdown과 사용자 renderable에 같은 값이 들어가는지 확인한다.

조회 데이터 자체를 바꾸지 않는 화면 formatting이라도 합계/음수/0/소수/쉼표 입력 사례를 확인한다. 수수료 반올림 자릿수와 점수 자릿수는 운영 기준으로 확정하며 문서 예시를 회계 규칙으로 간주하지 않는다.

## 10. 데이터 답변 LLM

실적 output은 `formatted_result.data.llm_markdown`과 renderables를 만든다. `_performance_fee_data_answer`는 이 계약을 검증하고 detail별 `_generate_performance_fee_answer`를 호출한다. 정제 데이터가 없거나 빈 llm_markdown이면 ValueError다.

구조화 결과의 answer_type에 따라 다음과 같이 처리한다.

| answer_type | 사용자 문장 | 표 |
|---|---|---|
| DATA_GROUNDED | 생성 답변 + 실제 사용자 접두어 | 해당 detail 표 노출 |
| NO_DATA | PERFORMANCE_FEE_NO_DATA_ANSWER | 숨김 |
| NOT_ANSWERABLE | PERFORMANCE_FEE_NOT_ANSWERABLE_ANSWER | 숨김 |
| DATA_GROUNDED인데 답변 공백 | NOT_ANSWERABLE로 변경 | 숨김 |

이 LLM은 짧은 완성 문자열을 받은 뒤 공통 SSE로 내보낸다. 문서 RAG처럼 생성 토큰을 그대로 스트리밍하는 구조는 아니다. 조회 데이터는 문서 출처가 아니므로 source_documents=[]다. 복수 detail은 각자 답변 생성 후 합치며 metadata에 answerTypes/detailScenarioCodes/llmCallCount를 남긴다.

사용자 이름·사번은 모델이 생성한 접두어를 그대로 믿지 않는다. `_strip_llm_user_prefix`로 제거하고 request_user의 실제 값으로 `_performance_fee_user_prefix`를 구성한다. 직원명 보강 실패와 답변 생성 오류를 구분한다.

## 11. 고정답변과 무데이터

`SUBAGENT_FIXED_RESPONSES`는 실행 전에 적용한다. 원천징수 조회/팩스 함수가 registry에 있어도 현재 고정 등록이 우선하므로 실제 조회·전송이 일어나지 않는다. 기능을 활성화할 때는 고정등록 제거만 하지 말고 tool enabled, 실제 계약, action 입력과 권한까지 검증한다.

MCP 1001은 공통 client에서 NO_DATA가 된다. answers의 `_mcp_no_data_status`는 terminal뿐 아니라 aggregate execution/fanout의 callCount/noDataCount 및 batches도 확인한다. 모든 호출이 무데이터인지와 일부 코드만 비어 있는지를 구분한다.

무데이터 문구는 fixed_responses.py의 detail별 테이블에서 관리한다. upstream user_message를 그대로 사용자 문구의 유일한 원천으로 삼지 않는다. RAG 근거 없음과 실적 데이터 없음은 별도 경로다.

## 12. 고객 정보 접근 제한

현재 분류 프롬프트는 본인의 명백한 점수·건수·금액 집계와 고객/회원 상세 명단 요구를 구분한다. 접수 리스트, 고객리스트, 발급 리스트, 회원별 상세 내역은 접근 제한 범위다. `현황`, `내역`이라는 단어만으로 집계 또는 개인 데이터라고 일괄 결정하지 않고 실제 요구 대상을 읽는다.

예를 들어 미등록 건수를 묻는 질문과 미등록 회원 명단을 달라는 질문은 다르다. 고객 정보를 요구하면 적절한 고객정보 제한 detail로 분류하여 MCP 조회 전에 고정 안내한다. 정확한 선택 기준은 시나리오의 접근 제한 지침과 manifest description을 함께 수정한다.

이 경계는 LLM 의미 분류에 의존한다. 민감한 도구의 실제 권한 통제를 프롬프트 하나로 대체하지 않는다. 인수 시 일반 집계가 과도하게 막히는 사례와 상세 요구가 통과하는 사례를 함께 검증한다.

## 13. 원천징수 팩스 잠재 경로

WITHHOLDING_TAX_FAX_NUMBER_ACTION은 분할 입력을 받아 fax_part_1/2/3을 합쳐 faxNumber를 만든다. referenceYear는 질문값 또는 전년도다. 도구 활성 플래그와 unavailable_message도 handler에 있다.

현재 고정안내 우선 상태에서는 이 설명은 활성 동작이 아닌 보존된 구현의 안내다. 활성화 작업에는 개인정보·전송 대상·중복 전송 방지와 재개 검증이 포함되어야 한다. 테스트에서는 실제 팩스 전송 도구를 호출하지 않는다.

## 14. 장애 조사 순서

1. 원문과 보정문의 조회 대상·월이 같은지 확인한다.
2. 서브 LLM 원선택과 후처리 detail/parameters를 확인한다.
3. 고정등록 여부를 확인한다. 고정이면 MCP 로그가 없는 것이 정상이다.
4. 실제 tool_name/step_code/arguments key를 확인한다. 토큰은 출력하지 않는다.
5. 업무코드 1001, isError, transport 예외를 구분한다.
6. 코드 선조회 → 페이지 → aggregate의 원장과 terminal을 비교한다.
7. gridRows 수, code_names 매칭 수, Decimal 변환을 확인한다.
8. llm_markdown이 실제 숫자와 일치하는지 확인한다.
9. answer_type과 renderables 노출 여부를 확인한다.
10. OUTPUT 가드레일·이력 저장 실패는 조회 실패와 별도로 기록한다.

## 15. 인수 테스트 목록

- 명시 월/월 누락/연도 없는 월/일자 조회/복수 기간.
- 폐기 → 일반 수수료 → 기간만 후속, 일반 수수료 → 폐기 → 기간만 후속.
- 복합환산 선조회 실패/빈 코드/코드 하나/복수 코드/모든 1001/일부 1001.
- 다음 키 없음/반복/최대 페이지 도달/중간 오류.
- 그리드 여러 페이지의 공통 항목 중복 제거.
- 폐기 코드 미매칭/코드명 없음/빈 값/쉼표/음수/소수/비숫자.
- 건수 1·점수 0·수수료 0인 행이 유지되는지.
- DATA_GROUNDED만 표를 노출하는지.
- 고객 명단은 제한하고 본인 건수는 허용하는지.
- 원천징수 고정안내가 실제 전송을 발생시키지 않는지.

주요 테스트 파일은 test_mcp_function_handlers.py, test_performance_fee_llm_answer.py, test_scenario_answer_prompts.py다. 테스트의 mock 데이터 통과와 운영 도구 계약 확인을 별도로 기록한다.

## 16. 마스터코드 정제·집계의 계약 확인 예시

`parameters_from_lookup`는 extract_data_items 뒤 재귀적으로 code 키가 있는 mapping을 모은다. 빈 코드는 제외하고 중복 코드는 첫 항목을 유지하며 code/code_name만 반환한다. 외부 필드가 dlsC/dlsCNm처럼 다르면 자동으로 같은 의미라고 해석하지 않는다. 실제 조회 결과를 code/code_name으로 매핑하는 정제 단계가 필요하다.

폐기 output을 운영 workflow와 연결할 때 다음 순서로 확인한다.

1. 선조회 결과가 workflow_results에 DISPOSAL_MASTER_CODES라는 이름으로 기록되었는가.
2. succeeded/outcome/backend 조건이 정상인가.
3. parameters_from_lookup 결과에 코드와 코드명이 있는가.
4. paginate terminal에서 extract_paged_grid_data가 실제 행을 얻는가.
5. trnCausDvC의 타입·공백·코드 길이가 마스터 code와 일치하는가.
6. 점수/수수료 값에 통화 단위 같은 비숫자 문자가 없는가.
7. 정제 표와 llm_markdown에 같은 집계값이 반영되는가.

단계 결과는 단순 지역변수로 저장하는 것과 context 원장에 기록하는 것이 다르다. 후속 output에서 읽으려면 context.call 등 runtime 경계를 통해 기록해야 한다. 마스터코드가 도구 인자로 필요 없더라도 output에서 사용하기 위한 선행 호출로 연결할 수 있다. 이는 현재 폐기 handler에 자동 연결되어 있다는 뜻은 아니다.

## 17. 집계 검산 사례

마스터 A=회입유형A, B=회입유형B이고 아래 그리드를 받았다고 가정한다.

| 코드 | 점수 | 수수료 |
|---|---:|---:|
| A | 1.25 | 100 |
| A | -0.25 | -20 |
| B | 0 | 0 |
| X | 3 | 300 |

현재 폐기 집계의 A는 건수 2/점수 1.00/수수료 80, B는 건수 1/점수 0/수수료 0이다. X는 마스터에 없어 제외된다. 마스터에만 있고 행이 전혀 없는 코드는 세 값이 0이므로 제외된다. 이 검산은 실제 업무코드의 의미나 음수 허용 정책을 대신하지 않는다.

그리드 중복행을 식별하여 dedupe하는 정책은 이 집계 루프에 없다. 페이지가 중복 반환되면 행 수·합계도 중복될 수 있으므로 다음 키 계약과 upstream 페이지 중복을 함께 점검한다.

## 상세 로그 삽입 가이드 — 기존 설명 복원 및 현행화

이 절은 기존 문서의 단계별 삽입 위치와 코드 예시를 복원한 실무 가이드다. **문서용 적용 예시이며 이번 작업에서 실행 코드에 로그를 추가한 것은 아니다.** 각 블록의 파일·함수·삽입 전후를 함께 읽고 기존 return/raise와 업무 인자를 유지한다. 코드의 실제 함수명을 기준으로 찾고 이전 줄번호를 고정 위치로 사용하지 않는다.

`[MASTER]`, `[SUBAGENT]`, `[MCP]`, `[ANSWER]` 또는 `FLOW` 접두어는 현재 compact INFO 필터의 `========` 숨김 대상이 아니다. 같은 의미의 기존 logger가 있으면 교체하고 중복 출력하지 않는다. 원문·토큰·고객정보를 로그에 무조건 추가하지 말고 길이·건수·상태·필요한 안전한 업무값으로 확인한다. `%s`는 dict/날짜/None에도 사용할 수 있고 `%d`는 정수, `%.3f`는 숫자 시간에 사용한다.

### 단계별 logger.info 삽입 가이드

이하 코드는 **문서용 수정 예시**다. 실행 파일에는 추가하지 않았다. 동일 목적의 기존 로그가 있으면 그 로그를 교체하여 중복을 줄인다. 행 번호보다 함수명과 바로 앞뒤 코드로 삽입 위치를 찾는다. 원본 코드의 변수명이 다르면 해당 위치의 실제 변수에 맞춘다.

#### 공통 준비와 로그 구분

시간 측정 예시를 넣는 파일에 import가 없다면 추가한다. logger는 기존 app.observability의 logger를 재사용한다.

```python
from time import perf_counter
from app.observability import logger
```

- `[SUBAGENT]`: 세부 분류 결과와 실행 분기.
- `[MCP]`: 실행 함수 선택, 도구 호출·집계, 결과 정제.
- `[ANSWER]`: 고정답변·무데이터 분기, 답변 LLM, 최종 답변 준비.
- 로그 순번은 넣지 않는다. request_id·session_id 등 기존 추적 필드로 요청을 구분한다.
- 현재 `========`로 시작하는 INFO가 필터에서 숨겨질 수 있으므로 아래 예시는 그 접두사를 사용하지 않는다.
- 기존 로그 포맷의 호출코드에서 파일·함수·줄을 확인한다. 파일명을 직접 메시지마다 적을 필요는 없다.
- 토큰·전체 원본·페이지별 데이터는 기본 로그에 넣지 않는다. 인증 토큰과 LLM 토큰 사용량은 서로 다른 개념이다.
- 실패를 확인하려고 기존 예외 진단 함수를 제거하거나 예외를 삼키지 않는다. 아래 정상 반환 로그는 실패 시 도달하지 않을 수 있다.

#### 세부시나리오 최종 확정

**파일:** [graph.py](../../app/graph.py)  
**함수:** `_run_subagent()`  
**삽입 위치:** RP 상태 결합 및 `synchronize_primary_match()` 처리가 끝난 뒤, 마지막 `return update` 직전. PERFORMANCE_FEE만 확인하려면 아래 조건을 유지한다.

```python
if result.agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[SUBAGENT] 세부시나리오 최종 확정 | 에이전트=%s | 버전=%s | 매칭=%s",
        result.agent_code,
        result.prompt_version,
        [
            {
                "scenario": item.scenario_code,
                "detail": item.detail_scenario_code,
                "parameters": item.parameters,
            }
            for item in result.matches
        ],
    )
```

이 위치는 대표 detail 하나가 아니라 matches 전체를 본다. 포맷터가 중첩 객체를 요약할 수 있으며, 로그를 추가하는 것만으로 기존 요약·마스킹 정책이 해제되지는 않는다.

#### 고정답변과 조회 분기

**파일:** graph.py  
**함수:** `_after_subagent()`  
**삽입 위치:** `requires_mcp = len(fixed_details) < len(subagent.matches)` 바로 다음. 기존 분기 로그 대신 사용할 수 있다.

```python
if subagent.agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[SUBAGENT] 실행 분기 | 매칭수=%d | 고정답변=%s | 다음단계=%s",
        len(subagent.matches),
        fixed_details,
        "MCP" if requires_mcp else "고정답변",
    )
```

혼합 요청은 다음단계가 MCP여도 fixed_details에 있는 항목을 조회하지 않는다. 이 로그는 분기 판단이지 외부 조회 성공 로그가 아니다.

#### 실행 함수 선택

**파일:** graph.py  
**함수:** `_call_mcp()`  
**삽입 위치:** `function_handler = get_scenario_handler_spec(...)` 호출 및 None 검사 블록이 끝난 다음, handler 실행 전.

```python
if single.agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[MCP] 실행 함수 선택 | 세부시나리오=%s | handler=%s | 파라미터키=%s",
        single.detail_scenario_code,
        function_handler.code,
        sorted(single.parameters),
    )
```

아직 실제 arguments가 아니므로 여기의 값을 외부 요청 payload로 표시하지 않는다. 특정 기간값이 필요하면 존재하는 업무 필드만 골라 로그에 추가한다.

#### 시나리오 전체 MCP 실행 시간과 결과

**파일:** graph.py  
**함수:** `_call_mcp()`  
**삽입 위치:** 기존 `handler_outcome = await run_scenario_handler(...)` 호출 전후. 아래 블록으로 해당 호출을 감싸고 기존 후속 `scenario_workflow_results.extend(...)` 처리는 유지한다.

```python
handler_started = perf_counter()
handler_outcome = await run_scenario_handler(
    spec=function_handler,
    context=handler_context,
)
terminal = handler_outcome.terminal
if single.agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[MCP] 시나리오 실행 반환 | 세부시나리오=%s | handler=%s | "
        "소요시간=%.3f초 | 성공=%s | 결과=%s | 업무코드=%s | 원장결과수=%d",
        single.detail_scenario_code,
        function_handler.code,
        perf_counter() - handler_started,
        terminal.succeeded,
        terminal.outcome,
        terminal.business_code,
        len(handler_outcome.results),
    )
```

원장결과수에는 집계 항목이 포함될 수 있으므로 외부 MCP 호출 횟수라고 이름 붙이지 않는다. “반환”이라고 표시하는 이유는 오류를 terminal로 반환하는 경우도 있기 때문이다. action 예외가 발생하면 이 로그 대신 아래 대기 로그를 확인한다.

#### 개별 도구 인자·호출시간이 필요한 경우 — 선택 적용

시나리오 전체 시간만으로 충분하면 이 로그는 생략한다. 복합환산처럼 여러 번 조회하는 경우 호출마다 찍히므로 평상시 INFO 대신 DEBUG로 두거나 특정 step만 한정하는 편이 좋다.

**파일:** [scenario_runtime.py](../../app/mcp/scenario_runtime.py)  
**함수:** `_invoke()`  
**삽입 위치:** 기존 `execution = await self.executor.execute(...)` 바로 위에 시작시간을 두고, `if execution is None: raise ...` 검사 뒤에 반환 로그를 둔다. execute 호출과 반환 model_copy는 그대로 유지한다.

```python
# 기존 executor.execute(...) 호출 바로 위
mcp_started = perf_counter()
```

```python
# 기존 execute 호출 및 execution is None 검사 뒤
if self.subagent.agent_code == "PERFORMANCE_FEE":
    visible_arguments = {
        key: normalized_arguments[key]
        for key in ("clWkYm", "bsdt", "referenceYear", "code")
        if key in normalized_arguments
    }
    logger.debug(
        "[MCP] 개별 도구 반환 | 세부시나리오=%s | step=%s | 도구=%s | "
        "조회조건=%s | 소요시간=%.3f초 | 결과=%s | 업무코드=%s",
        self.subagent.detail_scenario_code,
        step_code,
        normalized_tool,
        visible_arguments,
        perf_counter() - mcp_started,
        execution.outcome,
        execution.business_code,
    )
```

위 허용 필드는 예시이며 원본 도구의 실제 기간·조회 키로 바꾼다. param1·param2는 의미가 도구마다 달라 무조건 포함하지 않는다. normalized_arguments 전체, bearerToken, access_token을 그대로 출력하지 않는다. DEBUG가 꺼져 있으면 위 로그는 보이지 않는 것이 정상이다.

#### 추가 입력 대기

**파일:** graph.py  
**함수:** `_call_mcp()`  
**삽입 위치:** `except ScenarioActionRequired as required:` 처리에서 `action_code`와 대기 상태를 구성한 뒤, 해당 분기의 `return update` 직전. 기존 `FLOW HITL 요청` 로그를 교체할 수 있다.

```python
if subagent.agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[SUBAGENT] 추가 입력 대기 | 세부시나리오=%s | action=%s | 입력코드=%s",
        match.detail_scenario_code,
        action_code,
        required.input_code,
    )
```

팩스번호 원문처럼 사용자 입력값 자체를 찍지 않아도 어떤 입력을 기다리는지 확인할 수 있다. 고정답변 우선으로 실행이 생략되는 detail에서는 이 로그가 없는 것이 정상이다.

#### 결과 정제 완료

**파일:** graph.py  
**함수:** `_call_mcp()`  
**삽입 위치:** `result = adapt_mcp_result(...)`가 들어 있는 기존 try의 첫 줄에 타이머를 추가한다. 성공 시 실행되는 기존 else에서 `formatted`와 `output_handler_code`를 만든 뒤 아래 로그를 추가한다. 기존 except는 유지한다.

```python
# 기존 try 안, adapt_mcp_result(...) 바로 위
format_started = perf_counter()
```

```python
# 기존 else 안, formatted 및 output_handler_code 구성 후
if single.agent_code == "PERFORMANCE_FEE":
    formatted_data = formatted if isinstance(formatted, dict) else {}
    data = formatted_data.get("data")
    markdown = data.get("llm_markdown") if isinstance(data, dict) else None
    tables = formatted_data.get("renderables")
    logger.info(
        "[MCP] 결과 정제 반환 | 세부시나리오=%s | output=%s | "
        "소요시간=%.3f초 | 정제결과있음=%s | Markdown길이=%d | 출력요소수=%d",
        single.detail_scenario_code,
        output_handler_code,
        perf_counter() - format_started,
        isinstance(formatted, dict),
        len(markdown) if isinstance(markdown, str) else 0,
        len(tables) if isinstance(tables, list) else 0,
    )
```

실행 결과에 따라 adapter가 정제 없이 반환할 수 있으므로 존재 여부를 함께 표시한다. 원본이나 표 전체 대신 길이·개수로 확인하고, 값 자체가 필요한 경우 해당 output 함수에서 필요한 항목만 별도로 확인한다.

#### 고정답변·무데이터 답변 선택

**파일:** [answers.py](../../app/answers.py)  
**함수:** `DefaultAnswerService.prepare()`

고정답변은 matches 순회 중 `if fixed_response is not None:` 안에서 `selected_message`를 만든 뒤, continue 전에 기록한다.

```python
if agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[ANSWER] 고정답변 선택 | 세부시나리오=%s | MCP사용=False | 답변길이=%d",
        detail_code,
        len(selected_message),
    )
```

MCP 무데이터는 `if is_no_data:` 안에서 `no_data_message`를 만든 뒤, continue 전에 기록한다.

```python
if agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[ANSWER] MCP 무데이터 안내 | 세부시나리오=%s | 업무코드=%s | LLM사용=False",
        detail_code,
        mcp.business_code,
    )
```

이 두 로그는 서로 다른 분기에 넣는다. 조회 전 고정답변과 조회 후 NO_DATA를 같은 의미로 표시하지 않는다. 둘 다 해당 분기에서는 답변 LLM을 호출하지 않는다.

#### 답변 LLM 완료 — 토큰과 호출시간 함께 확인

**파일:** [performance_fee.py](../../app/mcp/scenarios/performance_fee.py)  
**함수:** `_generate_performance_fee_answer()`  
**위치:** 기존 `generated = await structured_llm.ainvoke(...)`부터 `return PerformanceFeeAnswerOutput.model_validate(generated)`까지를 아래처럼 바꾸는 예시다. 기존 try/except와 그 위 structured_llm 생성은 유지한다.

이 예시는 앞서 추가한 collect_llm_usage를 활용한다. 현재 PERFORMANCE_FEE 실행 코드에 이 수집 범위를 적용한 것은 아니므로, 아래 코드까지 적용해야 이 위치에서 토큰을 함께 읽을 수 있다. 기존 Langfuse 콜백·이벤트를 삭제하거나 새로 중복 등록하지 않는다.

```python
# 파일 상단에 없는 경우 추가
from app.observability import collect_llm_usage
```

```python
answer_llm_started = perf_counter()
with collect_llm_usage() as answer_usage:
    generated = await structured_llm.ainvoke(
        [
            SystemMessage(content=context.system_prompt),
            HumanMessage(content=human_prompt),
        ]
    )
validated = PerformanceFeeAnswerOutput.model_validate(generated)
usage = answer_usage.snapshot()
logger.info(
    "[ANSWER] 답변 LLM 완료 | 세부시나리오=%s | 답변유형=%s | 답변길이=%d | "
    "입력토큰=%s | 출력토큰=%s | 총토큰=%s | LLM소요시간=%s초 | 처리시간=%.3f초",
    detail_scenario_code,
    validated.answer_type,
    len(validated.answer),
    usage["input_tokens"],
    usage["output_tokens"],
    usage["total_tokens"],
    usage["llm_seconds"],
    perf_counter() - answer_llm_started,
)
return validated
```

이 완료는 구조화 응답 검증까지의 완료다. 이후 사용자명 부착·고정 문장 대체·표 노출 판단과 API 출력 검사는 아직 남아 있다. usage 미제공은 None이며 실패를 0토큰 정상 성공으로 표시하지 않는다.

#### 답변 후처리와 표 노출 결정

**파일:** performance_fee.py  
**함수:** `_performance_fee_data_answer()`  
**삽입 위치:** context.items 순회 안에서 answer_type 분기, 사용자 접두사 처리, `selected_renderables.extend(detail_renderables)`까지 끝난 뒤. 아래 로그는 extend를 하는 if 바깥이지만 for 안에 둔다.

```python
logger.info(
    "[ANSWER] 세부 답변 후처리 완료 | 세부시나리오=%s | 최종답변유형=%s | "
    "답변길이=%d | 노출출력요소수=%d",
    item.detail_scenario_code,
    answer_type,
    len(answer),
    len(detail_renderables) if answer_type == "DATA_GROUNDED" else 0,
)
```

generated.answer_type과 최종 answer_type이 달라질 수 있으므로 최종 값을 사용한다. 답변 LLM 완료 로그와 이 로그를 비교하면 LLM 결과 이후 Python에서 문장·유형을 바꿨는지 확인할 수 있다.

#### 세부 답변 함수 전체 소요시간

**파일:** answers.py  
**함수:** `DefaultAnswerService.prepare()`  
**삽입 위치:** `for output_item, answer_handler, answer_handler_code in answer_output_jobs:` 안의 `specialized_output = await answer_handler(...)` 전후. 호출 인자는 그대로 유지한다.

```python
# 기존 answer_handler(...) 호출 바로 위
answer_job_started = perf_counter()
```

```python
# 기존 answer_handler(...) 호출 바로 다음
if agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[ANSWER] 세부 답변 준비 완료 | 세부시나리오=%s | handler=%s | "
        "소요시간=%.3f초 | 출력요소수=%d",
        output_item.detail_scenario_code,
        answer_handler_code,
        perf_counter() - answer_job_started,
        len(specialized_output.renderables),
    )
```

이 시간은 데이터 검사·LLM·문장 후처리·표 선택까지 포함한다. LLM 시간과 더하면 중복 집계가 되므로 합산하지 않는다. 이 로그 이후에도 API 출력 검사는 남아 있다.

#### API 답변 준비 완료와 출력 판정

**파일:** [api.py](../../app/api.py)  
**함수:** `stream_chat()` 내부 이벤트 생성 흐름  
**삽입 위치:** `answer_service.prepare(result)`를 기다려 `prepared`가 준비된 뒤, prepared를 사용하는 기존 checkpoint 및 출력 검사보다 앞. 준비 실패 except 안에 넣지 않는다.

```python
if result.classification.agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[ANSWER] SSE 출력 준비 | 출력정책=%s | 출력요소수=%d",
        prepared.stream_guardrail_policy,
        len(prepared.renderables),
    )
```

최종 출력 판정은 `if output_blocked:` 직전에 한 번만 찍는다. token 반복문 안에 두지 않는다.

```python
if result.classification.agent_code == "PERFORMANCE_FEE":
    logger.info(
        "[ANSWER] 출력 판정 완료 | BLOCK=%s",
        output_blocked,
    )
```

BLOCK=False는 검사가 반드시 활성화되어 실제 검사됐다는 뜻까지 포함하지 않는다. 검사 활성 설정·fail-open 정책은 별도로 본다. 이 로그는 클라이언트 수신 확인도 아니다.

#### 정상 조회와 예외 흐름에서 기대하는 로그

정상 단일 조회는 아래처럼 이어진다. 개별 페이지 DEBUG 로그는 생략한 형태다.

```text
[SUBAGENT] 세부시나리오 최종 확정
[SUBAGENT] 실행 분기
[MCP] 실행 함수 선택
[MCP] 시나리오 실행 반환
[MCP] 결과 정제 반환
[ANSWER] 답변 LLM 완료
[ANSWER] 세부 답변 후처리 완료
[ANSWER] 세부 답변 준비 완료
[ANSWER] SSE 출력 준비
[ANSWER] 출력 판정 완료
```

| 다른 경로 | 로그를 읽는 방법 |
|---|---|
| 조회 전 고정답변 | 실행 분기 뒤 고정답변 선택. 해당 detail의 MCP·답변 LLM 로그 없음 |
| MCP NO_DATA | 조회 반환 후 무데이터 안내. 해당 detail의 답변 LLM 로그 없음 |
| 추가 입력 필요 | 실행 함수 선택 뒤 추가 입력 대기. 정상 실행 반환 로그가 없을 수 있음 |
| MCP·정제 실패 | 기존 오류 진단과 오류 응답 경로 확인. LLM 완료가 없다고 LLM 오류로 단정하지 않음 |
| LLM 파싱 실패 | 기존 진단 로그 확인. 정상 답변 LLM 완료 로그에 도달하지 않음 |
| 출력 차단 | 답변 생성이 성공했어도 출력 판정은 BLOCK=True일 수 있음 |
| 복수 detail | detail별 실행·답변 로그가 반복됨. 같은 요청의 중복 실행으로 단정하지 않음 |

모든 예시를 무조건 한꺼번에 추가할 필요는 없다. 기본은 시나리오 실행 반환·정제 반환·답변 완료이며, 개별 페이지와 원본 상세는 문제를 추적할 때만 활성화한다.

## 폐기 집계가 비는 경우의 로그 삽입과 해석

아래 코드는 문서상의 추가 예시다. 실제 코드에는 자동 삽입하지 않았다. `disposal_fee_summary_output`에서 `code_names`를 만든 직후에 넣으면 조회 결과가 있는 것과 집계 가능한 코드가 있는 것을 분리해서 볼 수 있다. 해당 파일은 이미 `logger`를 import한다.

```python
logger.info(
    "[MCP] disposal.aggregate.input lookup_found=%s code_count=%s grid_count=%s aggregate=%s",
    lookup is not None,
    len(code_names),
    len(grid_rows),
    context.execution.workflow_is_aggregate,
)
```

`table_rows` 생성 직후, `create_table_renderable` 호출 전에 다음을 넣는다. 원래 합산 루프를 바꾸지 않고 매칭 개수만 다시 센다. 대량 응답에서는 추가 순회를 피하도록 기존 루프에서 카운터를 누적하는 방식으로 바꿀 수 있다.

```python
matched_count = sum(
    1 for row in grid_rows if text(row.get("trnCausDvC")) in code_names
)
logger.info(
    "[MCP] disposal.aggregate.output matched=%s unmatched=%s table_rows=%s",
    matched_count,
    len(grid_rows) - matched_count,
    len(table_rows),
)
```

| 관찰값 | 의미 | 다음 확인 |
|---|---|---|
| lookup_found=False, grid_count>0 | 원천 행은 있으나 코드명과 연결할 마스터 결과가 없음 | handler가 DISPOSAL_MASTER_CODES 결과를 실제 저장했는지 |
| code_count>0, matched=0 | 코드 목록과 거래 사유 코드가 불일치 | 정규화 전후 자료형, 공백, 선행 0, 실제 필드명 |
| matched>0, table_rows>0 | 집계까지 완료 | output 이후 answer_type과 renderables 전달 |
| grid_count=0 | 파싱할 거래 행이 없음 | MCP 원응답의 gridRows 구조와 페이지 결과 저장 |
| 집계 로그 자체 없음 | 앞선 fallback 또는 다른 output 경로 | 함수 진입, detail_code, registry 등록 |

숫자 변환에서 오류가 발생하면 마지막 output 로그는 남지 않는다. `Decimal` 변환은 쉼표와 빈 값은 처리하지만 임의의 문자나 단위가 섞인 문자열까지 허용하지 않는다. 이때 0으로 강제 치환하면 실적 금액이 바뀌므로 실제 데이터 형식을 먼저 확인한다.

건수는 매칭된 행마다 1 증가한다. 따라서 점수와 수수료가 모두 0이어도 행이 하나 있으면 건수가 1이어서 표시된다. '세 값 모두 0 제외'는 '금액이 0인 모든 행 제외'와 다르다.

현재 handler의 단일 DISPOSAL_SUMMARY 호출과 output의 DISPOSAL_MASTER_CODES 기대값은 별도로 확인해야 한다. output에 lookup 검색 코드가 있다고 해서 마스터 API가 자동 호출되지는 않는다. 신규 연동 시에는 호출 → 성공 결과 저장 → output context 전달 → 집계 로그 순서로 확인한다.

### 숫자·정렬 문제를 재현하는 최소 입력

마스터 코드 A의 이름이 '일반폐기'이고 A 거래 두 행의 점수가 2.5, -0.5, 수수료가 1,000, -100이면 결과는 일반폐기 / 2 / 2.0 / 900이다. 마스터에 없는 B 행은 포함하지 않는다. A의 점수 합계가 0이어도 건수가 2면 남는다.

현재 집계 결과는 마스터 딕셔너리 순서이며 수수료 내림차순 정렬을 수행하지 않는다. 정렬을 추가한다면 금액이 `Decimal`인 시점에 정렬하고 마지막에 표시 문자열로 변환한다. 쉼표를 붙인 문자열에 대해 정렬하면 '900'이 '1,000'보다 앞서는 등 숫자와 다른 순서가 나온다.

## 부록 A. 현재 manifest와 Python 연결 대조표

아래 목록은 현재 활성 manifest와 고정답변/handler registry를 대조한 것이다. 고정답변이 등록되면 handler 존재 여부와 무관하게 고정 경로를 우선한다. parameter 목록은 선언값이며 runtime이 추가하는 식별자·action 값과 구분한다.

| scenario / detail | 이름 | 선언 parameter | 실제 우선 경로 |
|---|---|---|---|
| PERFORMANCE_SUMMARY / PERFORMANCE_SUMMARY_TOTAL | 실적 종합 조회 | closing_year_month, reference_date | performance_summary_total → performance_summary_total_output → performance_summary_total_answer |
| COMPOSITE_CONVERSION / COMPOSITE_CONVERSION_SCORE | 복합판매 구분코드별 환산점수 및 실적 건수 조회 | closing_year_month, reference_date | composite_conversion_score → composite_conversion_score_output → composite_conversion_score_answer |
| COMPOSITE_CONVERSION / COMPOSITE_CONVERSION_EXCLUDED | 환산 미반영 내역 조회 | closing_year_month | composite_conversion_excluded → composite_conversion_excluded_output → composite_conversion_excluded_answer |
| UNREGISTERED_MEMBER / UNREGISTERED_MEMBER_SUMMARY | 미등록 회원 현황 조회 | closing_year_month | unregistered_member_summary → unregistered_member_summary_output → unregistered_member_summary_answer |
| DISPOSAL_FEE / DISPOSAL_FEE_SUMMARY | 폐기 환산 및 회입 수수료 조회 | closing_year_month | disposal_fee_summary → disposal_fee_summary_output → disposal_fee_summary_answer |
| FEE_DETAILS / FEE_ITEM_DETAILS | 항목별 수수료 조회 | closing_year_month | fee_item_details → fee_item_details_output → fee_item_details_answer |
| FEE_DETAILS / WITHHOLDING_TAX | 원천징수 내역 조회 | reference_year | 고정답변 (MCP 생략) |
| FEE_DETAILS / WITHHOLDING_TAX_FAX_SEND | 원천징수 내역 팩스 전송 | reference_year, fax_number | 고정답변 (MCP 생략) |
| INFORMATION_INQUIRY / FEE_DETAIL_GUIDANCE | 수수료 항목 설명 및 이상 문의 안내 | 없음 | 고정답변 (MCP 생략) |
| INFORMATION_INQUIRY / FEE_PAYMENT_DATE_GUIDANCE | 수수료 지급일 안내 | 없음 | 고정답변 (MCP 생략) |
| INFORMATION_INQUIRY / FEE_FAX_UNAVAILABLE_GUIDANCE | 일반 수수료 내역 팩스 발송 불가 안내 | 없음 | 고정답변 (MCP 생략) |
| INFORMATION_INQUIRY / FEE_LONG_TERM_HISTORY_GUIDANCE | 장기 수수료 내역 안내 | 없음 | 고정답변 (MCP 생략) |
| ACCESS_RESTRICTION / OTHER_RECRUITER_DATA_REQUEST | 다른 모집인 정보 조회 제한 | 없음 | 고정답변 (MCP 생략) |
| ACCESS_RESTRICTION / CUSTOMER_DISPOSAL_REASON_REQUEST | 고객 폐기 여부·사유 조회 제한 | 없음 | 고정답변 (MCP 생략) |
| ACCESS_RESTRICTION / CUSTOMER_SALES_PERFORMANCE_REQUEST | 고객 매출실적 조회 제한 | 없음 | 고정답변 (MCP 생략) |
| ACCESS_RESTRICTION / CUSTOMER_PERFORMANCE_DETAIL_REQUEST | 기타 고객 실적 상세 조회 제한 | 없음 | 고정답변 (MCP 생략) |
| ACCESS_RESTRICTION / CUSTOMER_WITHDRAWAL_REQUEST | 고객 카드 탈회 이력 안내 | 없음 | 고정답변 (MCP 생략) |
| ACCESS_RESTRICTION / CUSTOMER_CONVERSION_REQUEST | 고객별 환산 반영 확인 제한 | 없음 | 고정답변 (MCP 생략) |
| ACCESS_RESTRICTION / CUSTOMER_UNREGISTERED_IDENTITY_REQUEST | 미등록 고객 식별 정보 안내 | 없음 | 고정답변 (MCP 생략) |

## 부록. 함수 탐색 지도

줄번호는 2026-11-19 작업본 기준의 탐색 보조값이다. 이후 변경 시 함수명을 검색하여 확인한다.

| 파일 | 함수 | 시작 줄 | 책임 |
|---|---|---:|---|
| [app/mcp/scenarios/performance_fee.py](../../app/mcp/scenarios/performance_fee.py) | `parameters_from_lookup` | 248 | 실제 조회 결과의 코드와 코드명만 정제한다. |
| [app/mcp/scenarios/performance_fee.py](../../app/mcp/scenarios/performance_fee.py) | `extract_paged_grid_data` | 725 | 전 페이지의 그리드 행과 첫 페이지의 공통 항목을 분리한다. |
| [app/mcp/scenarios/performance_fee.py](../../app/mcp/scenarios/performance_fee.py) | `disposal_fee_summary_output` | 774 | 본문의 호출·분기 계약 참고 |
| [app/mcp/scenarios/performance_fee.py](../../app/mcp/scenarios/performance_fee.py) | `_performance_fee_data_answer` | 840 | 세부 시나리오별 정제 output으로 각각 LLM 답변과 상세 표를 만든다. |
| [app/mcp/scenarios/performance_fee.py](../../app/mcp/scenarios/performance_fee.py) | `_generate_performance_fee_answer` | 1030 | 본문의 호출·분기 계약 참고 |
| [app/mcp/scenario_runtime.py](../../app/mcp/scenario_runtime.py) | `ScenarioMcpHandlerContext.call` | 154 | 도구를 한 번 호출한다. tool/arguments 모두 Python 함수가 결정한다. |
| [app/mcp/scenario_runtime.py](../../app/mcp/scenario_runtime.py) | `ScenarioMcpHandlerContext.paginate` | 357 | 도구 전용 next-key 함수로 페이지를 반복하고 결과를 한 건으로 합친다. |
| [app/mcp/scenario_runtime.py](../../app/mcp/scenario_runtime.py) | `ScenarioMcpHandlerContext.combine_results` | 315 | 이미 실행된 여러 terminal 결과를 시나리오의 최종 결과로 합친다. |
| [app/mcp/scenario_runtime.py](../../app/mcp/scenario_runtime.py) | `ScenarioMcpHandlerContext.complete` | 484 | step 수와 terminal 표시를 확정해 graph로 전달한다. |
| [app/answers.py](../../app/answers.py) | `DefaultAnswerService.prepare` | 211 | 세부 시나리오별 정책에 따라 고정 데이터와 RAG 답변을 조합한다. |
| [app/answers.py](../../app/answers.py) | `_mcp_no_data_status` | 828 | 개별 또는 다중 MCP 결과가 최종 무데이터인지 판별한다. |

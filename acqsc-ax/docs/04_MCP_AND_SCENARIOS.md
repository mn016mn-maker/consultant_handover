# MCP 실행, 결과 파싱, 시나리오별 답변

기준: 2026-10-28. [전체 detail 목록](10_SCENARIO_CATALOG.md)은 manifest와 registry의 대응표이며, 이 문서는 실제 처리 패턴을 설명한다.

## 1. 파라미터에서 답변까지

```text
SubagentResult.matches[n].parameters
  → graph._call_mcp()
  → get_scenario_handler_spec(agent, detail)
  → handler(ScenarioMcpHandlerContext)
  → context.call / call_many / paginate
  → GenosMcpToolExecutor.execute()
  → McpExecutionResult
  → output_handler(ScenarioMcpOutputContext)
  → AnswerService.prepare()
  → answer_handler / rag_output_handler / 고정 답변
  → API OUTPUT 검사 및 SSE
```

추출 parameters는 업무 의미의 값이다. 실제 MCP arguments는 handler가 기본값·직원정보·인증 문맥을 조합해 만든다. 최종 조회 인자를 보려면 parameters가 아니라 `context.call()` 직전 arguments 또는 MCP 실행 결과의 arguments를 확인한다.

## 2. 주요 파일의 책임

| 파일 | 담당 |
|---|---|
| [registry.py](../app/mcp/scenarios/registry.py) | agent/detail → handler/output/answer 연결 |
| [scenario_runtime.py](../app/mcp/scenario_runtime.py) | 공통 호출, 반복·페이지 조회, 실행 원장, 결과 합산 |
| [client.py](../app/mcp/client.py) | HTTP/JSON-RPC, 인증, 응답 envelope, 업무코드 정규화 |
| [models.py](../app/mcp/models.py) | 공통 MCP 결과 모델과 상태 |
| [contracts.py](../app/mcp/scenarios/contracts.py) | 시나리오 출력 및 RAG 입력 계약 |
| [result_adapters.py](../app/mcp/result_adapters.py) | 공통 결과 구조 보조 파싱 |
| [performance_fee.py](../app/mcp/scenarios/performance_fee.py) | 실적·수수료 도구 인자·파싱·수치 답변 |
| [rp.py](../app/mcp/scenarios/rp.py) | 아파트 조회와 RP 문서 답변 |
| [qualification.py](../app/mcp/scenarios/qualification.py) | 자격기준 문서 조회·답변 |

## 3. MCP 호출·상태 계약

HTTP backend는 Settings.genos_mcp_url을 사용한다. 실제 도구 호출은 JSON-RPC 도구 실행 형태로 전달한다. 응답은 HTTP 성공 여부 외에도 JSON-RPC 오류, 도구 isError, 업무코드, structuredContent 등을 확인한다. 상세 분기는 `GenosMcpToolExecutor.execute()`와 `_parse_mcp_response()`를 따른다.

| 결과 | 의미 | 처리 원칙 |
|---|---|---|
| SUCCESS | 공통 성공 계약을 만족 | 시나리오 파싱·답변으로 진행 |
| NO_DATA / business_code=1001 | 정상적인 무데이터 업무 결과 | 무데이터 문구, 보통 LLM 생략 |
| ERROR / succeeded=false | 통신·도구·업무·파싱 실패 | 오류 안내 및 관측 오류 기록 |
| disabled backend | 도구 미연결/비활성 | 실제 조회 성공으로 취급하지 않음 |

HTTP 200만으로 성공을 판단하지 않는다. ERROR를 NO_DATA로 바꿔 숨기지 않는다. 시나리오 반환 객체는 공통 계약을 지켜야 하며 None 결과를 정상 답변처럼 사용하면 안 된다.

`McpExecutionResult`에는 최종 결과뿐 아니라 tool_name, arguments, request_id, outcome, business_code, workflow_step_code 등의 추적 필드가 있다. 업무 처리에는 원문이 필요하지만 Langfuse에는 요약하여 전달한다.

## 4. 단건·다건·페이지 조회

- `call()`: 하나의 도구를 한 번 실행한다.
- `call_many()`: 같은 도구에 여러 arguments를 전달한다. 각 인자는 별도 호출 단위다.
- `paginate()`: next_arguments callback이 다음 인자를 반환하면 반복한다. None이면 종료한다. max_pages로 상한을 둔다.
- `combine_results()`: 이미 수행한 결과들을 하나의 terminal 결과로 합친다. 자체가 새 MCP 요청은 아니다.

runtime의 `checkpoint(step_code)`는 완료 단계 재사용을 위한 자체 실행 원장 조회다. LangGraph checkpointer와 다른 기능이다. 사용자 추가 입력 후 이미 끝난 단계 재사용과 invalidation을 지원하므로 handler에서 같은 step_code의 의미를 임의로 바꾸면 안 된다.

MCP 재시도와 페이지 조회를 구분한다. 여러 요청이 보이면 workflow_step_code, page, arguments를 비교한다. 다음 key가 달라진 조회는 일반적으로 다음 페이지이며 오류 재시도와 다르다.

## 5. PERFORMANCE_FEE 조회 패턴

| detail | handler 동작 | 기간 미추출 시 기본값 |
|---|---|---|
| PERFORMANCE_SUMMARY_TOTAL | performance_get_summary 단건 | 당월·기준일 helper |
| COMPOSITE_CONVERSION_SCORE | 코드 목록 조회 후 코드별 paginate 및 합산 | 당월·기준일 helper |
| COMPOSITE_CONVERSION_EXCLUDED | nextkey 종료까지 paginate | 당월 |
| UNREGISTERED_MEMBER_SUMMARY | 단건 | 당월 |
| DISPOSAL_FEE_SUMMARY | 단건 | 전월 |
| FEE_ITEM_DETAILS | 단건 | 전월 |
| WITHHOLDING_TAX | 보존 handler에는 조회 구현, 현재 고정답변 우선 | 보존 코드에서는 전년도 |
| WITHHOLDING_TAX_FAX_SEND | 보존 handler에는 입력·전송 구현, 현재 고정답변 우선 | 보존 코드에서는 전년도 |

종합조회 외 여러 도구는 현재 `test_tool`이라는 이름을 사용한다. 개발용 override나 테스트용 필드가 남아 있으므로 운영 MCP 명세가 연결되었다고 문서만으로 단정하지 않는다. 실제 tool/argument 이름은 각 함수가 기준이다.

`month_and_reference_date()`는 reference_date가 있으면 `(빈 월, 기준일)`을 반환하고, 없으면 `(명시 월 또는 기본 월, 빈 기준일)`을 반환한다. 기본 기준일을 오늘로 자동 생성하는 함수가 아니다. `month_value()`는 명시 월이 있으면 그대로 사용하므로 미래 월을 자동으로 전월로 제한하는 공통 상한 로직도 없다.

복합환산은 `_composite_score_parameter_rows()`에서 code 목록을 정규화한다. `_all_next_key_arguments()`는 nextkey가 전부 비었을 때 종료하고, 다음 페이지 크기인 gridct를 no1PgeSize로 전달한다. nextkey가 있는데 gridct가 유효하지 않으면 오류다. 개별 무데이터와 실제 ERROR를 구분해서 전체 결과를 합친다.

output 함수는 data_items의 objId/objVal, grid 등 실제 구조를 파싱해 `llm_markdown`, renderables, 정제 data를 만든다. **없는 행이나 컬럼을 기본 0으로 발명하지 않는 것**이 답변 지침의 핵심이다. 점수표는 건수·점수, 수수료표는 건수·수수료를 안내하며 두 표가 있으면 건수 합산 규칙을 적용한다.

성공 응답이라도 정제 결과 전체의 실질 수치가 0이면 전용 답변 프롬프트가 NO_DATA로 분류할 수 있다. MCP 업무코드 1001 판정과 LLM answer_type=NO_DATA는 서로 다른 단계다. 현재 코드에는 방어적인 NOT_ANSWERABLE 처리도 남아 있으므로 프롬프트가 요청하지 않는다는 이유로 코드 경로가 없다고 설명하지 않는다.

최초 입력부터 종합조회까지의 상세 추적은 [실적 종합조회 문서](handover/02_PERFORMANCE_FEE_SCENARIO_TO_ANSWER.md)에 있다.

## 6. RP 아파트 조회

### 6.1 추출과 검증

마스터 보정 질문은 업무 분류에 사용하고, RP 서브에이전트에는 원문을 추가 전달한다. APARTMENT_RP_LIST의 주소는 원문에서 추출한다. `normalize_apartment_search_address()`가 단순 ‘아파트/주소/조회’ 같은 일반 표현을 걸러낸다.

handler는 address_kind와 추출된 값 자체를 확인한다. APARTMENT_NAME/NONE, 추출값에 남은 ‘아파트’, 상세 동/호수 등은 주소를 다시 요청한다. 구체적인 `~단지`는 주소 검색값으로 허용한다. 역명은 STATION으로 분류되고 끝의 ‘역’을 제거하는 처리가 있다. 이 검사는 사용자의 질문 전체가 아니라 **추출된 address 값**을 대상으로 한다.

### 6.2 상태별 동작

| 입력 상태 | 다음 처리 |
|---|---|
| 유효 주소는 있으나 address_type 없음 | SELECT_ADDRESS_TYPE |
| 일반적인 ‘아파트 조회’이고 주소 없음 | 구분 선택 후 주소 입력 안내 |
| 아파트명으로 판정되었으나 유효 주소 없음 | INPUT_ADDRESS, 일반 질문으로 재입력 대기 |
| 구분 선택 후 주소 재입력 | 선택한 구분을 유지하고 원문에서 주소 재추출 |
| address 및 type 유효 | MCP 조회 |
| SUCCESS이고 nextEtxtYn=Y | 현재 페이지 답변 후 NEXT_PAGE |
| NEXT_PAGE=yes | 저장된 next key로 다음 페이지 |
| NEXT_PAGE=no | 조회 종료·대기 상태 정리 |

현재 handler는 type이 `1/2`가 아니면 선택 action을 요청한다. 주소를 봤다고 코드가 자동으로 신·구주소 선택을 생략하는 기능이 있다고 설명하지 않는다.

MCP 핵심 인자는 emdNm, atrRgno, inqrDvC, inqrCt=50, nextEtxtKeyCn, no2NextKeyCn 및 bearerToken이다. `new→1(신주소)`, `old→2(구주소)`이다. 다음 페이지 대기는 cursor와 조회 조건만 보관하고 전체 no1Grid 원문을 HITL에 저장하지 않는다.

## 7. RP·QUALIFICATION 문서 검색

두 업무는 각자의 파일에 별도 검색 정책이 있다. 공통으로 무조건 상위 3개를 남기는 방식으로 이해하지 않는다.

1. detail의 rag_query와 keywords, 문서번호 filter를 만든다.
2. databricks_hybrid_search를 실행한다.
3. 같은 업무의 1차 검색 결과 전체 길이가 기준을 넘고 성공 조건을 충족하면 2차 검색을 수행한다.
4. 문서를 정규화하고 score 임계값을 적용한다.
5. 통과 문서가 없으면 NO_DOCUMENTS 고정답변이다.
6. answerability가 false이면 NOT_ANSWERABLE 고정답변이다.
7. 통과하면 같은 업무의 문서 요청들을 묶어 최종 LLM 답변을 스트리밍한다.

현재 두 업무의 길이 기준은 12,000자, 1차 5건 summary, 2차 30건 full이다. 이는 단순 네트워크 오류 재시도가 아니다. RP 점수 임계값은 0.58, 자격기준은 detail별 0.60/0.62이며 정확한 상수는 코드에서 확인한다. RP는 숫자가 아닌 score나 누락 score도 필터에서 탈락한다.

RP 문서번호 매핑에는 detail 코드 기반 개발 식별자가 있고, 자격기준 매핑은 기본적으로 비어 있어 parameter/request_context/detail fallback 경로가 있다. 운영 문서번호와 output_type 계약을 별도로 맞춰야 한다.

## 8. 고정답변 우선순위와 기능 보존

`SUBAGENT_FIXED_RESPONSES`는 일반 handler보다 우선한다. 원천징수 조회·팩스는 현재 이 표에 등록되어 있어 해당 detail로 분류되면 MCP를 호출하지 않는다. 기존 함수와 registry가 남아 있다는 사실만으로 활성 기능이라고 판단하면 안 된다.

무데이터 문구는 `SUBAGENT_NO_DATA_RESPONSES`, 문서 없음·문서 답변불가는 `RAG_FIXED_RESPONSES`, 마스터 EMPTY_QUERY/OUT_OF_SCOPE는 답변 manifest의 exception_answers다. 수정하려는 문구가 어느 단계의 고정답변인지 먼저 구분한다.

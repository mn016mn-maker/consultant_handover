# TABLET 인수인계 — 세부시나리오 확정부터 답변 생성까지

> 이 문서는 별도 작업본(consultant_agent)에서 작성한 문서를 이 저장소 구조에 맞춰 옮긴 것이다. "로컬"은 그 작업본을 말한다.
> `app/mcp/scenarios/tablet.py`는 내부망 코드를 그대로 옮긴 것이다(2026-12-10). 문서번호·검색 설정·임계값은 이 파일 상단 상수 기준이다.

작성 기준: 2026-11-11. 실행 코드를 수정하지 않은 인수인계 문서다. 원본 코드에는 실제 기능이 연결되어 있다는 사용자 설명을 반영하여 데이터 전달과 책임을 중심으로 기술한다. 로컬에서 확인한 문서번호·검색 설정·고정 문구는 원본의 운영값이라고 단정하지 않는다.

앞 단계는 [마스터 및 공통 분류 흐름](01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md)을 참고한다. 여기서는 TABLET 세부시나리오가 확정된 상태부터 시작한다. 문서 RAG의 공통 전달 계약은 [QUALIFICATION 문서](03_QUALIFICATION_SCENARIO_TO_ANSWER.md), [RP 문서](04_RP_SCENARIO_TO_ANSWER.md)와 같은 틀을 사용한다. 이 문서는 TABLET에서 달라지는 부분을 중심으로 설명한다.

## 전체 흐름

```text
TABLET matches 확정
├ 고정답변: GREETING_MESSAGE_CONFIRMATION / PASSWORD_CHANGE / PASSWORD_RESET
│            → graph._after_subagent에서 조회 없이 완료 경로
│            → answers.prepare에서 등록 문구 선택(PASSWORD_RESET은 유치조직별)
└ 문서 문의: TABLET_ISSUE
             → registry: tablet_document_search 연결
             → 검색 질문 구성 + 세부 코드별 문서번호 filter
             → 1차 MCP 검색(top_k 1, output_type doc)
             → (tablet_second_search_decision: 본문 60,000자 초과 시 2차 검색 판단 — 아래 "2차 검색" 참고)
             → answers.prepare: MCP 무데이터면 고정답변, 정상이면 RAG 결과를 모음
             → tablet_rag_output
                → 문서 전처리(HTML→Markdown) + 검색 점수 임계값(0.8) 필터
                → 문서 없음: 고정답변
                → answerability(스위치가 켜진 경우만) false: 고정답변
                → 답변 가능: 최종 답변 스트림 준비
→ API에서 스트림 소비 → 최종 LLM 1회 → 출력 검사·SSE
```

TABLET은 같은 업무 안에 문서 RAG 경로와 고정답변 경로가 함께 있다. 문서 경로는 QUALIFICATION·RP와 같은 rag_output_handler 방식이다. 1차 검색은 문서 전체(doc) 단위로 한 건을 가져오고, 2차 검색은 chunk 단위로 여러 건을 가져오도록 payload가 준비되어 있다.

## 주요 파일과 세부시나리오 연결

| 역할 | 코드 |
|---|---|
| 확정된 분류 결과 | [subagents/models.py](../../app/subagents/models.py) SubagentResult.matches |
| 세부 분류 프롬프트 | [tablet/v1 manifest](../../prompts/subagents/tablet/v1/manifest.yaml), [system.md](../../prompts/subagents/tablet/v1/system.md), [scenarios](../../prompts/subagents/tablet/v1/scenarios) |
| 실행 분기 | [graph.py](../../app/graph.py) _after_subagent, _call_mcp |
| 함수 연결 | [mcp/scenarios/registry.py](../../app/mcp/scenarios/registry.py) SCENARIO_HANDLER_REGISTRY |
| 검색·전처리·답변 | [tablet.py](../../app/mcp/scenarios/tablet.py) |
| 답변 가능성 LLM | [answerability.py](../../app/answerability.py) is_answerable |
| 답변 묶음 구성 | [answers.py](../../app/answers.py) prepare |
| 고정답변·RAG 고정 문장 | [fixed_responses.py](../../app/subagents/fixed_responses.py) |

| 상위 시나리오 | 세부 코드 | 의미 | 실행 연결 |
|---|---|---|---|
| TABLET_SUPPORT_DOCUMENTS | TABLET_ISSUE | 태블릿·접수 화면 오류, 접수 중 카드·기능 변경 방법 | tablet_document_search / tablet_rag_output |
| TABLET_FIXED_GUIDANCE | GREETING_MESSAGE_CONFIRMATION | 접수 완료 멘트 의미, 현재 고객 신규·기존 상태 확인 | 고정답변 |
| TABLET_FIXED_GUIDANCE | PASSWORD_CHANGE | 로그인 가능한 상태의 비밀번호 변경·90일 경과 안내 | 고정답변 |
| TABLET_FIXED_GUIDANCE | PASSWORD_RESET | 로그인 불가·비밀번호 분실·초기화 | 고정답변(유치조직별 문구) |

registry에는 TABLET_ISSUE 하나만 등록되어 있다. 나머지 세 detail은 `SUBAGENT_FIXED_RESPONSES`에만 있고 조회 함수가 없다. 고정답변 매핑이 registry보다 먼저 적용되므로, 나중에 같은 코드로 handler를 등록하더라도 고정답변 매핑을 지우지 않으면 handler는 호출되지 않는다. 함수 존재 여부와 현재 실행 여부를 구분해야 한다.

여러 detail이 선택되면 TABLET_ISSUE만 검색하고, 고정답변 detail은 조회 없이 문구를 준비한다. TABLET_ISSUE가 하나의 요청에 여러 번 선택되더라도 정상 RAG 문서는 통합하여 최종 답변 LLM을 한 번 호출한다.

## 세부 분류에서 정하는 값

분류 경계는 [system.md](../../prompts/subagents/tablet/v1/system.md)의 최종 판정 규칙과 시나리오 파일이 정한다. 질문에 `태블릿`이라는 단어가 없어도 신청서, 접수 화면, 다음 버튼, 오류코드, 인증, 전송, 서명, DB·I/O 오류처럼 카드 모집 업무 화면의 문맥이 분명하면 TABLET_ISSUE다. 접수 중 카드 로고·카드 종류·추천 카드·해외용 여부를 바꾸거나 교통카드·후불하이패스 기능을 추가·제외하는 **조작 방법**도 TABLET_ISSUE다. 카드 혜택·추천·비교 자체는 PRODUCT_GUIDE, 일반 입회 자격은 QUALIFICATION, 실적·수수료는 PERFORMANCE_FEE, 상품별 환산 기준은 FEE_POLICY다.

GREETING_MESSAGE_CONFIRMATION은 `감사합니다`, `환영합니다`, `과거에 신청하신 정보가 있습니다` 같은 접수 완료 멘트의 의미, 멘트를 보지 못한 경우의 접수 상태, `이 고객 신규야?` 같은 실제 신규·기존 확인을 다룬다. 가상의 신청자가 충족해야 하는 일반 신규 입회 자격은 이 detail이 아니다.

PASSWORD_CHANGE와 PASSWORD_RESET은 로그인 가능 여부로 나뉜다. 로그인할 수 있는 상태의 일반 변경·90일 경과·임시비밀번호 변경 안내는 PASSWORD_CHANGE, 로그인할 수 없거나 비밀번호를 잊은 경우는 PASSWORD_RESET이다. 유치조직별 안내 방식은 애플리케이션이 처리하므로 분류 단계에서 유치조직구분코드나 지점 정보를 만들지 않는다.

| 파라미터 | 대상 detail | 의미 | 실제 쓰이는 위치 |
|---|---|---|---|
| rag_query | TABLET_ISSUE | 오류 문구·변경 항목을 유지한 완결된 문서 검색 질문 | MCP arguments.query |
| keywords | TABLET_ISSUE | 오류 문구·오류코드·화면명·조작 대상 중심 1~10개 | 검색 시작 로그, answerability 질문, 최종 human_prompt |

고정답변 detail의 parameters는 빈 객체다. `keywords`는 분류 결과에 있지만 **MCP arguments에는 들어가지 않는다.** 검색 결과가 예상과 다를 때 keywords를 바꿔도 검색에는 영향이 없다는 점에 유의한다. 검색에 영향을 주는 값은 rag_query와 문서번호 filter다.

## 조회 전에 고정답변 여부를 먼저 판단한다

`graph.py`의 `_after_subagent()`는 각 match를 `get_subagent_fixed_response()`로 확인한다. 모두 고정답변이면 MCP 단계 없이 완료 경로로 간다. TABLET_ISSUE가 하나라도 있으면 `_call_mcp()`로 가며, `_call_mcp()`는 고정답변 match를 건너뛰고 TABLET_ISSUE만 실행한다.

실제 고정 문장은 `answers.py`의 prepare가 매핑을 다시 읽어 준비한다. 이때 `SubagentFixedResponse.message_for(recruitment_org_type_code)`가 유치조직구분코드에 맞는 문구를 고른다.

| 세부 코드 | 문구 | 유치조직별 분기 |
|---|---|---|
| GREETING_MESSAGE_CONFIRMATION | 해당 문의는 제가 안내할 수 없습니다. 지점으로 문의 부탁드립니다 | 없음 |
| PASSWORD_CHANGE | 비밀번호는 로그인 화면에서 변경할 수 있습니다. 마지막 변경일로부터 90일이 지난 경우에도 로그인 화면의 비밀번호 변경으로 진행해 주세요. | 없음 |
| PASSWORD_RESET | 기본·`10`·`12`: 비밀번호 초기화는 지점으로 문의 부탁드립니다. | `13`(복합): 로그인 화면에서 '비밀번호 초기화'버튼을 눌러서 진행해주세요 |

유치조직구분코드는 API의 `_derive_recruitment_org_type_code()`가 사번 형식으로 만든 값이다(S+숫자 6자리→11, K+숫자 7자리→12, U+숫자 6자리→13, 그 밖에는 None). 분류 LLM이 정하지 않는다. 코드가 None이거나 매핑에 없으면 default_message를 쓴다. 일반(11)은 매핑에 없으므로 default_message(지점 문의)로 처리된다.

## 검색 질문과 외부 인자 준비

`tablet_document_search()`가 1차/2차 payload를 직접 구성한다. 검색 질문은 `parameters.rag_query`를 우선 사용하고 없으면 `context.refined_query`를 쓴다. keywords는 `keyword_list()`로 정규화하며(비어 있으면 질문에서 대체) 검색 시작 로그에만 남고 MCP arguments에는 들어가지 않는다.

문서번호는 `TABLET_DOCUMENT_NUMBER_BY_DETAIL_CODE[detail_code]`에서 얻는다. 등록되지 않은 세부 코드는 오류 없이 기본 문서번호 `ULD_20260002000000000001_00`(태블릿유치 FAQ)를 쓴다. filter는 `doc_id` 목록 문자열로 만든다.

| 인자 | 1차(`rag_search_pass` FIRST) | 2차(`rag_search_pass` SECOND) |
|---|---|---|
| step_code | TABLET_DOCUMENT_SEARCH | TABLET_DOCUMENT_SEARCH_SECOND |
| tool_name | databricks_search_vdb | 같음 |
| name | msl001_search_hybrid | 같음 |
| query | rag_query 또는 refined_query | 같음 |
| columns | `cnk_id, doc_id, tit_nm, orn_nm, cnk_cn` | 같음 |
| top_k | `TABLET_FIRST_SEARCH_NUM_RESULTS` = 1 (정수) | `TABLET_SECOND_SEARCH_NUM_RESULTS` = 30 (정수) |
| dense_weight | 0.5 (실수) | 0.5 (실수) |
| filter | `{"doc_id":["<문서번호>"]}` | 같음 |
| output_type | `TABLET_FIRST_SEARCH_OUTPUT_TYPE` = doc | `TABLET_SECOND_SEARCH_OUTPUT_TYPE` = chunk |

top_k·dense_weight는 문자열이 아니라 정수·실수로 보낸다(코드 주석 "인자 Integer/float 변경"). 검색 시작 로그의 output_type은 1·2차 모두 1차 상수(`TABLET_FIRST_SEARCH_OUTPUT_TYPE`)를 찍는다. 2차 검색 여부는 로그의 step이 아니라 MCP 원장의 `workflow_step_code`로 확인한다.

filter 문자열에는 실제 역슬래시가 없다. 원시 HTTP JSON에서 보이는 `\"`는 문자열 내부 따옴표를 나타내는 JSON 표기일 뿐이다.

## 2차 검색

`tablet_second_search_decision(executions)`는 1차 결과 전체의 본문 글자 수(`tablet_document_character_count`, HTML→Markdown 변환 후 기준)를 합산해 다음 조건을 모두 만족하면 `should_search_again=True`를 돌려준다.

- 모든 1차 검색이 `succeeded` 이고 outcome이 SUCCESS
- 이미 2차 결과가 아님(`workflow_step_code != TABLET_DOCUMENT_SEARCH_SECOND`)
- 전체 글자 수 > `TABLET_DOCUMENT_CHARACTER_THRESHOLD`(60,000)

반환 dict 키(`detail_character_counts`, `total_character_count`, `character_threshold`, `all_first_searches_succeeded`, `already_second`, `should_search_again`)는 QUALIFICATION·RP의 판단 함수와 같은 형태다.

**주의(현재 저장소 상태):** graph의 `_apply_rag_batch_second_search()`는 아직 agent_code가 QUALIFICATION·RP일 때만 판단 함수를 호출한다. 이 저장소에서는 TABLET의 2차 판단 함수가 graph에 연결되어 있지 않아 TABLET은 항상 1차 결과만 사용한다. 내부망처럼 2차 검색을 쓰려면 graph의 해당 분기에 TABLET(`tablet.tablet_second_search_decision`, `tablet.tablet_document_character_count`)을 추가해야 한다.

## MCP 결과가 답변 서비스로 넘어가는 과정

`_call_mcp()`는 TABLET_ISSUE match를 단일 SubagentResult로 감싸 registry에서 handler를 찾고 `run_scenario_handler()`로 실행한다. 결과 terminal은 `mcp_results`, 호출 원장은 `mcp_workflow_results`에 들어간다. TABLET_ISSUE에는 output_handler가 없으므로 adapter는 원본 문서 구조를 그대로 다음 단계에 넘긴다.

answers.prepare는 match 순서대로 다음을 판단한다.

| 순서 | 판단 | 결과 |
|---|---|---|
| 1 | 고정답변 detail | fixed_responses 문구, MCP 결과를 소비하지 않음 |
| 2 | 조회 결과가 부족함 | 실행 흐름 누락 안내 |
| 3 | MCP 무데이터(업무코드 1001 등) | `SUBAGENT_NO_DATA_RESPONSES[("TABLET","TABLET_ISSUE")]` = TABLET NO_DOCUMENTS 문구 |
| 4 | 정상 결과 | ScenarioRagOutputItem으로 모아 rag_output_handler 호출 |

고정답변이 섞이면 조회 결과를 소비하는 순번과 matches 순번이 같지 않다. 고정답변 문장과 RAG 답변은 원래 match 순서대로 합쳐진다.

## 문서 전처리와 점수 필터

`preprocess_tablet_documents()`는 `execution.result`의 `data` 배열을 읽는다. `execution.result`는 이미 structuredContent 본문이므로 `structuredContent` 키를 한 번 더 벗기지 않는다.

| 입력 상태 | 처리 |
|---|---|
| result가 None | `0`을 반환(코드 그대로). 이어지는 점수 필터에서 TypeError가 나므로 실제로는 오류가 된다 |
| result가 object가 아님 | ValueError |
| data가 list가 아님 | ValueError |
| data 행이 object가 아님 | ValueError(순번 포함) |
| 본문이 빈 행 | 해당 행 제외 |

본문은 `content` → `cnk_cn` 순서로 읽고 `html_to_markdown()`(helpers.py)으로 HTML 표·목록·줄바꿈을 Markdown 텍스트로 바꾼다. HTML 태그가 없는 본문은 그대로 둔다.

| 문서 필드 | 원본 |
|---|---|
| document_id | doc_id, 없으면 `<MCP request ID>:tablet-document:<순번>` |
| title | tit_nm, 없으면 `태블릿 조회 문서` |
| source | execution.tool_name |
| content | 위 본문 |
| metadata | detail 코드, MCP request ID, score, 검색 arguments |

이어서 `_filter_tablet_documents()`가 `TABLET_RETRIEVAL_SCORE_THRESHOLDS[detail_code]`(TABLET_ISSUE 0.8) 이상인 score만 남긴다. score가 없거나 숫자가 아니면 제외된다. 임계값이 등록되지 않은 세부 코드가 들어오면 `tablet_rag_output()`이 ValueError를 낸다.

## 답변 가능성 판단과 최종 답변

`tablet_rag_output()`은 items가 비었으면 ValueError를 낸다. 모든 item을 전처리·필터해 문서를 합친다.

통합 문서가 없으면 tablet.py의 `_NO_DOCUMENTS_ANSWER`를 반환한다(metadata `reason=no_retrieval_documents`). 문서가 있으면 `_tablet_batch_query()`로 판단용 질문을 구성한다.

```text
<마스터 보정 질문>
세부 요청:
- TABLET_ISSUE: <rag_query> (키워드: <keywords>)
```

`TABLET_ANSWERABILITY_CHECK_ENABLED`가 True일 때만 `context.answerability.is_answerable(query, documents)`를 호출하고, false이면 `_NOT_ANSWERABLE_ANSWER`로 끝난다. **현재 값은 False**라 답변 가능성 판단 LLM은 호출되지 않는다.

정상이면 `ScenarioRagOutput(answer=_stream_tablet_answer(...), source_documents=documents, metadata={detailScenarioCodes, documentCount, documentCharacterCount, searchPass})`를 반환한다. searchPass는 2차 결과가 섞였으면 SECOND, 아니면 FIRST다.

`_stream_tablet_answer()`의 human_prompt는 다음 순서다.

```text
마스터 보정 사용자 질문
현재 태블릿 세부 시나리오 검색 질문과 키워드 (detail_scenario_code·rag_query·keywords JSON)
같은 에이전트의 이전 대화 이력 (chat_history JSON)
검색·임계값·Reranking을 통과한 태블릿 문서 (documents[0]의 content JSON 문자열)
```

LLM에는 **첫 번째 문서의 content만** 들어간다. 1차 doc 검색은 한 건이라 문제없지만, 2차 chunk 검색을 연결하면 나머지 chunk는 답변 입력에서 빠진다는 점에 유의한다. system 메시지는 `context.system_prompt`(rag/system.md + tablet_issue.md)다. `context.llm`이 None이면 RuntimeError를 낸다(테스트용 대체 문장 없음). 스트림이 끝나면 `collect_llm_usage()`로 입력·출력 토큰과 LLM 소요시간을 로그로 남긴다.

### 고정 문구 위치

TABLET RAG의 문서 없음·답변 불가 문구는 tablet.py 상단의 `_NO_DOCUMENTS_ANSWER`, `_NOT_ANSWERABLE_ANSWER`다. `fixed_responses.py`의 `RAG_FIXED_RESPONSES[("TABLET", …)]`와 MCP 무데이터 문구(`SUBAGENT_NO_DATA_RESPONSES[("TABLET","TABLET_ISSUE")]`)는 tablet.py가 읽지 않으며 문장도 다르다. 문구를 맞추려면 두 곳을 함께 본다.

## 공통 전달 계약과 오류 구분

세부시나리오 전체는 SubagentResult.matches에 있다. 최상위 detail_scenario_code는 첫 번째 대표값이다. graph._call_mcp는 각 조회 match를 단일 SubagentResult로 만들고 registry에서 handler를 찾는다. 고정답변 match는 조회하지 않으며, 조회한 detail의 terminal만 mcp_results에 들어간다. 중간 호출 원장은 mcp_workflow_results에 보관된다.

조회 handler의 parameters와 실제 arguments는 구분한다. runtime은 context.call을 받아 executor.execute로 전달하고 McpExecutionResult로 결과를 관리한다. 원본은 execution.result, 상태는 outcome·succeeded·business_code로 확인한다. 호출 예외, 도구 오류, 정상 NO_DATA는 서로 다르다.

answers.prepare는 고정답변·실패·결과 개수 불일치·MCP 무데이터를 먼저 처리한다. 정상 문서 결과는 ScenarioRagOutputItem으로 모아 등록된 rag_output_handler에 전달한다. 한 agent의 RAG detail은 동일한 batch handler를 써야 하며, 다르면 ValueError다.

TABLET에서 "답할 문서가 없다"는 결과는 세 가지로 나뉜다. MCP 자체가 NO_DATA일 수 있고, 검색 결과를 전처리한 뒤 본문 있는 문서가 0개일 수 있으며, 문서는 있으나 answerability가 false일 수 있다. MCP NO_DATA는 fixed_responses의 무데이터 문구, 전처리·점수 필터 후 0건은 tablet.py의 `_NO_DOCUMENTS_ANSWER`, answerability false는 `_NOT_ANSWERABLE_ANSWER`를 쓴다. 문구가 같다고 원인이 같은 것은 아니므로 로그로 구분한다.

| 상황 | 결과 | 답변 LLM |
|---|---|---|
| 고정답변 detail | fixed_responses 문구 | 호출 안 함 |
| MCP 실패·실행 결과 누락 | 공통 오류 응답 | 호출 안 함 |
| MCP NO_DATA | fixed_responses 무데이터 문구 | 호출 안 함 |
| 전처리·점수 필터 후 문서 0건 | tablet.py `_NO_DOCUMENTS_ANSWER` | 호출 안 함 |
| answerability false(스위치 켠 경우) | tablet.py `_NOT_ANSWERABLE_ANSWER` | 호출 안 함 |
| 정상 | 답변 스트림 | 1회 |

## 답변 스트리밍과 SSE의 시점

문서 RAG의 ScenarioRagOutput.answer는 완성된 문자열이 아니라 async iterator다. rag_output_handler가 반환됐다는 것은 문서와 답변 스트림이 준비됐다는 뜻이다. 최종 답변 LLM은 API가 iterator를 소비할 때 실행되므로 prepare 종료 시간을 답변 LLM 완료 시간이라고 기록하면 안 된다.

API는 모델 토큰 조각을 문장 단위로 모아 OUTPUT 가드레일 검사 후 전송한다. 생성 청크마다 로그를 찍지 않는다. 출력 차단이나 연결 종료로 소비가 멈추면 정상 스트리밍 완료 로그가 없을 수 있다. LLM 스트리밍 도중 예외는 `log_failure_diagnostic`으로 진단을 남긴 뒤 다시 raise한다.

답변 출처는 source_documents로 전달된다. 이력 저장·최종 이벤트·Langfuse 기록은 API 공통 흐름을 따른다. token_usage는 요청 전체 사용량이며, 서브 분류·answerability·답변 생성 LLM이 합산된다. MCP 호출 자체를 LLM 토큰으로 세지는 않는다. 고정답변만 선택된 요청은 서브 분류 LLM 외에 추가 LLM 사용량이 없다.

## 코드 위치별 기본 점검

| 위치 | 확인할 내용 |
|---|---|
| graph._run_subagent 종료 | matches 전체와 TABLET_ISSUE의 rag_query·keywords |
| graph._after_subagent | 고정답변 대상과 MCP 필요 여부 |
| answers.prepare 고정답변 분기 | 유치조직구분코드와 선택된 문구 |
| graph._call_mcp | registry handler 선택, terminal 상태 |
| tablet_document_search | 검색 질문, 문서번호 filter, 1·2차 step |
| preprocess_tablet_documents / _filter_tablet_documents | data 형식, content 매핑, score 임계값 통과 수 |
| tablet_rag_output | 문서 없음 / answerability false / 스트림 준비 분기 |
| _stream_tablet_answer | 실제 최종 LLM 시작·정상 소비 완료 |
| api.py | 출력 검사·차단·프론트 전송·종료 |

공통 registry/runtime/client 계약은 [PERFORMANCE_FEE 문서](02_PERFORMANCE_FEE_SCENARIO_TO_ANSWER.md)에서도 설명한다. 다만 그 문서의 detail별 answer_handler 방식과 여기의 통합 rag_output_handler 방식은 서로 다르다.

## 단계별 logger 삽입 가이드

아래는 문서용 예시이며 실행 코드에는 적용하지 않았다. 동일 위치의 기존 로그를 교체하여 중복을 줄인다. 로그 순번 없이 `[SUBAGENT]`, `[MCP]`, `[ANSWER]`로 역할을 구분하고 기존 request_id 등 추적 필드를 유지한다. 정상 완료와 예외 로그를 구분하며 기존 예외 진단·raise는 삭제하지 않는다.

tablet.py 자체 로그는 이미 `[SUBAGENT]`/`[ANSWER]` 형식으로 들어 있다(아래 "tablet.py에 이미 있는 로그"). graph·answers·api 쪽 예시만 필요할 때 추가한다. 시간 측정 파일에 없는 import만 추가한다. 로그 포맷에 파일·줄 번호가 이미 있으므로 함수별 직접 logger 호출 위치가 표시된다.

```python
from time import perf_counter
from app.observability import logger
```

### 최종 분류와 실행 연결

**파일:** graph.py, `_run_subagent()`의 상태 결합 이후 `return update` 직전. 전체 매칭을 확인한다.

```python
if result.agent_code == "TABLET":
    logger.info(
        "[SUBAGENT] 세부시나리오 확정 | 에이전트=%s | 세부코드=%s",
        result.agent_code,
        [item.detail_scenario_code for item in result.matches],
    )
```

**파일:** graph.py, `_after_subagent()`의 `requires_mcp = len(fixed_details) < len(subagent.matches)` 바로 다음. 기존 `======== 서브에이전트 이후 라우팅` 로그를 대체할 수 있다.

```python
if subagent.agent_code == "TABLET":
    logger.info(
        "[SUBAGENT] 실행 분기 | 매칭수=%d | 고정답변=%s | 다음단계=%s",
        len(subagent.matches),
        fixed_details,
        "MCP" if requires_mcp else "고정답변",
    )
```

**파일:** graph.py, `_call_mcp()`에서 function_handler의 None 검사 이후, run_scenario_handler 호출 전.

```python
if single.agent_code == "TABLET":
    logger.info(
        "[MCP] 실행 연결 | 세부시나리오=%s | handler=%s",
        single.detail_scenario_code,
        function_handler.code,
    )
```

### 고정답변 선택

**파일:** answers.py, `prepare()`의 `if fixed_response is not None:` 안에서 `selected_message`를 만든 뒤 continue 전. 기존 `======== 서브에이전트 모집인 구분별 고정 답변 준비` 로그를 대체할 수 있다.

```python
if agent_code == "TABLET":
    logger.info(
        "[ANSWER] 고정답변 선택 | 에이전트=TABLET | 세부시나리오=%s | 유치조직구분코드=%s | 답변길이=%d",
        detail_code,
        recruitment_org_type_code or "없음",
        len(selected_message),
    )
```

PASSWORD_RESET 문구가 예상과 다르면 이 로그의 유치조직구분코드를 먼저 확인한다. 코드가 없으면 default_message가 나가는 것이 정상이다.

### MCP 무데이터 안내

**파일:** answers.py, `prepare()`의 `if is_no_data:` 안에서 `no_data_message`를 만든 뒤 continue 전.

```python
if agent_code == "TABLET":
    logger.info(
        "[ANSWER] MCP 무데이터 안내 | 에이전트=TABLET | 세부시나리오=%s | 업무코드=%s | LLM사용=False",
        detail_code,
        mcp.business_code,
    )
```

### tablet.py에 이미 있는 로그

내부망 tablet.py에는 아래 로그가 이미 들어 있으므로 별도로 추가하지 않는다.

| 위치 | 로그 |
|---|---|
| tablet_document_search | `[SUBAGENT] [MCP] 문서 검색 시작` / `문서 검색 반환`(결과·업무코드·소요시간) |
| tablet_rag_output | `[ANSWER] RAG 고정답변 … 임계점수 통과 문서 없음` |
| tablet_rag_output(스위치 켠 경우) | `[ANSWER] 답변 가능성 판단`, `[ANSWER] RAG 고정답변 … 답변 가능성 판별 false` |
| _stream_tablet_answer | `[ANSWER] 답변 스트리밍 시작`, `[ANSWER] 답변 LLM 완료`(토큰·LLM시간), `[ANSWER] 답변 스트리밍 소비 완료` |

스트리밍 소비 완료 시간에는 yield 이후 소비자의 출력 검사·전송 대기도 포함될 수 있다. 순수 LLM 시간은 `답변 LLM 완료` 로그의 LLM소요시간을 본다.

### API 출력 결과 확인

**파일:** api.py, 답변 출력 루프 이후 기존 `if output_blocked:` 바로 위. token 반복문 안에 넣지 않는다.

```python
if result.classification.agent_code == "TABLET":
    logger.info("[ANSWER] 출력 판정 | 에이전트=TABLET | BLOCK=%s", output_blocked)
```

BLOCK=False가 검사 활성화·실제 검사 성공까지 모두 보장하는 것은 아니다. 설정·fail-open은 별도 확인한다.

## 정상·분기 로그를 읽는 순서

```text
세부시나리오 확정 → 실행 분기
→ (고정답변만) 고정답변 선택 → 출력 판정
→ (TABLET_ISSUE) 실행 연결 → 문서 검색 시작·반환
→ MCP 무데이터 안내 또는 전처리
→ (스위치 켠 경우) 답변 가능성 판단 → 답변 스트리밍 시작 → 답변 LLM 완료
→ 정상 소비 완료 또는 중단 → 출력 판정
```

| 요청 상태 | 확인할 흐름 |
|---|---|
| 고정답변 detail 하나 | 실행 분기(고정답변) → 고정답변 선택. 검색 로그 없음 |
| PASSWORD_RESET + 복합 사번 | 고정답변 선택의 유치조직구분코드=13 → 링크 문구 |
| TABLET_ISSUE 정상 | 검색 반환 → 스트리밍 시작 → 답변 LLM 완료 |
| FAQ 문서가 검색되지 않음 | 검색 반환 NO_DATA → 무데이터 안내 |
| 문서는 왔으나 점수 미달 | 임계점수 통과 문서 없음 → `_NO_DOCUMENTS_ANSWER` |
| 문서는 있으나 답이 없음(스위치 켠 경우) | 판단 false → `_NOT_ANSWERABLE_ANSWER` |
| TABLET_ISSUE + 고정 detail 혼합 | 고정답변 선택과 TABLET_ISSUE 경로가 모두 나오고 match 순서로 합쳐짐 |

이 저장소의 graph는 TABLET 2차 판단을 호출하지 않으므로 `RAG 요청 전체 문서 길이 판정` 로그는 TABLET에서 나오지 않는다. 서브 분류 LLM, answerability LLM, 최종 답변 LLM을 서로 다른 단계로 구분한다.

## 유지보수와 장애 확인 순서

| 현상 | 먼저 확인할 위치 |
|---|---|
| 태블릿 오류 질문이 다른 업무로 감 | 마스터 의도분류, tablet system.md 경계 |
| 접수 화면 조작인데 PRODUCT_GUIDE로 감 | 01_tablet_issue.md 선택 범위와 PRODUCT_GUIDE 경계 |
| 비밀번호 변경/초기화가 뒤바뀜 | 03_password_management.md 로그인 가능 여부 기준 |
| 초기화 문구가 유치조직과 다름 | API 사번 → 유치조직구분코드, fixed_responses messages_by_recruitment_org_type |
| 검색 결과 없음 | 문서번호 filter, 검색명, MCP 도구 상태 |
| 문서는 왔는데 NO_DOCUMENTS | data 형식, content/cnk_cn 매핑, score와 임계값 0.8 |
| 문서는 있는데 NOT_ANSWERABLE | batch_query, 문서 내용, answerability 결과 |
| prepare는 끝났는데 답변이 늦음 | 지연 실행되는 _stream_tablet_answer와 출력 검사 |
| 답변 일부만 전송 | LLM 스트림 오류, OUTPUT 차단, 연결 종료 구분 |

| 요구사항 | 변경 위치 |
|---|---|
| 어떤 질문을 TABLET_ISSUE/고정 detail로 보낼지 | prompts/subagents/tablet/v1 |
| 고정 문구·유치조직별 문구·링크 | fixed_responses.py `("TABLET", …)` |
| FAQ 문서 교체·세부 코드별 문서 | tablet.py `TABLET_DOCUMENT_NUMBER_BY_DETAIL_CODE` |
| 검색 건수·output_type | tablet.py `TABLET_FIRST/SECOND_SEARCH_NUM_RESULTS`, `TABLET_FIRST/SECOND_SEARCH_OUTPUT_TYPE` |
| 검색 인덱스·컬럼·가중치 | `tablet_document_search()`의 payload |
| 2차 검색 기준 글자 수 | `TABLET_DOCUMENT_CHARACTER_THRESHOLD` |
| 점수 임계값 | `TABLET_RETRIEVAL_SCORE_THRESHOLDS` |
| 응답 컬럼명 변경 | `preprocess_tablet_documents`, `tablet_document_character_count` |
| answerability 켜기/끄기 | `TABLET_ANSWERABILITY_CHECK_ENABLED` |
| 문서 없음·답변 불가 문구 | tablet.py `_NO_DOCUMENTS_ANSWER`, `_NOT_ANSWERABLE_ANSWER` |

## 로컬과 원본 비교 시 확인할 사항

사용자가 설명한 원본은 세부 기능이 연결된 상태다. 다음은 로컬 코드에서 확인된 사실이며 원본도 동일하다는 뜻이 아니다.

- `answers.py`의 `AnswerPromptBundle.system_for()`가 manifest `scenario_answer_prompts.TABLET.TABLET_ISSUE`의 [tablet_issue.md](../../prompts/answer-generation/v1/rag/tablet/tablet_issue.md)를 공통 `rag/system.md` 뒤에 붙여 `context.system_prompt`로 넘긴다. 답변 형식(FAQ 답변 컬럼 원문 그대로)은 이 파일이 정한다.
- registry의 TABLET_ISSUE는 `answer_stream_policy="guard_each_chunk"`다. 출력 검사는 문장·줄 단위로 하므로 FAQ 표를 그대로 옮기면 표 한 줄마다 검사가 일어난다.
- tablet.py는 내부망 코드를 옮긴 것이다. 단 `html_to_markdown()`은 내부망 helpers 구현을 받지 못해 이 저장소에서 표준 라이브러리로 새로 작성했다. 내부망 구현과 출력 형식이 다를 수 있다.
- TABLET 2차 검색 판단은 graph에 연결되어 있지 않다(위 "2차 검색" 참고).
- 고정답변 세 detail은 로컬에서 handler가 없다. 원본에서 접수 상태 조회 같은 실제 조회 기능이 연결되어 있다면 registry와 fixed_responses 등록 상태를 함께 확인한다.

핵심 인수인계 단위는 **세부 코드 → 고정답변 여부 → 문서번호 filter와 검색 질문 → 전처리 → answerability → 답변 스트림 → 출력 검사**다. 이 레포의 코드와 로그의 정상 동작을 설명하는 문서이며 운영 데이터·LLM 응답 품질을 검증한 결과서는 아니다.

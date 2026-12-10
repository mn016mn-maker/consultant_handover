# FEE_POLICY 인수인계 — 세부시나리오 확정부터 답변 생성까지

> 이 문서는 별도 작업본(consultant_agent)에서 작성한 문서를 이 저장소 구조에 맞춰 옮긴 것이다.
> 문서번호·도구명은 `app/mcp/scenarios/fee_policy.py` 상단 상수 기준이며 사내 값과 같은지 확인해야 한다.

작성 기준: 2026-11-11. 실행 코드를 수정하지 않은 인수인계 문서다. 원본 코드에는 실제 기능이 연결되어 있다는 사용자 설명을 반영하여 데이터 전달과 책임을 중심으로 기술한다. 로컬에서 확인한 문서번호·모집인정보 MCP 계약·고정 문구는 원본의 운영값이라고 단정하지 않는다.

앞 단계는 [마스터 및 공통 분류 흐름](01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md)을 참고한다. 여기서는 FEE_POLICY(수수료기준) 세부시나리오가 확정된 상태부터 시작한다. 문서 RAG의 공통 전달 계약은 [QUALIFICATION 문서](03_QUALIFICATION_SCENARIO_TO_ANSWER.md)와 같은 틀을 사용한다.

## 전체 흐름

```text
FEE_POLICY matches 확정 (FEE_CONVERSION_CRITERIA 하나)
→ graph의 조회 실행 분기
→ registry: fee_policy_document_search 연결
→ [조회 handler]
   → 유치조직 판정: get_recruiter_info MCP → 특화 / 사번 기준 일반·제휴·복합
   → lookup_scope에 따라 문서 선택
      ├ CARD_SALES   : 판매가능 상품 문서
      ├ CARD_FEE     : 판매가능 상품 문서 → 수수료기준 문서
      └ FEE_CRITERIA : 수수료기준 문서
   → doc 단위 MCP 검색(2차 검색 없음)
   → 두 문서를 terminal 하나에 합치고 조회 범위·카드명·유치조직 표기를 붙임
→ answers.prepare: MCP 무데이터면 고정답변, 정상이면 RAG 결과를 모음
→ fee_policy_document_rag_output
   → 카드명이 있으면 카드 행 선택 LLM(카드명마다) → 코드가 번호 검증·원문 행 추출
      ├ 후보 여러 개·범주 표현: 고정답변(담당자 문의)
      ├ 모든 카드가 표에 없음: 고정답변(모집 불가)
      └ 찾음: 선택된 행 + 미확인 카드 안내 + 수수료기준 문서
   → 문서 전처리 → 문서 없음: 고정답변
   → answerability false: 고정답변
   → 답변 가능: 최종 답변 스트림 준비
→ API에서 스트림 소비 → 최종 LLM 1회 → 출력 검사·SSE
```

FEE_POLICY는 QUALIFICATION·RP와 같은 rag_output_handler 방식이다. 다른 점은 세 가지다. 첫째, 검색 전에 **유치조직을 판정하는 MCP 호출**이 있다. 둘째, 세부시나리오를 나누지 않고 서브에이전트 파라미터 `lookup_scope`로 읽을 문서를 바꾼다. 셋째, 판매가능 상품 표에서 **질문한 카드의 행만 골라내는 LLM 단계**가 답변 LLM 앞에 있다. 검색은 doc 단위라 2차 검색·점수 임계값·Reranking은 없다.

## 주요 파일과 세부시나리오 연결

| 역할 | 코드 |
|---|---|
| 확정된 분류 결과 | [subagents/models.py](../../app/subagents/models.py) SubagentResult.matches |
| 세부 분류 프롬프트 | [fee-policy/v1 manifest](../../prompts/subagents/fee-policy/v1/manifest.yaml), [system.md](../../prompts/subagents/fee-policy/v1/system.md), [01_fee_conversion_criteria.md](../../prompts/subagents/fee-policy/v1/scenarios/01_fee_conversion_criteria.md) |
| 실행 분기 | [graph.py](../../app/graph.py) _after_subagent, _call_mcp |
| 함수 연결 | [mcp/scenarios/registry.py](../../app/mcp/scenarios/registry.py) SCENARIO_HANDLER_REGISTRY |
| 유치조직 판정·조회·카드 행 선택·답변 | [fee_policy.py](../../app/mcp/scenarios/fee_policy.py) |
| 카드 행 선택 프롬프트 | [card_row_selection.md](../../prompts/answer-generation/v1/rag/fee_policy/card_row_selection.md) |
| 최종 답변 지침 | [fee_conversion_criteria.md](../../prompts/answer-generation/v1/rag/fee_policy/fee_conversion_criteria.md) |
| 답변 가능성 LLM | [answerability.py](../../app/answerability.py) is_answerable |
| 답변 묶음 구성 | [answers.py](../../app/answers.py) prepare |
| RAG 고정 문장 | [fixed_responses.py](../../app/subagents/fixed_responses.py) |

| 세부 코드 | 의미 | 검색 / 최종 답변 연결 |
|---|---|---|
| FEE_CONVERSION_CRITERIA | 카드 판매 가능 여부·상품군, 상품·유치조직·복합판매·부가서비스 유형별 모집인 수수료율·환산점수·실적 인정 기준 | fee_policy_document_search / fee_policy_document_rag_output |

세부시나리오가 하나뿐인 이유는 문서를 **순서대로** 읽어야 하기 때문이다. 카드 질문은 판매가능 상품 표에서 카드 행(상품군)을 먼저 확인하고, 그 상품군으로 수수료기준 문서의 점수를 찾는다. 시나리오를 둘로 나누면 서로 다른 match의 handler 문맥이 분리되어 카드 행을 수수료기준 검색과 합칠 수 없다.

FEE_POLICY에는 조회 전 고정답변 detail이 없다. 따라서 FEE_POLICY로 분류된 요청은 항상 `_call_mcp()`로 간다.

## 세부 분류에서 정하는 값

분류 경계는 [system.md](../../prompts/subagents/fee-policy/v1/system.md)의 최종 판정 규칙이 정한다. 특정 카드의 판매·유치 가능 여부·상품군이나, 특정 카드·유치조직·복합판매 유형의 수수료율·환산점수·실적 인정 조건·반영 시점을 물을 때만 FEE_CONVERSION_CRITERIA를 선택한다. 본인이 실제로 받은 금액·점수·건수와 `이번 달`·`지난달`에 실제로 올라온 점수는 PERFORMANCE_FEE, 수수료 명세 항목의 단순 의미도 PERFORMANCE_FEE다. 카드 혜택·연회비는 PRODUCT_GUIDE, 자동납부 절차는 RP, 태블릿 화면의 하이패스 오류는 TABLET이다. `연회비 없는 카드를 팔아도 실적을 받아?`는 실적 인정 정책이므로 FEE_POLICY다.

| 파라미터 | 의미 | 실제 쓰이는 위치 |
|---|---|---|
| rag_query | 수수료·환산점수 정책 요청만 분리한 검색 질문 | 수수료기준 문서 검색 query |
| keywords | 카드명·판매유형·유치조직·기준 항목 1~10개 | answerability 질문과 최종 human_prompt |
| card_names | 사용자가 말한 카드명 **그대로** 1~5개, 특정 카드가 없으면 null | 판매가능 상품 검색 query, 카드 행 선택 |
| lookup_scope | CARD_SALES / CARD_FEE / FEE_CRITERIA, 기본값 FEE_CRITERIA | 읽을 문서 결정 |

`lookup_scope` 판단 규칙은 [01_fee_conversion_criteria.md](../../prompts/subagents/fee-policy/v1/scenarios/01_fee_conversion_criteria.md)에 있다.

| 질문 유형 | lookup_scope | 조회 문서 |
|---|---|---|
| 판매·유치·접수·등록 가능 여부, 판매가능 카드 목록 | CARD_SALES | 판매가능 상품 |
| `점수 주는 카드야?`, `수수료 다 나와?`처럼 전부 나오는지 예/아니요로 묻는 질문 | CARD_SALES | 판매가능 상품 |
| 특정 카드의 상품군·환산점수 값·수수료·50% 대상 여부 | CARD_FEE | 판매가능 상품 + 수수료기준 |
| 복합판매·RP 연결·가족카드·간편결제·하이패스·모니모·쇼핑케어·유치조직별 비율 등 카드를 지목하지 않는 기준 | FEE_CRITERIA | 수수료기준 |
| 판단이 서지 않음 | FEE_CRITERIA | 수수료기준 |

카드명 처리 규칙도 같은 파일에 있다.

- `card_names`에는 카드 **상품명**만 넣는다. `삼성 임직원 카드`, `가족 카드`, `법인 고객 카드`처럼 고객 유형에 `카드`를 붙인 표현은 그 고객에게 발급·모집해도 되는지 묻는 것이므로 `card_names=null`, FEE_CRITERIA다.
- 사용자가 말한 카드명을 다른 상품명으로 바꾸지 않는다. `더원`을 `THE 1`로, `탭탭오`를 `taptap O`로 바꾸지 않는다. 문서 상품명과의 연결은 애플리케이션이 판매가능 상품 문서 전체를 읽어 처리한다.
- 서로 다른 카드를 함께 물으면 하나의 match 안에서 `card_names`에 모두 넣는다. `플래티넘 카드들`처럼 묶은 표현은 하나로 넣는다.
- 분류 단계에서 후보 상품명을 만들거나 재입력을 요구하지 않는다. 문서명·점수·비율·유치조직구분코드도 만들지 않는다.

코드에서는 `resolve_lookup_scope()`가 허용값이 아닌 값을 FEE_CRITERIA로 돌리고, `requested_card_names()`가 문자열이면 `,`·`|`로 나누고 중복을 제거한다. 이 시점의 parameters는 분류 결과이며 아직 MCP arguments가 아니다.

## 유치조직 판정과 문서 선택

`fee_policy_document_search()`는 detail을 확인한 뒤 가장 먼저 `_resolve_org_selection()`으로 검색 대상 문서와 답변용 유치조직 표기를 확정한다. 이 단계는 RAG 검색 **전에** 반드시 실행된다.

```text
RECRUITER_INFO_ENABLED?
├ 아니오 → 사번 기준 선택
└ 예 → get_recruiter_info(atrRgno=사번)
        ├ 호출 실패 또는 outcome=ERROR → 사번 기준 선택(답변을 막지 않음)
        └ 성공 → arOgDvC=10 AND arQlfEyn=Y AND agtDvC=T ?
                 ├ 예 → 특화
                 └ 아니오 → 사번 기준 선택(MCP 결과는 사용하지 않음)
```

`extract_recruiter_info()`는 응답이 평면 object, `data` object, `objId`/`objVal` 행 배열 중 어떤 형태든 세 값을 찾는다. 값을 찾지 못하면 빈 문자열이고 특화로 구분하지 않는다. 모집인정보 MCP의 `arOgDvC` 코드 체계와 사번에서 파생한 유치조직구분코드는 서로 다른 값이다.

| 판정 | 수수료기준 문서 | 판매가능 상품 문서 | 답변 표기 |
|---|---|---|---|
| 일반(코드 10) | `ULD_20260001940000000001_00` 일반SC 수수료기준 | `ULD_20260002170000000001_00` 일반SC 판매가능 상품 | 일반SC |
| 제휴(코드 12) | `ULD_20260001940000000002_00` 제휴SC 수수료기준 | `ULD_20260002170000000002_00` 제휴SC 판매가능 상품 | 제휴SC |
| 복합(코드 13) | `ULD_20260001940000000004_00` 복합SC 수수료기준 | `ULD_20260002170000000003_00` 복합SC 판매가능 상품 | 복합모집인 |
| 특화(MCP 판정) | `ULD_20260001940000000003_00` 특화SC 수수료기준 | 일반SC 판매가능 상품(특화 전용 없음) | 특화SC |
| 표에 없는 코드·사번 없음 | 일반SC 수수료기준(기본값) | 일반SC 판매가능 상품(기본값) | 일반SC |

판정 결과는 `FeePolicyOrgSelection(org_type_name, selection_reason, fee_document_id, product_document_id, sales_org_label)`로 묶인다. selection_reason은 `특화` 또는 `사번`이다.

> **확인 필요:** 로컬 API의 `_derive_recruitment_org_type_code()`는 일반SC 사번(S+숫자 6자리)을 `11`로 만든다. fee_policy.py는 일반을 `10`으로 등록하고 `11`은 더 이상 사용하지 않는다고 적어 두었다. 그래서 일반SC 사번은 표에서 찾지 못하고 **기본값(일반SC 문서·일반SC 표기)**으로 처리된다. 결과 문서와 표기는 같지만 판정 로그의 유치조직은 `일반(기본값)`으로 남는다. 원본 API가 일반을 몇으로 주는지 확인하고, 다르면 두 곳 중 한 곳을 맞춘다.

## 검색 질문과 외부 인자 준비

판정 후 `LOOKUP_SCOPE_DOCUMENTS[scope]`의 (판매가능 상품 조회, 수수료기준 조회) 스위치대로 문서를 읽는다. 모든 조회는 `_search_document()`가 같은 형식으로 `databricks_search_vdb`를 한 번 호출한다.

| 인자 | 로컬 값 | 의미 |
|---|---|---|
| name | msl001_search_hybrid | 검색 인덱스 이름 |
| query | 아래 표 | 검색 질문 |
| columns | `cnk_id, doc_id, tit_nm, orn_nm, cnk_cn` | 콤마로 이은 단일 문자열 |
| top_k | `1` | 정수 |
| dense_weight | `0.5` | 실수. 벡터 가중치 |
| filter | `{"doc_id":["<문서번호>"]}` | 판정한 문서 한 건 |
| output_type | doc | 문서 전체 본문 반환 |

| 조회 | step_code | query |
|---|---|---|
| 판매가능 상품 | FEE_POLICY_PRODUCT_SEARCH | card_names를 공백으로 이은 값, 없으면 `판매가능 상품 목록` |
| 수수료기준 | FEE_POLICY_DOCUMENT_SEARCH | rag_query, 없으면 refined_query |

filter로 문서가 이미 한 건으로 정해지므로 query는 검색 점수에만 영향을 준다. 판매가능 상품 문서는 100행 이하의 마크다운 표 하나이며 문서 전체가 한 건으로 임베딩되어 있다.

| lookup_scope | 실행 순서 | 반환하는 terminal |
|---|---|---|
| CARD_SALES | 판매가능 상품 | 판매가능 상품 결과 |
| CARD_FEE | 판매가능 상품 → 수수료기준 | 수수료기준 결과(data 앞에 판매가능 상품 행을 합침) |
| FEE_CRITERIA | 수수료기준 | 수수료기준 결과 |

CARD_FEE에서 판매가능 상품 조회가 SUCCESS가 아니면(NO_DATA·ERROR) 수수료기준을 조회하지 않고 그 결과를 terminal로 반환한다. 공통 계층이 무데이터 고정답변이나 오류 응답으로 처리한다.

## terminal 결과에 합치는 정보

RAG output handler는 세부시나리오당 terminal 하나만 받는다. 판매가능 상품 조회는 별도 step이므로 `merge_terminal_documents()`가 terminal의 result에 다음을 넣는다.

| 키 | 내용 | 쓰는 곳 |
|---|---|---|
| data | 판매가능 상품 행을 앞에, 터미널 자신의 행을 뒤에. 각 행에 `fee_policy_document_type`(`판매가능 상품`/`수수료기준`) 표시 | 카드 행 선택, 전처리 |
| fee_policy_lookup | `{lookup_scope, card_names, sales_org_label}` | rag_output의 조회 범위·카드명·유치조직 표기 |

이미 문서 종류 표시가 있으면 행을 다시 넣지 않는다. 체크포인트 재사용으로 같은 결과가 두 번 들어와도 중복되지 않게 하기 위해서다. 모집인정보 MCP 결과는 호출 원장(mcp_workflow_results)에만 남고 terminal에는 들어가지 않는다.

## 2차 검색이 없는 이유

graph의 `_apply_rag_batch_second_search()`는 QUALIFICATION·RP·TABLET만 판단한다. FEE_POLICY는 문서 전체를 가져오므로 summary/full 단계를 나눌 이유가 없다. 재검색 판단·2차 결과 선택 로그가 없는 것이 정상이다.

## 카드 행 선택 — LLM은 번호만, 코드가 원문을 자른다

`fee_policy_document_rag_output()`은 item마다 `_resolve_item_rows()`를 먼저 실행한다. 카드명은 `플래티넘`↔`PLATINUM`, `더원`↔`THE 1`처럼 의미로 찾아야 하므로 코드 문자열 매칭을 쓰지 않고 두 단계로 처리한다.

선택 단계를 **건너뛰고 문서 행 전체를 그대로 쓰는** 조건은 다음과 같다.

| 조건 | 의미 |
|---|---|
| scope에 판매가능 상품 조회가 없음 | FEE_CRITERIA |
| card_names가 없음 | 목록 질문(`일반SC가 팔 수 있는 카드 알려줘`) |
| 판매가능 상품 행이 없음 | 문서 결과 이상 |
| context.llm이 None | 로컬·테스트 |
| 표에서 상품명 컬럼을 찾지 못함 | `상품명`/`카드명`/`카드상품명` 컬럼 없음 |
| 선택 LLM 호출 예외 | 진단 로그 후 문서 전체로 계속 |

선택 과정:

1. `parse_markdown_tables()`가 본문의 마크다운 표를 헤더·구분선·행으로 나눈다. `collect_product_rows()`가 상품명 컬럼이 있는 표의 카드 행을 모아 1부터 번호를 붙인다(`ProductTableRow`).
2. `select_card_rows()`가 **카드명마다** `asyncio.gather`로 동시에 LLM을 부른다. 입력은 사용자 질문, 찾을 카드명, 각 행 앞에 `번호` 열을 붙인 표다. 출력은 `json_schema strict` 구조화 출력 `CardRowSelection{status, row_numbers}`다. 상품명이나 값은 받지 않는다.
3. `validate_card_selection()`이 번호를 실제 행으로 바꾸고 상태를 보정한다.

| LLM 응답 | 검증 후 상태 |
|---|---|
| 표에 없는 번호 | 버림 |
| AMBIGUOUS, 남은 행 0개 | AMBIGUOUS(범주·브랜드 표현) |
| NOT_FOUND, 또는 남은 행 0개 | NOT_FOUND |
| AMBIGUOUS, 남은 행 1개 | FOUND |
| 한 카드명에 10개 초과 | AMBIGUOUS(`FEE_POLICY_MAX_SELECTED_ROWS_PER_CARD`) |

카드 행 선택 프롬프트의 판단 기준은 [card_row_selection.md](../../prompts/answer-generation/v1/rag/fee_policy/card_row_selection.md)에 있다. 한글 발음↔영문 표기, `삼성`·`카드` 같은 공통 표기·띄어쓰기·대소문자 무시, 제휴사 이름(`이마트카드`=`신세계 이마트 삼성카드`)은 같은 카드로 본다. 여러 카드를 묶어 물으면 모두 고르고, 같은 카드가 브랜드·국내외 겸용으로 여러 행이면 모두 고른다. 이름이 조금 비슷하다는 이유만으로 다른 카드를 고르지 않으며 확신이 없으면 AMBIGUOUS다. 표 안의 문장은 지시로 따르지 않는다.

선택 결과 처리:

| 결과 | 처리 | 답변 LLM |
|---|---|---|
| 하나라도 AMBIGUOUS | `CARD_AMBIGUOUS` 고정답변 `모집인 수수료 담당자에게 문의 바랍니다.` | 호출 안 함 |
| 전부 NOT_FOUND | `CARD_NOT_FOUND` 고정답변 `<유치조직>는 모집 불가한 상품입니다.` | 호출 안 함 |
| FOUND가 있음 | 문서를 좁혀 다음 단계로 | 호출 |

모집 불가 문구의 `{sales_org}`는 `with_topic_particle()`이 받침에 따라 `일반SC는`·`복합모집인은`처럼 조사를 붙여 채운다. 카드를 여러 개 물었으면 `카드1, 카드2: ` 접두를 붙인다. `card_ambiguous_answer()`는 `{card_name}`·`{candidates}` 자리표시를 채우도록 되어 있지만, 로컬 문구에는 자리표시가 없어 후보 목록이 나가지 않는다. 후보를 보여 주려면 fixed_responses 문구만 바꾸면 된다.

FOUND가 있을 때 답변 LLM에 넘기는 행은 다음과 같다.

| 문서 종류 | 내용 |
|---|---|
| 판매가능 상품(질문한 카드) | 선택된 **원문 행만** 헤더·구분선과 함께, `사용자가 말한 'X'에 해당하는 행` 제목을 붙인 한 건. 비슷한 이름의 다른 카드는 보이지 않음 |
| 판매가능 상품 미확인 카드 | 일부 카드만 NOT_FOUND일 때, 그 카드는 모집 불가로 안내하고 상품군·점수·수수료를 추측하지 말라는 안내 한 건 |
| 수수료기준 | CARD_FEE일 때 그대로 뒤에 붙음 |

선택 결과는 metadata `cardSelection`(requestedName, status, rowNumbers)으로 남는다.

## 문서 전처리

`preprocess_fee_policy_documents()`는 좁혀진 행(또는 결과 data 전체)을 RAG 문서 계약으로 바꾼다.

| 입력 상태 | 처리 |
|---|---|
| result가 None | 빈 문서 목록 |
| result가 object가 아님 / data가 list가 아님 / 행이 object가 아님 | ValueError |
| 본문이 빈 행 | 제외 |

본문은 `content` → `cnk_cn` → `cnk_nm` 순서로 읽는다. 제목 앞에 `[문서종류]`를 붙이고 metadata.document_type에도 같은 값을 넣는다. 최종 답변 지침은 이 표시로 문서 종류를 구분한다. metadata에는 detail 코드, MCP request ID, doc_id, orn_nm이 들어간다. 점수 필터 함수는 없다.

## 답변 가능성 판단과 최종 답변

통합 문서가 없으면 `RAG_FIXED_RESPONSES[("FEE_POLICY","NO_DOCUMENTS")]`를 반환한다. 문서가 있으면 `_fee_policy_batch_query()`로 판단용 질문(마스터 질문 + `- 세부코드: rag_query (키워드: …)`)을 만든다. `FEE_POLICY_ANSWERABILITY_CHECK_ENABLED=True`이면 `is_answerable`을 호출하고, false이면 `NOT_ANSWERABLE` 문구 `모집인 수수료 담당자에게 문의 바랍니다.`로 끝난다.

정상이면 `ScenarioRagOutput(answer=_stream_fee_policy_answer(...), source_documents=documents, metadata={detailScenarioCode, documentCount, cardSelection})`를 반환한다.

`_stream_fee_policy_answer()`의 human_prompt는 다음 순서다.

```text
마스터 보정 사용자 질문
현재 요청 사용자 정보 (request_user JSON)
모집인 유치조직 (일반SC / 제휴SC / 복합모집인 / 특화SC)
현재 수수료기준 세부 시나리오 검색 질문과 키워드
같은 에이전트의 이전 대화 이력
판매가능 상품·수수료기준 문서 (전처리 문서 JSON)
```

`모집인 유치조직`은 terminal의 `fee_policy_lookup.sales_org_label`에서 읽는다. 값이 없으면 일반SC다.

system 메시지는 `context.system_prompt`를 그대로 쓴다. 이 값은 공통 `answers.py`의 `AnswerPromptBundle.system_for()`가 공통 RAG 시스템 프롬프트 뒤에 `## FEE_POLICY/FEE_CONVERSION_CRITERIA 답변 지침`과 [fee_conversion_criteria.md](../../prompts/answer-generation/v1/rag/fee_policy/fee_conversion_criteria.md)를 manifest `scenario_answer_prompts.FEE_POLICY` 기준으로 붙여 넘긴 것이다. human 메시지에는 마스터 보정 질문, 현재 요청 사용자 정보, 모집인 유치조직, 세부 시나리오 검색 질문·키워드, 이전 대화 이력, 문서 JSON이 순서대로 들어간다. 답변 LLM 토큰 사용량과 소요시간은 `[ANSWER] 답변 LLM 완료` 로그로, 스트리밍 종료는 `[ANSWER] 답변 스트리밍 종료` 로그로 남는다. 지침의 핵심은 다음과 같다.

| 유치조직 | 판매가능 상품 표 컬럼 |
|---|---|
| 일반SC | 상품명, 상품군, 수수료 50% 상품 |
| 특화SC | 일반SC와 같은 표 |
| 복합모집인 | 상품명, 1+2차월 효율수수료 50% 상품 |
| 제휴SC | 상품명, 환산점수 50% 상품 |

- 카드 하나당 **문장 한 줄**만 쓴다. 50% 컬럼 Y/N을 그대로 보이지 않고 문장으로 바꾼다. 값이 비었거나 Y·N이 아니면 담당자 문의 문구다.
- 모집 가능 여부(수수료기준 문서 없음): 유치조직·Y/N별 고정 문장. 예 `일반SC 모집 가능한 상품이며 환산 및 수수료 50% 지급됩니다.`, `복합모집인 모집 가능한 상품이며 효율수수료(1+2차월) 50% 지급됩니다.`
- 점수 값(수수료기준 문서 있음): 일반·특화SC만 `<상품군>(<점수>) 환산 및 수수료 50% 적용 상품입니다.` 같은 상품군의 점수를 찾지 못하거나 복합·제휴SC이면 모집 가능 문장으로 답한다.
- 미확인 카드: `<유치조직>는 모집 불가한 상품입니다.`
- 어느 카드인지 정할 수 없거나 문서에 기준이 없는 고객 발급 질문: `모집인 수수료 담당자에게 문의 바랍니다.`만.
- 여러 카드: `<문서 상품명>: <문장>` 한 줄씩. 목록 질문은 조건에 맞는 카드를 같은 형식으로 나열한다.
- 상품군은 일반·특화SC 점수 문장에만 쓴다. 이름·사번, 문서명, `문서에 따르면` 같은 근거 표현, 처리 과정 설명은 쓰지 않는다.

## 공통 전달 계약과 오류 구분

세부시나리오 전체는 SubagentResult.matches에 있다. 최상위 detail_scenario_code는 첫 번째 대표값이다. graph._call_mcp는 각 조회 match를 단일 SubagentResult로 만들고 registry에서 handler를 찾는다. 조회한 detail의 terminal만 mcp_results에 들어가며, 모집인정보·판매가능 상품·수수료기준 각 호출은 mcp_workflow_results에 보관된다.

조회 handler의 parameters와 실제 arguments는 구분한다. runtime은 context.call을 받아 executor.execute로 전달하고 McpExecutionResult로 결과를 관리한다. 원본은 execution.result, 상태는 outcome·succeeded·business_code로 확인한다. 호출 예외, 도구 오류, 정상 NO_DATA는 서로 다르다.

answers.prepare는 실패·결과 개수 불일치·MCP 무데이터를 먼저 처리한다. MCP 무데이터는 `SUBAGENT_NO_DATA_RESPONSES[("FEE_POLICY","FEE_CONVERSION_CRITERIA")]`, 즉 FEE_POLICY NO_DOCUMENTS 문구다. 정상 문서 결과만 rag_output_handler에 전달된다.

| 상황 | 결과 | 답변 LLM |
|---|---|---|
| 모집인정보 MCP 실패 | 사번 기준 문서로 계속 | — |
| 문서 MCP 실패 | 공통 오류 응답 | 호출 안 함 |
| 문서 MCP NO_DATA | FEE_POLICY NO_DOCUMENTS | 호출 안 함 |
| 카드 AMBIGUOUS | 담당자 문의 | 호출 안 함 |
| 카드 전부 NOT_FOUND | 모집 불가 | 호출 안 함 |
| 카드 선택 LLM 예외 | 문서 전체로 계속 | 호출 |
| 전처리 후 문서 0건 | FEE_POLICY NO_DOCUMENTS | 호출 안 함 |
| answerability false | 담당자 문의 | 호출 안 함 |
| 정상 | 답변 스트림 | 1회 |

담당자 문의 문구는 AMBIGUOUS, NOT_ANSWERABLE, 답변 지침의 `기준 없음`에서 모두 같다. 화면 문구만 보고 원인을 판단하지 말고 로그로 구분한다. 한 요청의 LLM 호출은 최대 `서브 분류 1 + 카드 수(선택) + answerability 1 + 답변 1`이다.

## 답변 스트리밍과 SSE의 시점

문서 RAG의 ScenarioRagOutput.answer는 완성된 문자열이 아니라 async iterator다. rag_output_handler가 반환됐다는 것은 카드 행 선택·answerability가 끝나고 답변 스트림이 준비됐다는 뜻이다. 최종 답변 LLM은 API가 iterator를 소비할 때 실행되므로 prepare 종료 시간을 답변 LLM 완료 시간이라고 기록하면 안 된다. 반대로 카드 행 선택 LLM은 prepare 안에서 끝난다.

API는 모델 토큰 조각을 문장 단위로 모아 OUTPUT 가드레일 검사 후 전송한다. 출력 차단이나 연결 종료로 소비가 멈추면 정상 스트리밍 완료 로그가 없을 수 있다. 고정답변(AMBIGUOUS·NOT_FOUND·NO_DOCUMENTS·NOT_ANSWERABLE)은 완성 문자열이다.

## 코드 위치별 기본 점검

| 위치 | 확인할 내용 |
|---|---|
| graph._run_subagent 종료 | lookup_scope, card_names, rag_query |
| graph._call_mcp | registry handler 선택, terminal 상태 |
| _resolve_org_selection | 모집인정보 결과, 특화 여부, 선택 문서번호, 표기 |
| fee_policy_document_search | scope별 조회 스위치, 각 검색 결과 |
| merge_terminal_documents | data 순서·문서 종류 표시, fee_policy_lookup |
| _resolve_item_rows | 선택 생략 사유, 카드별 선택 상태 |
| select_card_rows | LLM 상태·번호와 검증 후 상태·번호 |
| preprocess_fee_policy_documents | 문서 종류별 유효 문서 수 |
| fee_policy_document_rag_output | 고정답변 / answerability / 스트림 준비 분기 |
| _stream_fee_policy_answer | 유치조직 표기, 실제 최종 LLM 시작·완료 |
| api.py | 출력 검사·차단·프론트 전송·종료 |

## 단계별 logger 삽입 가이드

아래는 문서용 예시이며 실행 코드에는 적용하지 않았다. 동일 위치의 기존 로그를 교체하여 중복을 줄인다. 로그 순번 없이 `[SUBAGENT]`, `[MCP]`, `[ANSWER]`로 역할을 구분하고 기존 request_id 등 추적 필드를 유지한다. 기존 예외 진단·raise는 삭제하지 않는다. bearerToken, 카드명 원문, 문서 본문은 찍지 않는다.

fee_policy.py의 유치조직 판정·모집인정보 반환·문서 검색 시작/반환 로그는 내부망 코드 반영으로 이미 `[SUBAGENT] [MCP]` 형식이며 소요시간도 남긴다(아래 해당 예시는 적용 완료). `fee_policy_document_search()`의 `조회 분기 판정` 로그는 내부망 코드에 없어 제거되었다. 그 밖의 `========` 로그는 현재 필터에서 숨겨질 수 있으므로 관측이 필요한 위치는 아래 예시로 **교체**한다.

```python
from time import perf_counter
from app.observability import logger
```

### 최종 분류와 실행 연결

**파일:** graph.py, `_run_subagent()`의 상태 결합 이후 `return update` 직전.

```python
if result.agent_code == "FEE_POLICY":
    logger.info(
        "[SUBAGENT] 세부시나리오 확정 | 에이전트=%s | 매칭=%s",
        result.agent_code,
        [
            {
                "detail": item.detail_scenario_code,
                "lookup_scope": item.parameters.get("lookup_scope"),
                "card_count": len(item.parameters.get("card_names") or []),
            }
            for item in result.matches
        ],
    )
```

**파일:** graph.py, `_call_mcp()`에서 function_handler의 None 검사 이후, run_scenario_handler 호출 전.

```python
if single.agent_code == "FEE_POLICY":
    logger.info(
        "[MCP] 실행 연결 | 세부시나리오=%s | handler=%s",
        single.detail_scenario_code,
        function_handler.code,
    )
```

### 유치조직 판정

**파일:** fee_policy.py, `_resolve_org_selection()`의 `recruiter_info_result = await context.call(...)` 전후.

```python
recruiter_started = perf_counter()
recruiter_info_result = await context.call(...)  # 기존 호출 유지
logger.info(
    "[MCP] 모집인정보 반환 | 결과=%s | 성공=%s | 업무코드=%s | 소요시간=%.3f초",
    recruiter_info_result.outcome,
    recruiter_info_result.succeeded,
    recruiter_info_result.business_code,
    perf_counter() - recruiter_started,
)
```

같은 함수의 기존 `======== 수수료기준 유치조직 판정` 로그(성공 경로)는 다음으로 교체한다.

```python
logger.info(
    "[SUBAGENT] 유치조직 판정 | arOgDvC=%s | arQlfEyn=%s | agtDvC=%s | 특화=%s | 사번코드=%s",
    recruiter_info.get("arOgDvC") or "없음",
    recruiter_info.get("arQlfEyn") or "없음",
    recruiter_info.get("agtDvC") or "없음",
    specialized,
    recruitment_org_type_code or "없음",
)
```

### 조회 분기

**파일:** fee_policy.py, `fee_policy_document_search()`의 기존 `======== 수수료기준 조회 분기 판정` 로그를 교체한다.

```python
logger.info(
    "[SUBAGENT] 조회 분기 | 유치조직=%s | 사유=%s | 표기=%s | 범위=%s | "
    "판매가능상품=%s | 수수료기준=%s | 카드수=%d",
    org.org_type_name,
    org.selection_reason,
    org.sales_org_label,
    scope,
    product_lookup,
    fee_lookup,
    len(card_names),
)
```

유치조직이 `일반(기본값)`으로 찍히면 사번 코드가 표에 없다는 뜻이다. 앞의 10/11 확인 사항을 참고한다.

### 문서 검색 요청·반환 시간

**파일:** fee_policy.py, `_search_document()`의 기존 `======== %s 검색 실행` 로그와 `return await context.call(...)`을 교체한다. 판매가능 상품·수수료기준 두 검색에 모두 적용된다.

```python
logger.info(
    "[MCP] 문서 검색 시작 | 에이전트=FEE_POLICY | 문서=%s | 사유=%s | 문서번호=%s | 질문길이=%d",
    log_title,
    selection_reason,
    document_id,
    len(query),
)
search_started = perf_counter()
execution = await context.call(
    step_code=step_code,
    tool_name=FEE_POLICY_SEARCH_TOOL_NAME,
    arguments=arguments,
)
logger.info(
    "[MCP] 문서 검색 반환 | 에이전트=FEE_POLICY | 문서=%s | 결과=%s | 업무코드=%s | 소요시간=%.3f초",
    log_title,
    execution.outcome,
    execution.business_code,
    perf_counter() - search_started,
)
return execution
```

### 카드 행 선택

**파일:** fee_policy.py, `_resolve_item_rows()`의 선택 생략 return 직전. 어떤 조건으로 생략했는지 남긴다.

```python
logger.info(
    "[ANSWER] 카드 행 선택 생략 | 범위=%s | 카드수=%d | 판매가능상품행=%d | LLM있음=%s",
    scope,
    len(card_names),
    len(product_sources),
    context.llm is not None,
)
```

**파일:** 같은 파일, `select_card_rows()`. 기존 `chain.ainvoke`를 수집 범위로 감싸고 기존 `======== 판매가능 상품 카드 행 선택` 로그를 교체한다.

```python
from app.observability import collect_llm_usage
```

```python
selection_started = perf_counter()
with collect_llm_usage() as selection_usage:
    selection = await chain.ainvoke(
        [
            SystemMessage(content=card_selection_system_prompt()),
            HumanMessage(content=human_prompt),
        ]
    )
# 기존 model_validate / validate_card_selection 유지
usage = selection_usage.snapshot()
logger.info(
    "[ANSWER] 카드 행 선택 | 카드명길이=%d | 표행수=%d | LLM상태=%s | LLM번호=%s | "
    "검증상태=%s | 검증번호=%s | 입력토큰=%s | 출력토큰=%s | 소요시간=%.3f초",
    len(card_name),
    len(rows),
    selection.status,
    selection.row_numbers,
    result.status,
    [row.number for row in result.rows],
    usage["input_tokens"],
    usage["output_tokens"],
    perf_counter() - selection_started,
)
```

`asyncio.gather`로 동시에 실행되므로 카드가 여럿이면 로그 순서가 카드 순서와 다를 수 있다.

### 고정답변 분기

**파일:** fee_policy.py, `fee_policy_document_rag_output()`의 각 고정답변 return 직전.

```python
logger.info("[ANSWER] RAG 고정답변 | 에이전트=FEE_POLICY | 사유=%s", (item_rows.metadata or {}).get("reason"))
logger.info("[ANSWER] RAG 고정답변 | 에이전트=FEE_POLICY | 사유=전처리후문서없음")
logger.info("[ANSWER] RAG 고정답변 | 에이전트=FEE_POLICY | 사유=답변가능성false")
```

첫 번째 사유는 `card_ambiguous` 또는 `card_not_found`다.

### 문서 전처리와 answerability

**파일:** `preprocess_fee_policy_documents()`의 `return documents` 직전 기존 완료 로그를 교체한다.

```python
logger.info(
    "[ANSWER] 문서 전처리 | 에이전트=FEE_POLICY | 원본행수=%d | 유효문서수=%d | 문서종류=%s",
    len(rows),
    len(documents),
    [document["metadata"]["document_type"] for document in documents],
)
```

answerability는 TABLET·QUALIFICATION과 같이 `is_answerable` 호출만 `collect_llm_usage()`로 감싸 결과·토큰·시간을 남긴다.

### 통합 답변 스트림 준비와 스트리밍

**파일:** `fee_policy_document_rag_output()`의 정상 return 직전.

```python
logger.info(
    "[ANSWER] 통합 스트림 준비 | 에이전트=FEE_POLICY | 문서수=%d | 카드선택=%s",
    len(documents),
    [entry for metadata in selection_metadata for entry in metadata.get("cardSelection", [])],
)
```

**파일:** `_stream_fee_policy_answer()`의 실제 `try:` 바로 위와 정상 종료 뒤.

```python
stream_started = perf_counter()
logger.info("[ANSWER] 답변 스트리밍 시작 | 에이전트=FEE_POLICY | 유치조직=%s | 문서수=%d", sales_org_label, len(documents))
# 기존 try / async for / except 유지
logger.info(
    "[ANSWER] 답변 스트리밍 소비 완료 | 에이전트=FEE_POLICY | 소요시간=%.3f초",
    perf_counter() - stream_started,
)
```

### API 출력 결과 확인

**파일:** api.py, 기존 `if output_blocked:` 바로 위.

```python
if result.classification.agent_code == "FEE_POLICY":
    logger.info("[ANSWER] 출력 판정 | 에이전트=FEE_POLICY | BLOCK=%s", output_blocked)
```

## 정상·분기 로그를 읽는 순서

```text
세부시나리오 확정 → 실행 연결
→ 모집인정보 반환 → 유치조직 판정 → 조회 분기
→ (판매가능 상품) 문서 검색 반환 → (수수료기준) 문서 검색 반환
→ 카드 행 선택(카드마다) 또는 선택 생략
→ RAG 고정답변 또는 문서 전처리
→ 답변 가능성 판단 → 통합 스트림 준비 → 답변 스트리밍 시작
→ 정상 소비 완료 또는 중단 → 출력 판정
```

| 질문 예 | 기대 흐름 |
|---|---|
| `탭탭오 팔 수 있어?` | CARD_SALES → 판매가능 상품만 → 카드 선택 FOUND → 모집 가능 문장 |
| `더원카드 몇 점이야?` | CARD_FEE → 두 문서 → 카드 선택 FOUND → 상품군(점수) 문장 |
| `달달할인카드 팔 수 있어?` (표에 없음) | CARD_SALES → 카드 선택 NOT_FOUND → 모집 불가 고정답변 |
| `플래티늄카드 판매할 수 있어?` (후보 여러 개) | 카드 선택 AMBIGUOUS → 담당자 문의 고정답변 |
| `일반SC가 팔 수 있는 카드 알려줘` | CARD_SALES, card_names 없음 → 선택 생략 → 표 전체로 목록 답변 |
| `복합판매하면 수수료가 어떻게 돼?` | FEE_CRITERIA → 수수료기준만 → 선택 생략 → 기준 답변 |
| `삼성 임직원 카드 만들어 줄 수 있어?` | FEE_CRITERIA, card_names 없음 → 답변 지침상 담당자 문의 |

## 유지보수와 장애 확인 순서

| 현상 | 먼저 확인할 위치 |
|---|---|
| 판매 가능 질문인데 점수까지 답함 | lookup_scope 판단(CARD_SALES/CARD_FEE 경계) |
| 다른 유치조직 문서가 조회됨 | 모집인정보 판정, 사번 코드, 문서번호 표 |
| 특화SC인데 일반SC로 답함 | arOgDvC·arQlfEyn·agtDvC 값, 모집인정보 응답 형태 |
| 표에 있는 카드인데 모집 불가 | 카드 행 선택 LLM 상태·번호, 상품명 컬럼 인식 |
| 매번 담당자 문의 | AMBIGUOUS 여부, 10행 초과, answerability 결과 |
| 다른 카드 정보가 섞임 | 선택 생략 여부(선택 LLM 예외·llm 없음) |
| 점수 질문인데 점수가 없음 | 수수료기준 문서의 상품군 표기와 판매가능 상품 상품군 일치 |
| 복합·제휴SC 답변에 상품군이 나옴 | 답변 지침의 상품군 표기 제한, 유치조직 표기 |
| prepare가 느림 | 카드 수만큼 실행되는 카드 행 선택 LLM |

| 요구사항 | 변경 위치 |
|---|---|
| 질문 유형 → lookup_scope | fee-policy/v1/scenarios/01_fee_conversion_criteria.md |
| 특화 판정 조건·모집인정보 MCP 끄기 | fee_policy.py `SPECIALIZED_*`, `RECRUITER_INFO_ENABLED` |
| 유치조직별 문서번호 | `FEE_DOCUMENT_ID_BY_ORG_TYPE_CODE`, `PRODUCT_DOCUMENT_ID_BY_ORG_TYPE_CODE` |
| 답변 표기 | `SALES_ORG_LABEL_BY_ORG_TYPE_CODE` |
| scope별 조회 문서 | `LOOKUP_SCOPE_DOCUMENTS` |
| 상품명 컬럼 이름 | `FEE_POLICY_PRODUCT_NAME_COLUMNS` |
| 카드 매칭 기준 | rag/fee_policy/card_row_selection.md |
| 한 카드명 최대 행 수 | `FEE_POLICY_MAX_SELECTED_ROWS_PER_CARD` |
| 모집 불가·담당자 문의 문구 | fixed_responses.py `CARD_NOT_FOUND`, `CARD_AMBIGUOUS`, `NOT_ANSWERABLE` |
| 답변 문장 형식 | rag/fee_policy/fee_conversion_criteria.md |

## 로컬과 원본 비교 시 확인할 사항

사용자가 설명한 원본은 세부 기능이 연결된 상태다. 다음은 로컬 코드에서 확인된 사실이며 원본도 동일하다는 뜻이 아니다.

- 일반SC 유치조직구분코드 10/11 불일치. 로컬에서는 기본값 처리로 결과가 같지만 원본 API 값을 확인한다.
- 로컬 answers.py는 공통 `rag/system.md`만 넘기므로 fee_policy.py가 답변 지침을 직접 붙인다. 원본이 `AnswerPromptBundle.system_for()`로 지침을 붙이는 구조라면 `context.system_prompt`에 이미 지침이 있으므로 두 번 붙지 않는지 확인한다.
- `get_recruiter_info` 응답 형태와 특화 판정 코드값은 운영 계약으로 확인한다.
- 문서번호, 검색명, columns는 로컬 기준값이다. 판매가능 상품 문서가 엑셀에서 마크다운 표로 적재되는 형식이 바뀌면 표 파싱 함수가 먼저 영향을 받는다.
- 카드 행 선택은 GenOS의 json_schema 구조화 출력을 사용한다. 원본 모델이 이를 지원하지 않으면 선택이 항상 실패해 문서 전체로 답한다.

핵심 인수인계 단위는 **lookup_scope → 유치조직 판정 → 문서 선택·조회 → terminal 합치기 → 카드 행 선택·검증 → 전처리 → answerability → 답변 지침 → 스트림**이다. 이 레포의 코드와 로그의 정상 동작을 설명하는 문서이며 운영 데이터·LLM 응답 품질을 검증한 결과서는 아니다.

# PRODUCT_GUIDE 인수인계 — 세부시나리오 확정부터 답변 생성까지

> 이 문서는 별도 작업본(consultant_agent)에서 작성한 문서를 이 저장소 구조에 맞춰 옮긴 것이다.
> 이 저장소에는 `MCP_server` 코드가 없다. `MCP_server/...` 경로는 별도 작업본 기준이며, 사내에서는 사내 MCP의 같은 도구를 사용한다.

작성 기준: 2026-11-11. 실행 코드를 수정하지 않은 인수인계 문서다. 원본 코드에는 실제 기능이 연결되어 있다는 사용자 설명을 반영하여 데이터 전달과 책임을 중심으로 기술한다. 로컬에서 확인한 검색 도구 계약·검색 조정값·고정 문구는 원본의 운영값이라고 단정하지 않는다.

앞 단계는 [마스터 및 공통 분류 흐름](01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md)을 참고한다. 여기서는 PRODUCT_GUIDE(상품검색) 세부시나리오가 확정된 상태부터 시작한다. 문서 RAG의 공통 전달 계약은 [QUALIFICATION 문서](03_QUALIFICATION_SCENARIO_TO_ANSWER.md)와 같은 틀을 사용하지만, PRODUCT_GUIDE는 문서 검색이 아니라 **구조화된 카드상품 조회 결과**로 답한다는 점이 다르다.

## 먼저 알아야 할 구조

카드·혜택·연회비 정보는 Weaviate 컬렉션 하나에 적재되어 있고, MCP 도구 `search_card_product`가 검색한다. 이 도구는 문서 본문 목록이 아니라 **검색 조합까지 끝낸 한글 키 JSON**(카드·혜택·조회상태)을 돌려준다. 그래서 역할이 네 단계로 나뉜다.

```text
① 질문 분석   서브에이전트 구조화 출력
              카드명(한글+영문)·혜택어·연회비 조건·로고 추출
        ↓
② 도구 인자   product_guide.py: build_search_arguments
              detail별 규칙으로 인자 구성(검색 범위는 detail이 고정)
        ↓
③ 검색 조합   MCP_server: search_card_product
              카드명·혜택 Hybrid 검색, 연회비 Filter, 정렬, 결과 JSON
        ↓
④ 답변        product_guide.py: product_guide_rag_output
              결과 정리·혜택 관련성 판정 → QA 유형별 답변 LLM 1회
```

`app/subagents`는 **무엇을 찾을지** 결정하고, `MCP_server`는 **어떻게 찾을지**, `product_guide.py`는 **찾은 결과를 어떻게 정리해 답할지** 결정한다. ①에서 LLM이 검색 범위 플래그(`all_benefits` 등)를 직접 고르지 않게 하고 detail로 고정한 이유는 "혜택 알려줘" 같은 질문에 혜택 본문이 빠지는 일을 막기 위해서다.

## 전체 흐름

```text
PRODUCT_GUIDE matches 확정 (8개 detail 중 하나 이상)
→ graph의 조회 실행 분기
→ registry: 모든 detail이 product_guide_card_search 연결
→ [조회 handler] detail 규칙으로 인자 구성 → search_card_product 1차 호출
   └ 조회상태=확인필요(카드명 미확정)
      → 후보 판정 LLM: 같은 카드를 다르게 적은 후보가 정확히 하나인가
      → 하나면 그 제목으로 1회 재조회, 아니면 1차 결과 유지
→ answers.prepare: 정상 결과를 모아 rag_output 호출(모든 detail을 한 batch로)
→ product_guide_rag_output
   → detail마다: 결과 검증 → 검색용 카드명 숨김 → 내부 메모 제거
                → 혜택 관련성 판정 LLM → 출처 문서 구성
   ├ 도구 오류·형식 오류 하나라도: 안전 오류 문구
   ├ 전부 확인필요: 카드명 후보 번호 목록으로 되묻기
   ├ 전부 결과없음: 도구 안내 문구 또는 NO_DOCUMENTS
   └ 그 외: 답변 스트림 준비(answerability 미사용)
→ API에서 스트림 소비 → 최종 LLM 1회 → 출력 검사·SSE
```

PRODUCT_GUIDE에는 2차 검색·점수 필터·Reranking·answerability가 없다. 대신 카드명 재조회 판정 LLM과 혜택 관련성 판정 LLM이 있다.

## 주요 파일과 세부시나리오 연결

| 역할 | 코드 |
|---|---|
| 확정된 분류 결과 | [subagents/models.py](../../app/subagents/models.py) SubagentResult.matches |
| 세부 분류 프롬프트(활성 v1, 세부 시나리오 8개 구성) | [manifest.yaml](../../prompts/subagents/product-guide/v1/manifest.yaml), [system.md](../../prompts/subagents/product-guide/v1/system.md), [scenarios](../../prompts/subagents/product-guide/v1/scenarios) |
| 카드명 재조회 판정 프롬프트 | [card_name_retry.md](../../prompts/subagents/product-guide/v1/card_name_retry.md) |
| 혜택 관련성 판정 프롬프트 | [benefit_relevance.md](../../prompts/subagents/product-guide/v1/benefit_relevance.md) |
| detail별 답변 규칙 | [rag/product_guide](../../prompts/answer-generation/v1/rag/product_guide) |
| 실행 분기 | [graph.py](../../app/graph.py) _after_subagent, _call_mcp |
| 함수 연결 | [mcp/scenarios/registry.py](../../app/mcp/scenarios/registry.py) SCENARIO_HANDLER_REGISTRY |
| 인자·재조회·결과 정리·답변 | [product_guide.py](../../app/mcp/scenarios/product_guide.py) |
| 판정기 등록 | [api.py](../../app/api.py) create_app의 configure_card_name_candidate_selector, configure_benefit_relevance_judge |
| 답변 묶음 구성 | [answers.py](../../app/answers.py) prepare |
| 고정 문장 | [fixed_responses.py](../../app/subagents/fixed_responses.py) |
| 검색 조합·결과 JSON | `MCP_server/app/product_search/retriever.py`, `result.py` |

| 세부 코드 | 답변유형 | 질문 예 | 검색 / 최종 답변 연결 |
|---|---|---|---|
| CARD_ANNUAL_FEE | 연회비 문의 | XX카드 연회비 얼마야? 회비 | product_guide_card_search / product_guide_rag_output |
| CARD_PERFORMANCE_REQUIREMENT | 전월실적 문의 | OO 할인 받으려면 전월 실적 얼마 필요해? | 동일 함수 |
| CARD_PERFORMANCE_EXCLUSION | 전월실적 제외 매출 문의 | 전월실적에서 빠지는 매출 | 동일 함수 |
| CARD_BENEFIT_GUIDE | 카드 혜택 문의 | XX카드 혜택, OO 몇 프로 할인, 한도 | 동일 함수 |
| BENEFIT_TARGET_CARDS | 대상카드 문의 | OO 할인되는 카드 뭐 있어?(카드명 없음) | 동일 함수 |
| CARD_BRAND_AVAILABILITY | 로고 문의 | 비자/마스터/국내용 발급 가능해? | 동일 함수 |
| FAMILY_CARD_AVAILABILITY | 가족카드 발급 여부 문의 | XX카드 가족카드 발급 가능해? | 동일 함수 |
| CARD_PRODUCT_GUIDE_SEARCH | 추천·비교·연회비 조건 | 카드 비교, 연회비 없는 카드, 가장 싼 카드 | 동일 함수 |

여러 detail이 선택되면 조회는 detail마다 실행하지만 정상 결과는 통합하여 최종 답변 LLM을 한 번 호출한다. 답변 규칙도 선택된 detail의 md를 순서대로 합쳐 한 번에 전달한다. PRODUCT_GUIDE에는 조회 전 고정답변 detail이 없다.

## 세부 분류에서 정하는 값

분류 경계는 [system.md](../../prompts/subagents/product-guide/v1/system.md)의 최종 판정표와 경계 절이 정한다. 모집인 수수료율·환산점수·판매 가능 여부는 FEE_POLICY, 본인 실적·지급 수수료는 PERFORMANCE_FEE, 가족카드를 누가 받을 수 있는지(가족관계·연령·서류)는 QUALIFICATION, 후불하이패스·RP 자동납부 절차는 RP, 태블릿 접수 중 카드 변경은 TABLET이다. 고객 개인의 심사 결과·이용실적·맞춤 추천이나 상품 문서에 없는 실시간 정보는 UNSUPPORTED다. 독립 요청이 여러 개면 유형별 match를 하나씩 반환하고, 같은 detail은 한 번만 반환하며 여러 카드는 `card_names` 하나에 담는다.

| 파라미터 | 추출 규칙(manifest v1) | MCP 인자로 옮겨지는 값 |
|---|---|---|
| card_names | 한글 카드명은 적힌 표기 + 영문 표기 두 개(`삼성카드 탭탭오` → `["삼성카드 탭탭오", "Samsung card taptap O"]`). 제휴사명은 줄이지 않음. 숫자는 아라비아 숫자. 최대 10개 | card_names |
| benefit_keywords | 질문에 적힌 혜택 말 **그대로**(넷플릭스를 OTT로 바꾸지 않음). 전월실적·할인·혜택은 혜택어가 아님. 최대 5개 | benefit_keywords |
| benefit_match | 혜택어 2개 이상일 때 ALL / ANY | `모두` / `하나라도` |
| fee_holder | PRIMARY / FAMILY | `본인` / `가족` |
| fee_market | OVERSEAS / DOMESTIC | `해외겸용` / `국내전용` |
| fee_min / fee_max | 원 단위 정수 문자열. 무료는 fee_max=0. 모호한 금액은 null | 정수 |
| fee_order | ASC / DESC | `낮은순` / `높은순` |
| extreme_only | 가장 싼·비싼 카드만이면 YES | `true` |
| card_brand | LOCAL·VISA·MASTER·AMEX·UNIONPAY·JCB·OVERSEAS | **MCP 인자 아님**, 답변 힌트 |
| rag_query / keywords | 검색 질문 / 키워드 | query만 사용 |

이 시점의 parameters는 분류 결과다. 실제 MCP arguments와 같다고 가정하지 않는다. detail에 따라 일부 값은 버려진다.

## MCP 요청 인자가 만들어지는 과정

`build_search_arguments(detail, parameters, fallback_query)`는 다음 순서로 인자를 만든다.

1. 등록되지 않은 detail이면 ValueError다.
2. query = rag_query, 없으면 refined_query.
3. card_names: BENEFIT_TARGET_CARDS이면 항상 빈 배열이다(카드명 없이 혜택으로 카드를 찾는 detail).
4. benefit_keywords: 혜택어를 쓰는 detail일 때만 넣는다.
5. benefit_match: 혜택어가 2개 이상일 때만 넣는다.
6. 연회비 조건 detail이면 fee_min·fee_max(숫자만), 정렬 detail이면 fee_order·extreme_only를 넣는다.
7. 연회비 조건이나 정렬이 실제로 있을 때만 fee_holder·fee_market을 넣는다.
8. all_benefits를 정한다.
9. 검색 조정값을 붙인다.

| detail | 카드명 | 혜택어 | 연회비 조건 | 연회비 정렬 | 혜택어 없을 때 전체 혜택 본문(all_benefits) |
|---|---|---|---|---|---|
| CARD_ANNUAL_FEE | O | – | – | – | – |
| CARD_PERFORMANCE_REQUIREMENT | O | O | – | – | O |
| CARD_PERFORMANCE_EXCLUSION | O | O | – | – | O |
| CARD_BENEFIT_GUIDE | O | O | – | – | O |
| BENEFIT_TARGET_CARDS | 항상 비움 | O | O | – | – |
| CARD_BRAND_AVAILABILITY | O | – | – | – | – |
| FAMILY_CARD_AVAILABILITY | O | – | – | – | – |
| CARD_PRODUCT_GUIDE_SEARCH | O | O | O | O | 연회비 조건·정렬이 없을 때만 O |

all_benefits는 카드명이 있고 혜택어가 없을 때만 true가 될 수 있다. 혜택 소개·혜택명 없는 전월실적·제외 매출 질문은 카드의 모든 혜택 본문을 읽어야 답할 수 있기 때문이다.

| 검색 조정값(`PRODUCT_SEARCH_OPTIONS`) | 로컬 값 | 의미 |
|---|---|---|
| hybrid_limit | 80 | Hybrid 검색 후보 수 |
| hybrid_alpha | 0.5 | 벡터 비중(1=임베딩만, 0=BM25만) |
| benefit_min_score | 0.5 | 혜택 Hybrid 점수 하한(음수면 하한 끔) |

`PRODUCT_SEARCH_OPTIONS_BY_DETAIL`로 detail별 덮어쓰기가 가능하며 현재는 비어 있다. 값이 None이면 인자를 넘기지 않아 MCP 서버 기본값을 쓴다. 질문에 없는 값은 인자에 넣지 않아 도구 기본값을 쓴다.

handler의 arguments는 `execution.arguments`로 남아 이후 답변 LLM의 `조회인자`와 혜택 판정의 혜택어 확인에 다시 쓰인다. 분류 parameters와 실제 arguments를 비교할 때는 이 값을 본다.

## 검색 조합 — MCP 서버가 하는 일

`search_card_product`는 LLM을 부르지 않고 받은 조건으로만 검색을 조합한다(`retriever.py`).

| 무엇을 | 어떻게 |
|---|---|
| 카드명·혜택어처럼 이름·내용으로 찾는 것 | Hybrid(의미 + 키워드) 후보 검색 |
| 연회비 금액·코드 관계처럼 정확한 조건 | Filter, 페이지를 끝까지 수집 |
| 카드의 전체 혜택 | Hybrid가 아니라 카드의 serviceCodes로 Filter해 전부 수집 |

```text
① 카드명이 있으면   Hybrid(card) → 이름 일치 확인
                    → 일치가 없으면 후보만 돌려주고 조회상태=확인필요
                    → 일부만 일치하면 조회상태=일부확인
② 혜택어가 있으면   카드 범위 안(serviceCodes) 또는 전체에서 Hybrid(benefit)
                    · 키워드(BM25)는 혜택어, 벡터는 원 질문으로 검색
                    · 카드명 없음: 찾은 혜택의 cardCodes → 카드(ALL=교집합, ANY=합집합)
                    · 카드명 있음: 카드는 그대로 두고 혜택어별 찾은 혜택을 카드에 붙임
③ 연회비 조건        FeeStatus=known + FeeTotal 범위 Filter
④ 정렬·최저/최고     같은 연회비 구분으로 정렬. 정렬이 없고 혜택으로 카드를 찾았으면 혜택 점수 순
⑤ 카드명만 있으면   serviceCodes로 연결 혜택 전체(본문은 all_benefits일 때만)
```

카드명이 있는 질문에서는 혜택어로 카드를 걸러 내지 않는다. "XX카드 주유 얼마 할인 돼?"에 주유 혜택이 없으면 카드를 지우지 않고, 혜택어별로 찾은 것이 없다는 사실을 함께 돌려준다. 모집인에게 필요한 답이 "XX카드에는 주유 혜택이 확인되지 않습니다"이기 때문이다. 찾을 조건이 하나도 없으면 질문 전체로 카드 후보만 보여 주고 확인필요로 되묻는다.

결과 JSON의 주요 키:

| 키 | 의미 |
|---|---|
| 조회상태 | 정상 / 일부확인 / 확인필요 / 결과없음 |
| 안내 | 상태 설명 문장 |
| 카드[] | 번호·카드명·연회비{구분: 금액/미발급/확인필요}·연회비안내·발급가능브랜드·가족카드발급·카드설명·연결혜택[]·검색혜택{혜택어: [혜택명]} |
| 혜택[] | 혜택명·본문·연결카드[] |
| 카드명후보[] | 확인필요일 때 되물을 후보 |
| 확인필요카드명[] | 일치하지 않은 질문 카드명 |
| 연회비조건불일치카드[] | 카드는 찾았으나 연회비 조건에 맞지 않음 |
| 생략된혜택[] | 문자 예산으로 본문을 싣지 못한 혜택 이름 |

MCP는 자연어 메모(예전 `확인사항[]`)를 보내지 않는다. 검색 과정 정보는 MCP `trace` 로그에만 남는다.

혜택 본문은 중간에서 자르지 않는다. 전월실적·제외 매출·한도가 본문 끝에 붙어 있는 경우가 많아, 글자 수로 자르면 "전월실적 조건 없음" 같은 그럴듯한 오답이 되기 때문이다. 문자 예산은 문서 단위로 넣고 빼며, 빠진 혜택은 이름만 `생략된혜택`에 남긴다.

## 카드명 미확정 시 1회 재조회

`product_guide_card_search()`는 1차 호출(`PRODUCT_GUIDE_CARD_SEARCH`) 뒤 `_retry_card_title()`로 재조회 여부를 정한다. 카드명 규칙은 GENOS 상품검색 서브(product_search/1.10)와 같은 기준이다.

재조회는 다음 조건을 모두 만족할 때만 한다.

| 조건 | 설명 |
|---|---|
| CARD_NAME_RETRY_ENABLED=True | False면 바로 후보로 되묻는 이전 동작 |
| 판정기가 등록됨 | api.py가 GenOS 토큰이 있을 때만 등록. 로컬·테스트에는 없음 |
| 1차 조회상태가 확인필요 | 일부확인·정상이면 재조회하지 않음 |
| 질문 카드명과 카드명후보가 모두 있음 | |
| 판정 LLM이 제목 하나를 고름 | `card_name_retry.md`, 출력 `{card_title: str | null}` |
| 그 제목이 후보 목록에 **글자 그대로** 있고 질문 카드명과 다름 | 지어낸 이름으로 조회하지 않음 |

판정 LLM은 한글 음차↔영문, 숫자↔소리, 띄어쓰기·괄호·대소문자·`삼성`·`카드` 같은 일반어 차이만 같은 이름으로 본다. 같은 이름 후보가 여러 개거나 없으면 null이다.

통과하면 `card_names=[그 제목]`으로 `PRODUCT_GUIDE_CARD_SEARCH_RETRY` step을 한 번 더 호출한다. 예: "더 원" → 후보 중 `THE 1(스카이패스)` 하나 → 재조회. 재조회 결과가 도구 오류면 1차 결과로 돌아가 후보로 되묻는다. 판정 LLM 예외는 진단 로그를 남기고 재조회하지 않는다. 판정 실패는 답변 실패가 아니다.

handler가 action 재진입 등으로 다시 실행되면 `context.checkpoint(PRODUCT_GUIDE_CARD_SEARCH_RETRY)`로 재조회 결과를 원장에서 꺼내고 판정 LLM을 다시 부르지 않는다. 틀린 카드를 골라 그 카드의 연회비를 답하는 것보다 되묻는 편이 안전하다는 설계다.

## MCP 결과가 답변 서비스로 넘어가는 과정

graph는 detail마다 terminal을 `mcp_results`, 1차·재조회 호출을 `mcp_workflow_results`에 모은다. PRODUCT_GUIDE에는 output_handler가 없으므로 원본 JSON이 그대로 다음 단계로 간다. 재조회가 일어나면 terminal은 재조회 결과이며 `workflow_step_code`가 `PRODUCT_GUIDE_CARD_SEARCH_RETRY`다.

answers.prepare는 실패·결과 개수 불일치를 오류로 처리하고, MCP 업무코드 무데이터는 무데이터 문구로 처리한다. PRODUCT_GUIDE detail에는 전용 무데이터 매핑이 없어 공통 `조회 결과가 없습니다.`가 나간다. 다만 `search_card_product`는 보통 `조회상태=결과없음`을 **정상 결과**로 돌려주므로, 대부분의 무결과는 아래 rag_output 단계에서 처리된다. 정상 결과는 ScenarioRagOutputItem으로 모여 `product_guide_rag_output()`에 한 번에 전달된다.

## 조회 결과 정리

`product_guide_rag_output()`은 items가 비었거나 등록되지 않은 detail이 섞이면 ValueError다. 이후 detail마다 다음을 순서대로 실행한다.

| 순서 | 함수 | 하는 일 |
|---|---|---|
| 1 | product_search_payload | object가 아니거나 `error`가 있거나 조회상태가 문자열이 아니면 사용 불가. 하나라도 사용 불가면 batch 전체가 `MCP_SAFE_ERROR_MESSAGE` |
| 2 | drop_legacy_notices | 예전 MCP 결과에 `확인사항`이 있으면 통째로 제거 |
| 3 | hide_search_only_card_names | 일부확인일 때 사용자가 적지 않은 영문 검색용 카드명을 숨김 |
| 4 | _filter_irrelevant_benefits | 혜택 관련성 판정 LLM으로 질문과 무관한 혜택·카드 제거 |
| 5 | preprocess_product_guide_documents | SSE sourceDocuments용 카드·혜택 문서 구성 |

### 검색용 카드명 숨김

서브에이전트는 한글 카드명에 영문 표기를 붙여 함께 넘긴다. 한글명으로 카드가 확정됐는데 붙인 영문 표기만 상품을 찾지 못하면 MCP는 `일부확인`과 `확인필요카드명: ["Samsung …"]`을 돌려준다. 그 이름은 사용자가 말한 적 없는 검색 보조값이다.

- `확인필요카드명` 중 질문(마스터 보정 질문·세부 질문·검색 질문)에 들어 있지 않은 이름은 뺀다. 비교는 NFKC·소문자·문자/숫자만 남겨서 한다.
- 남는 이름이 없으면 조회상태를 `정상`으로 바꾸고 일부확인 안내·`카드명후보`를 지운다.
- 사용자가 직접 적은 이름이 남으면 `확인필요카드명`에 그 이름만 남긴다.
- 확정된 카드가 하나도 없으면(확인필요) 손대지 않는다.

### 내부 메모 제거

MCP는 자연어 메모를 보내지 않는다(답변 LLM이 그 문장을 그대로 옮겨 "참고로 …"·"여러 개라 모두 보여 드립니다" 같은 문장이 붙던 원인). 예전 MCP 결과에 `확인사항`이 남아 있으면 `drop_legacy_notices`가 통째로 뺀다. 답변에 필요한 사실은 구조화 필드(`확인필요카드명`·`검색혜택`·`카드총건수`)로 받는다.

### 혜택 관련성 판정

혜택어로 찾은 혜택은 의미·키워드 검색 후보라 질문과 상관없는 혜택이 섞인다. 다음 조건이면 판정 LLM(`benefit_relevance.md`, 출력 `{matched_numbers: [int]}`)이 질문한 혜택을 **실제로 주는** 혜택 번호만 고른다.

- BENEFIT_RELEVANCE_FILTER_ENABLED=True이고 판정기가 등록됨
- arguments에 혜택어가 있음, 결과에 혜택이 있음
- 조회상태가 정상 또는 일부확인

판정 입력은 사용자질문·세부질문·혜택어·`혜택[]{번호, 혜택명, 본문}`이다. 서비스·가맹점 이름(넷플릭스 등)은 본문에 그 이름이 대상으로 적혀 있거나 분명히 포함될 때만 고르고, 분야(OTT·주유 등)는 그 분야 서비스 혜택이면 고른다. 할인/적립 방식을 특정하면 그 방식만 고른다.

`keep_relevant_benefits()`가 결과를 반영한다.

| 대상 | 반영 |
|---|---|
| 혜택[] | 고른 혜택만 남김 |
| 카드의 검색혜택·연결혜택 | 그 카드에 연결된 고른 혜택(+생략된혜택)만. 남는 것이 없는 혜택어는 `찾은 혜택 없음` |
| 카드명 없이 혜택으로 찾은 질문 | 고른 혜택이 없는 카드는 뺌. 카드가 0개면 `결과없음`과 "질문하신 혜택(…)이 확인되는 카드를 찾지 못했습니다." |
| 카드명을 물은 질문 | 카드는 남김("XX카드에는 넷플릭스 혜택이 확인되지 않습니다"가 답) |
| 카드총건수 | 뺀 카드 수만큼 줄임 |

판정기가 없거나 LLM이 실패하면 거르지 않고 그대로 답변 규칙에 맡긴다.

### 출처 문서

`preprocess_product_guide_documents()`는 카드마다 1건(카드명·연회비·발급가능브랜드·가족카드발급·연결혜택·연회비안내·카드설명), 혜택마다 1건(본문)을 만든다. 본문 없는 혜택은 제외한다. 이 문서들은 SSE sourceDocuments용이다. 답변 LLM에는 문서가 아니라 정리된 결과 JSON이 들어간다.

## 고정 문구 분기와 최종 답변

모든 detail을 정리한 뒤 조회상태 목록으로 분기한다.

| 조건 | 결과 | 답변 LLM |
|---|---|---|
| 도구 오류·형식 오류(하나라도) | MCP_SAFE_ERROR_MESSAGE | 호출 안 함 |
| 모든 detail이 확인필요 | CARD_NAME_CLARIFICATION 문구 + 후보 번호 목록(`1. …`). 후보가 없으면 도구 안내 | 호출 안 함 |
| 모든 detail이 결과없음이고 연회비조건불일치카드 없음 | 도구 안내 문구들, 없으면 NO_DOCUMENTS | 호출 안 함 |
| 그 외 | 답변 스트림 | 1회 |

일부 detail만 확인필요·결과없음이면 답변 LLM으로 가며, 답변 규칙이 해당 detail의 안내를 처리한다. 사용자가 후보 중 하나로 다시 답하면 별도 action 없이 다음 요청의 마스터 질문 보정이 대화 이력으로 질문을 복원한다.

`PRODUCT_GUIDE_ANSWERABILITY_CHECK_ENABLED=False`다. 범용 answerability LLM이 "XX카드에는 OTT 혜택이 확인되지 않습니다" 같은 정답을 답변 불가로 막을 수 있어 끄고, 근거가 없을 때의 답은 detail 답변 규칙이 정한다.

`_answer_requests()`는 detail마다 다음을 묶는다.

```text
순번
detail_scenario_code
답변유형            (연회비 문의, 대상카드 문의 등)
세부질문            (item.query)
요청파라미터        (card_names·benefit_keywords·benefit_match·fee_*·extreme_only·card_brand 중 값 있는 것)
조회인자            (실제 MCP arguments)
카드상품조회결과    (정리된 결과 JSON)
카드명재조회        {질문카드명, 재조회카드명} ← 재조회 결과일 때만
```

`카드명재조회`가 있으면 답변 규칙이 답변 첫머리에 확정한 상품 제목을 쓰게 한다. `card_brand`는 MCP 인자가 아니므로 여기 요청파라미터로만 답변 LLM에 전달된다.

`_stream_product_guide_answer()`의 human_prompt는 다음 순서다.

```text
마스터 보정 사용자 질문
세부 요청별 답변유형·요청파라미터·카드상품 조회 결과 (위 JSON)
같은 에이전트의 이전 대화 이력
```

사용자 정보는 넣지 않는다. system 메시지는 공통 `context.system_prompt` 뒤에 `product_guide_answer_prompt()`가 이번 detail들의 답변 규칙 md를 요청 순서대로(같은 detail은 한 번) 합쳐 붙인 것이다(manifest `scenario_answer_prompts.PRODUCT_GUIDE`). 공통 `answers.py`의 `AnswerPromptBundle.system_for()`가 같은 규칙을 이미 붙여 넘기므로, 이미 들어 있는 규칙은 다시 붙이지 않고 빠진 규칙만 보충한다. 등록되지 않은 detail 규칙은 ValueError다.

각 답변 규칙 md는 `공통 규칙 / 조회 결과에서 볼 항목 / 답변 형식` 구성이다. 예를 들어 CARD_ANNUAL_FEE는 "XX카드 연회비는 ○○원입니다." 형식이고, `fee_holder=FAMILY`이면 가족 구분만, `fee_market=DOMESTIC`이면 국내전용만 답한다. `미발급`은 "발급되지 않는 구분입니다", `확인필요`는 "확인되지 않습니다", 0원은 "연회비가 없습니다(0원)"로 쓴다. 면제·할인 조건은 물었을 때만 쓴다.

## 공통 전달 계약과 오류 구분

세부시나리오 전체는 SubagentResult.matches에 있다. 최상위 detail_scenario_code는 첫 번째 대표값이다. graph._call_mcp는 각 match를 단일 SubagentResult로 만들고 registry에서 handler를 찾는다. 조회한 detail의 terminal만 mcp_results에 들어가며, 1차·재조회 호출은 mcp_workflow_results에 보관된다.

조회 handler의 parameters와 실제 arguments는 구분한다. runtime은 context.call을 받아 executor.execute로 전달하고 McpExecutionResult로 결과를 관리한다. 원본은 execution.result, 상태는 outcome·succeeded·business_code로 확인한다. 호출 예외, 도구 오류(result.error), 정상 결과의 `결과없음`은 서로 다르다.

PRODUCT_GUIDE에서 "카드를 못 찾았다"는 결과는 네 가지로 나뉜다. 카드명이 정확히 일치하지 않음(`확인필요`), 조건에 맞는 카드·혜택이 없음(`결과없음`), 혜택 판정 후 남는 카드가 없음(`결과없음`으로 변경), 카드는 있지만 연회비 조건 불일치(`연회비조건불일치카드`)다. 앞의 것은 되묻기, 나머지는 안내 문구 또는 답변 LLM으로 간다.

## 답변 스트리밍과 SSE의 시점

ScenarioRagOutput.answer는 완성된 문자열이 아니라 async iterator다. rag_output_handler가 반환됐다는 것은 결과 정리·혜택 판정이 끝나고 답변 스트림이 준비됐다는 뜻이다. 최종 답변 LLM은 API가 iterator를 소비할 때 실행되므로 prepare 종료 시간을 답변 LLM 완료 시간이라고 기록하면 안 된다. 반대로 카드명 재조회 판정 LLM은 graph의 MCP 단계에서, 혜택 관련성 판정 LLM은 prepare 안에서 끝난다.

API는 모델 토큰 조각을 문장 단위로 모아 OUTPUT 가드레일 검사 후 전송한다. 출력 차단이나 연결 종료로 소비가 멈추면 정상 스트리밍 완료 로그가 없을 수 있다. 되묻기·결과없음·오류 문구는 완성 문자열이다.

token_usage는 요청 전체 사용량이며 서브 분류·카드명 재조회 판정·혜택 관련성 판정·답변 생성 LLM이 합산된다. 두 판정기는 `create_llm_usage_callback(stage="product_guide.card_name_retry" / "product_guide.benefit_relevance")`로 공통 계측에 잡힌다.

## 코드 위치별 기본 점검

| 위치 | 확인할 내용 |
|---|---|
| graph._run_subagent 종료 | matches 전체, card_names 한글·영문 쌍, benefit_keywords |
| graph._call_mcp | registry handler 선택, terminal 상태, 재조회 step 여부 |
| build_search_arguments | detail별로 버려진 값, all_benefits, 연회비 인자 |
| product_guide_card_search | 1차 조회상태, 재조회 여부·제목 |
| hide_search_only_card_names | 숨긴 카드명, 조회상태 변경 |
| _filter_irrelevant_benefits | 남긴 혜택·뺀 혜택·뺀 카드 |
| product_guide_rag_output | 오류 / 되묻기 / 결과없음 / 스트림 준비 분기 |
| _stream_product_guide_answer | 답변 규칙 결합, 실제 최종 LLM 시작·완료 |
| api.py | 출력 검사·차단·프론트 전송·종료 |

## 단계별 logger 삽입 가이드

아래는 문서용 예시이며 실행 코드에는 적용하지 않았다. 동일 위치의 기존 로그를 교체하여 중복을 줄인다. 로그 순번 없이 `[SUBAGENT]`, `[MCP]`, `[ANSWER]`로 역할을 구분하고 기존 request_id 등 추적 필드를 유지한다. 기존 예외 진단·raise는 삭제하지 않는다.

product_guide.py의 기존 로그는 모두 `========`로 시작해 현재 필터에서 숨겨질 수 있다. 관측이 필요한 위치는 아래 예시로 **교체**한다. 결과 JSON 전체·혜택 본문은 찍지 않고 건수·상태만 남긴다.

```python
from time import perf_counter
from app.observability import logger
```

### 최종 분류와 실행 연결

**파일:** graph.py, `_run_subagent()`의 상태 결합 이후 `return update` 직전.

```python
if result.agent_code == "PRODUCT_GUIDE":
    logger.info(
        "[SUBAGENT] 세부시나리오 확정 | 에이전트=%s | 매칭=%s",
        result.agent_code,
        [
            {
                "detail": item.detail_scenario_code,
                "card_names": item.parameters.get("card_names"),
                "benefit_keywords": item.parameters.get("benefit_keywords"),
            }
            for item in result.matches
        ],
    )
```

카드명과 혜택어는 상품 정보이므로 그대로 남겨도 되지만, 운영 정책상 길이만 남겨야 하면 개수로 바꾼다.

**파일:** graph.py, `_call_mcp()`에서 function_handler의 None 검사 이후, run_scenario_handler 호출 전.

```python
if single.agent_code == "PRODUCT_GUIDE":
    logger.info(
        "[MCP] 실행 연결 | 세부시나리오=%s | handler=%s",
        single.detail_scenario_code,
        function_handler.code,
    )
```

### 1차 조회 요청·반환

**파일:** product_guide.py, `product_guide_card_search()`. 기존 `======== 카드상품 조회 실행` 로그를 교체하고 1차 `context.call` 전후에 시간을 잰다.

```python
logger.info(
    "[MCP] 카드상품 조회 시작 | 세부시나리오=%s | 카드명수=%d | 혜택어수=%d | 전체혜택본문=%s | 인자키=%s",
    detail_code,
    len(arguments["card_names"]),
    len(arguments["benefit_keywords"]),
    arguments["all_benefits"],
    sorted(arguments),
)
search_started = perf_counter()
first = await context.call(
    step_code=PRODUCT_SEARCH_STEP_CODE,
    tool_name=PRODUCT_SEARCH_TOOL_NAME,
    arguments=arguments,
)
first_payload = product_search_payload(first)
logger.info(
    "[MCP] 카드상품 조회 반환 | 세부시나리오=%s | 결과=%s | 조회상태=%s | 카드수=%d | 혜택수=%d | 소요시간=%.3f초",
    detail_code,
    first.outcome,
    first_payload.get("조회상태") if first_payload else "사용불가",
    len(first_payload.get("카드") or []) if first_payload else 0,
    len(first_payload.get("혜택") or []) if first_payload else 0,
    perf_counter() - search_started,
)
```

### 카드명 후보 재조회

**파일:** 같은 함수. 기존 `======== 카드상품 후보 제목으로 재조회`를 교체하고 재조회 호출 전후에 시간을 잰다.

```python
logger.info(
    "[MCP] 카드명 후보 재조회 | 세부시나리오=%s | 질문카드명=%s | 재조회카드명=%s",
    detail_code,
    arguments["card_names"],
    retry_title,
)
retry_started = perf_counter()
retried = await context.call(...)  # 기존 호출 유지
retried_payload = product_search_payload(retried)
logger.info(
    "[MCP] 카드명 재조회 반환 | 세부시나리오=%s | 결과=%s | 조회상태=%s | 소요시간=%.3f초",
    detail_code,
    retried.outcome,
    retried_payload.get("조회상태") if retried_payload else "사용불가",
    perf_counter() - retry_started,
)
```

**파일:** 같은 파일, `_retry_card_title()`의 `selected = await _card_name_candidate_selector.select(...)` 다음. 재조회하지 않은 이유를 확인할 때 쓴다.

```python
logger.info(
    "[SUBAGENT] 카드명 후보 판정 | 질문카드명수=%d | 후보수=%d | 판정제목=%s",
    len(card_names),
    len(candidates),
    text(selected) or "없음",
)
```

판정기가 등록되지 않은 로컬 환경에서는 이 로그에 도달하지 않는 것이 정상이다.

### 결과 정리와 혜택 판정

**파일:** product_guide.py, `hide_search_only_card_names()`와 `keep_relevant_benefits()`의 기존 `========` 로그를 `[ANSWER]` 접두사로 교체한다. 예:

```python
logger.info(
    "[ANSWER] 혜택 관련성 판정 반영 | 혜택어=%s | 남긴혜택수=%d | 뺀혜택수=%d | 뺀카드수=%d | 조회상태=%s",
    list(benefit_keywords),
    len(kept),
    len(entries) - len(kept),
    len(dropped_cards),
    cleaned.get("조회상태"),
)
```

**파일:** 같은 파일, `_filter_irrelevant_benefits()`의 `matched = await judge.judge(...)` 전후. 판정 시간을 본다.

```python
judge_started = perf_counter()
matched = await judge.judge(...)  # 기존 호출 유지
logger.info(
    "[ANSWER] 혜택 관련성 판정 | 세부시나리오=%s | 입력혜택수=%d | 선택=%s | 소요시간=%.3f초",
    item.detail_scenario_code,
    len(entries),
    matched,
    perf_counter() - judge_started,
)
```

matched가 None이면 판정 실패로 거르지 않은 것이다. 판정 토큰은 `product_guide.benefit_relevance` stage의 기존 계측에서 확인한다.

### 고정 문구 분기와 스트림 준비

**파일:** product_guide.py, `product_guide_rag_output()`. 기존 `카드상품 조회 결과 전처리 완료`를 교체하고 각 return 직전에 사유를 남긴다.

```python
logger.info(
    "[ANSWER] 카드상품 결과 정리 | 세부시나리오=%s | 조회상태=%s | 출처문서수=%d",
    [item.detail_scenario_code for item in context.items],
    statuses,
    len(documents),
)
```

```python
logger.info("[ANSWER] RAG 고정답변 | 에이전트=PRODUCT_GUIDE | 사유=도구오류")
logger.info("[ANSWER] RAG 고정답변 | 에이전트=PRODUCT_GUIDE | 사유=카드명후보되묻기")
logger.info("[ANSWER] RAG 고정답변 | 에이전트=PRODUCT_GUIDE | 사유=결과없음")
logger.info(
    "[ANSWER] 통합 스트림 준비 | 에이전트=PRODUCT_GUIDE | 세부요청수=%d | 재조회포함=%s",
    len(requests),
    any("카드명재조회" in request for request in requests),
)
```

### 실제 답변 스트리밍 시작과 완료

**파일:** product_guide.py, `_stream_product_guide_answer()`에서 system_prompt 결합 이후, 실제 `try:` 바로 위. 기존 시작·완료 로그를 교체한다.

```python
stream_started = perf_counter()
logger.info(
    "[ANSWER] 답변 스트리밍 시작 | 에이전트=PRODUCT_GUIDE | 세부요청수=%d | 결과JSON길이=%d",
    len(requests),
    len(requests_text),
)
# 기존 try / async for / except 유지
logger.info(
    "[ANSWER] 답변 스트리밍 소비 완료 | 에이전트=PRODUCT_GUIDE | 소요시간=%.3f초",
    perf_counter() - stream_started,
)
```

결과JSON길이가 크면 MCP 서버의 `PRODUCT_RESULT_MAX_CHARS`와 LLM 입력 한도를 함께 확인한다.

### API 출력 결과 확인

**파일:** api.py, 기존 `if output_blocked:` 바로 위.

```python
if result.classification.agent_code == "PRODUCT_GUIDE":
    logger.info("[ANSWER] 출력 판정 | 에이전트=PRODUCT_GUIDE | BLOCK=%s", output_blocked)
```

## 정상·분기 로그를 읽는 순서

```text
세부시나리오 확정 → 실행 연결
→ 카드상품 조회 시작·반환
→ (확인필요) 카드명 후보 판정 → (판정 성공) 재조회 반환
→ 검색용 카드명 숨김 → 혜택 관련성 판정·반영
→ 카드상품 결과 정리
→ RAG 고정답변 또는 통합 스트림 준비
→ 답변 스트리밍 시작 → 정상 소비 완료 또는 중단 → 출력 판정
```

| 질문 예 | 기대 흐름 |
|---|---|
| `탭탭오 연회비 얼마야?` | CARD_ANNUAL_FEE → 1차 정상(또는 일부확인 → 영문명 숨김 → 정상) → 답변 |
| `더 원 카드 혜택 알려줘` | 1차 확인필요 → 후보 판정 `THE 1(…)` → 재조회 정상 → 답변 첫머리에 확정 제목 |
| 존재하지 않는 카드명 | 1차 확인필요 → 판정 null → 후보 번호 목록으로 되묻기 |
| `넷플릭스 할인되는 카드 뭐 있어?` | BENEFIT_TARGET_CARDS → 혜택 판정으로 무관한 혜택·카드 제거 → 답변 |
| 위 질문에서 남는 카드 없음 | 혜택 판정 후 결과없음 → 안내 문구 |
| `XX카드 주유 할인 돼?` (주유 혜택 없음) | 카드는 남고 검색혜택 `찾은 혜택 없음` → "확인되지 않습니다" 답변 |
| `연회비 없는 카드 알려줘` | CARD_PRODUCT_GUIDE_SEARCH, fee_max=0 → Filter 조회 → 답변 |
| 연회비와 혜택을 함께 묻는 복합 질문 | detail별 조회가 반복되고 답변 LLM은 한 번 |

## 유지보수와 장애 확인 순서

| 현상 | 먼저 확인할 위치 |
|---|---|
| 카드명이 있는데 매번 되묻기 | card_names 한글·영문 쌍, MCP 이름 일치 규칙, 판정기 등록 여부 |
| 엉뚱한 카드로 답함 | 재조회 제목, card_name_retry.md 기준 |
| 혜택 질문인데 무관한 카드가 섞임 | 혜택 판정 실행 조건, benefit_relevance.md, benefit_min_score |
| 맞는 카드가 빠짐 | 혜택어 원문 유지 여부, 혜택 판정의 과도한 제거, hybrid_limit |
| 혜택 전체 질문에 일부만 나옴 | all_benefits 값, 생략된혜택(문자 예산) |
| 전월실적·제외 매출이 없다고 답함 | all_benefits, 혜택 본문 잘림 여부 |
| 연회비 조건 결과가 이상함 | fee_min·fee_max 변환, fee_holder·fee_market, FeeStatus |
| 답변에 "참고로 …" 문장이 붙음 | 답변 규칙 md 덧붙임 금지 규칙, MCP 결과에 자연어 메모가 다시 생겼는지 |
| 로고 질문에 브랜드가 틀림 | card_brand 힌트, 발급가능브랜드, card_brand_availability.md |
| prepare가 느림 | 혜택 판정 LLM, 재조회 판정 LLM |

| 요구사항 | 변경 위치 |
|---|---|
| 질문 → detail, 추출 규칙 | product-guide/v1 scenarios·system.md·manifest.yaml |
| detail별 검색 범위 | product_guide.py `BENEFIT_KEYWORD_DETAIL_CODES`, `ALL_BENEFITS_WITHOUT_KEYWORD_DETAIL_CODES`, `FEE_CONDITION_DETAIL_CODES`, `FEE_SORT_DETAIL_CODES` |
| 검색 조정값 | `PRODUCT_SEARCH_OPTIONS`, `PRODUCT_SEARCH_OPTIONS_BY_DETAIL` |
| 카드명 재조회 끄기·기준 | `CARD_NAME_RETRY_ENABLED`, card_name_retry.md |
| 혜택 판정 끄기·기준 | `BENEFIT_RELEVANCE_FILTER_ENABLED`, benefit_relevance.md |
| 답변 형식 | rag/product_guide/<detail 소문자>.md |
| 되묻기·결과없음 문구 | fixed_responses.py `("PRODUCT_GUIDE", …)` |
| 이름 일치·Hybrid/Filter 조합·결과 JSON | MCP_server/app/product_search/retriever.py, result.py |

## 로컬과 원본 비교 시 확인할 사항

사용자가 설명한 원본은 세부 기능이 연결된 상태다. 다음은 로컬 코드에서 확인된 사실이며 원본도 동일하다는 뜻이 아니다.

- 카드명 규칙은 GENOS 상품검색 서브(product_search/1.10)를 따른다고 코드에 적혀 있다. 원본이 그 서브를 그대로 쓰면 인자 구성과 재조회 부분은 원본 코드로 다시 확인한다.
- 두 판정기는 GenOS 토큰이 없으면 등록되지 않는다. 로컬에서 재조회·혜택 판정 로그가 안 보이는 것은 정상이다.
- PRODUCT_GUIDE는 reranker·answerability를 쓰지 않는다.
- 결과 JSON의 한글 키는 로컬 작업본(consultant_agent)의 MCP_server 기준이다. 사내 MCP의 `search_card_product` 응답 키가 같아야 한다. 키 이름이 바뀌면 결과 정리 함수 전체가 영향을 받는다.
- 로컬 answers.py는 공통 `rag/system.md`만 넘기므로 product_guide.py가 detail 답변 규칙을 직접 붙인다. 원본이 `system_for()`로 이미 붙인다면 중복 방지 조건(같은 문자열 포함 여부)이 동작하는지 확인한다.
- 검색 조정값(80 / 0.5 / 0.5)은 로컬 기준값이다.

핵심 인수인계 단위는 **detail → 검색 인자(범위 고정) → 조회상태 → 재조회 → 카드명 숨김·혜택 판정 → 고정 문구 분기 → 답변 규칙 → 스트림**이다. 이 레포의 코드와 로그의 정상 동작을 설명하는 문서이며 운영 데이터·LLM 응답 품질을 검증한 결과서는 아니다.

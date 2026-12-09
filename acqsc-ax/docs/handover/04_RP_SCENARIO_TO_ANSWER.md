# 04. RP 분류·문서 RAG·아파트 검색·action 인수인계

기준일: 2026-11-19. 현재 로컬 코드·활성 프롬프트 기준이다. 운영 도구 계약·실제 모델의 분류 품질을 인증하는 문서는 아니다. 공통 입구와 재개는 [01](01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md), 오류 관측은 [05](05_ERROR_WARNING_CRITICAL_LOGGING.md)를 함께 읽는다.

## 목차

- [1. RP의 세 가지 실행 경로](#1-rp의-세-가지-실행-경로)
- [2. 코드와 프롬프트 지도](#2-코드와-프롬프트-지도)
- [3. 활성 문서 detail](#3-활성-문서-detail)
- [4. 조건 설명과 실제 고객 기록 확인의 구분](#4-조건-설명과-실제-고객-기록-확인의-구분)
  - [전기요금 오분류 사례와 현재 보강 내용](#전기요금-오분류-사례와-현재-보강-내용)
- [5. 고정답변을 역추적하는 방법](#5-고정답변을-역추적하는-방법)
- [6. 문서 검색 전체 흐름](#6-문서-검색-전체-흐름)
- [7. 문서 정제·점수·answerability](#7-문서-정제점수answerability)
- [8. 아파트 주소의 원문 추출 계약](#8-아파트-주소의-원문-추출-계약)
- [9. 주소구분·주소 재입력 순서](#9-주소구분주소-재입력-순서)
- [10. 아파트 MCP 인자와 결과](#10-아파트-mcp-인자와-결과)
- [11. NEXT_PAGE 흐름](#11-next_page-흐름)
- [12. 무데이터 문구의 주소 치환](#12-무데이터-문구의-주소-치환)
- [13. 변경 작업별 최소 수정 지점](#13-변경-작업별-최소-수정-지점)
- [14. 인수 테스트 시나리오](#14-인수-테스트-시나리오)
- [15. 일반 주소 재입력의 상태 수명주기](#15-일반-주소-재입력의-상태-수명주기)
- [16. 실제 연결 테스트를 재현하는 기록 양식](#16-실제-연결-테스트를-재현하는-기록-양식)
- [상세 로그 삽입 가이드 — 기존 설명 복원 및 현행화](#상세-로그-삽입-가이드--기존-설명-복원-및-현행화)
  - [단계별 logger 삽입 가이드](#단계별-logger-삽입-가이드)
  - [정상·분기 로그를 읽는 순서](#정상분기-로그를-읽는-순서)
  - [아파트 조회 전용 로그 위치](#아파트-조회-전용-로그-위치)
  - [아파트 경로별 예상 흐름](#아파트-경로별-예상-흐름)
- [부록 A. 현재 manifest와 Python 연결 대조표](#부록-a-현재-manifest와-python-연결-대조표)
- [부록. 함수 탐색 지도](#부록-함수-탐색-지도)

## 1. RP의 세 가지 실행 경로

| 경로 | 목적 | 외부 호출 | 답변 |
|---|---|---|---|
| RP_DOCUMENTS | 특정 서비스의 기준·방법·전환 조건 | 문서 검색 MCP, answerability, 생성 LLM | 문서 근거 답변 |
| APARTMENT_RP_LIST | 주소·지역·역명으로 관리비 연결 가능 단지 조회 | 주소구분 입력 뒤 조회 MCP | 조회 표와 페이지 안내 |
| RP_FIXED_GUIDANCE | 지원 범위·고객 상태 제한·신청/취소 경로 안내 | 업무 MCP 생략 | 고정 문구 |

고정문이 나왔다고 모두 분류 실패인 것은 아니다. 문서 경로에서도 무데이터·점수 미달·answerability false가 고정문으로 끝난다. 실제 고객 상태 제한 문구와 RAG 고정문을 먼저 구분해야 한다.

## 2. 코드와 프롬프트 지도

| 위치 | 책임 |
|---|---|
| [system.md](../../prompts/subagents/rp/v1/system.md) | 서비스/상태조회/아파트 검색의 우선 분류 |
| [manifest.yaml](../../prompts/subagents/rp/v1/manifest.yaml) | detail description, parameters, 추천질문 |
| [01_rp_documents.md](../../prompts/subagents/rp/v1/scenarios/01_rp_documents.md) | 서비스별 RAG 경계 |
| [02 아파트 지침](../../prompts/subagents/rp/v1/scenarios/02_apartment_management_fee_rp_eligibility.md) | 주소 원문 추출·검색값 유형 |
| [04_fixed_guidance.md](../../prompts/subagents/rp/v1/scenarios/04_fixed_guidance.md) | 고정안내 선택 조건 |
| [subagents/router.py](../../app/subagents/router.py) | query/original_query 전달·구조화 출력 |
| [rp.py](../../app/mcp/scenarios/rp.py) | 검색·정제·RAG·아파트 action과 조회 |
| [scenario_actions.py](../../app/scenario_actions.py) | action 정의, 입력 검증, 필요 입력 중단 |
| [graph.py](../../app/graph.py) | 고정안내 우선, MCP 실행, HITL 저장·재개 |
| [fixed_responses.py](../../app/subagents/fixed_responses.py) | 실제 고정 문구와 주소형 무데이터 |
| [answers.py](../../app/answers.py) | 문서 batch, 답변 준비, 무데이터 최종 처리 |

RP 분류 프롬프트와 최종 RAG 답변 프롬프트는 별개다. 고정 detail 선택 문제는 답변 작성 프롬프트를 고쳐도 해결되지 않는다.

## 3. 활성 문서 detail

현재 RP_DOCUMENT_NUMBER_BY_DETAIL_CODE의 일곱 문서 유형을 RAG로 처리한다.

| detail | 대상 |
|---|---|
| APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE | 아파트 관리비 신청·변경·해지 절차 |
| CITY_GAS_AUTOPAY_GUIDE | 도시가스 신청·공급사·전환 기준 |
| SOCIAL_INSURANCE_AUTOPAY_GUIDE | 사회보험·건강보험·연금 등 자동납부 |
| ELECTRICITY_TV_FEE_AUTOPAY_GUIDE | 한전 전기요금·TV수신료 |
| SAMSUNG_POSTPAID_HIPASS_CARD_GUIDE | 후불하이패스 신청·이용 절차 |
| PAYMENT_NOTIFICATION_SERVICE_GUIDE | 결제 알림 서비스 |
| PAYMENT_DATE_CREDIT_PERIOD_GUIDE | 결제일·신용공여기간 |

RP 실적·환산점수·미반영 조회는 PERFORMANCE_FEE 업무다. rp.py와 Python registry에 복합환산 함수가 남아 있어도 RP manifest에는 그 detail이 없다. 존재하는 함수와 현재 자연어 분류로 도달 가능한 기능을 구분한다.

통신요금 자동납부 신청 경로는 전용 고정안내다. 통신 문서 detail이나 결제 알림서비스로 임의 매핑하지 않는다. 서비스가 특정되지 않은 일반 RP/자동이체 신청 방법은 RP_POST_ISSUANCE_APPLICATION_GUIDANCE 지침을 따른다.

## 4. 조건 설명과 실제 고객 기록 확인의 구분

분류는 사용자가 이미 제공한 조건과 새로 확인하고 싶은 사실을 분리해야 한다.

| 질문 성격 | 처리 |
|---|---|
| 타사/은행에 납부 중인데 당사 연결 가능한가 | 해당 서비스의 전환 기준 문서 |
| 이 고객이 어느 카드사로 납부 중인가 | 고객 상태 확인 제한 |
| 어제 접수한 건이 완료됐는가 | 고객 상태 확인 제한 |
| 일반 해지 필요 여부·방법 | 해당 서비스 문서 |
| 이 고객 접수를 취소해 달라 | 취소 고정안내 |
| 특정 장소의 관리비 지원 단지를 찾는다 | 아파트 조회 |

`건`, `고객`, `연결돼?`라는 단어만으로 개별 기록 조회라고 판단하지 않는다. 반대로 고객 이름이 없더라도 특정 접수의 실제 결과를 묻는다면 제한 경로다.

### 전기요금 오분류 사례와 현재 보강 내용

`전기요금 타사 자동이체건 연결돼?`는 타사 납부 조건에서 당사로 전환 가능한지 묻는 질문이다. 현재 system·문서 시나리오·고정안내 시나리오·manifest에 ELECTRICITY_TV_FEE_AUTOPAY_GUIDE만 선택하도록 보강되어 있다. 고객 납부내역 제한과 함께 선택하지 않으며, rag_query/keywords도 전환 조건을 유지하도록 한다.

이 변경은 프롬프트 규칙이다. Python이 특정 문장을 강제로 detail에 매핑하는 분기는 추가하지 않았다. 실제 모델 통과를 보장한다고 해석하지 않는다. 반례인 `어제 접수한 전기요금 건 연결 완료됐는지 조회해줘`는 계속 RP_CUSTOMER_PAYMENT_GUIDANCE다.

## 5. 고정답변을 역추적하는 방법

| 사용자에게 나온 문장/성격 | 확인할 분기 |
|---|---|
| 고객 자동납부 내역은 확인 불가합니다… | RP_CUSTOMER_PAYMENT_GUIDANCE |
| 고객 RP 신청건은 취소 불가합니다… | RP_APPLICATION_CANCEL_GUIDANCE |
| RP신청은 당사 대표번호… | RP_POST_ISSUANCE_APPLICATION_GUIDANCE |
| 통신사별 신청 경로 | RP_TELECOM_AUTOPAY_GUIDANCE |
| 조회 결과가 없습니다 | MCP NO_DATA 또는 RAG NO_DOCUMENTS |
| 조회된 RP 업무 문서만으로는… | answerability false |

첫 번째 고객 상태 제한이면 graph가 고정답변 등록을 발견하고 문서 검색을 생략한다. 검색 점수나 답변 프롬프트부터 수정하면 원인 계층을 놓친다.

1. 현재 질문 원문을 확인한다.
2. `FLOW 질문 보정 완료`의 보정문이 의미를 바꾸었는지 확인한다.
3. `FLOW 서브 LLM 원선택`에서 실제 detail을 확인한다.
4. `FLOW 세부 시나리오 분류 완료`와 고정답변 선택을 확인한다.
5. GUIDE가 맞을 때만 검색→score→answerability를 조사한다.

RP의 original_query는 현재 아파트 주소 추출용으로 명시되어 있다. 전기 문서 분류는 기본적으로 마스터 보정 query를 사용하므로, 보정 단계에서 전환 가능 문의가 접수 완료 문의로 바뀌었는지도 봐야 한다.

## 6. 문서 검색 전체 흐름

```text
RP 문서 detail 확정
→ registry.rp_document_search
→ rag_query / keywords / 서버 문서번호
→ databricks_hybrid_search (FIRST)
→ graph가 모든 RP 1차 content 길이 합산
→ 조건 충족 시 SECOND
→ rp_document_rag_output: 정제·점수 필터
→ 문서 없음 또는 answerability 판정
→ 공통 system + detail 답변 지침 + 이력·사용자·문서
→ 최종 LLM 한 번 스트리밍
→ 공통 OUTPUT 검사/SSE
```

rag_query가 비면 refined_query를 사용한다. keywords는 helper로 정규화한다. 문서번호는 RP_DOCUMENT_NUMBER_BY_DETAIL_CODE에서만 얻는다. 자격기준과 달리 parameter/request_context의 document_number fallback을 사용하지 않는다. 매핑 누락이면 ValueError다.

현재 매핑 값은 개발 식별자이며 운영 blsm_doc_id로 교체해야 한다. filter는 `{"blsm_doc_id":["문서번호"]}` 형식의 JSON 문자열이다. query_type=HYBRID, index_name=rp_documents, 도구=databricks_hybrid_search다.

| 검색 차수 | step_code | output_type | num_results |
|---|---|---|---:|
| FIRST | RP_DOCUMENT_SEARCH | summary | 5 |
| SECOND | RP_DOCUMENT_SEARCH_SECOND | full | 30 |

전체 1차가 SUCCESS이고 아직 SECOND가 아니며 content/cnk_nm 합계가 12,000자를 초과할 때만 재검색한다. 문서가 적거나 answerability가 false여서 재검색하는 것이 아니다. graph가 최종 terminal을 교체하므로 원장 전체를 다시 합쳐 이중 답변하지 않는다.

## 7. 문서 정제·점수·answerability

preprocess_rp_documents는 structuredContent object와 data list를 요구한다. 각 행은 object여야 한다. content가 없으면 cnk_nm을 fallback으로 사용하고 둘 다 비면 제외한다. document_id가 없으면 request_id와 순번을 사용한다.

metadata에는 detail 코드, MCP request_id, source_uri, updated_at, score, matched_query, search_arguments를 넣는다. 최종 문서는 score가 bool이 아닌 int/float이고 0.58 이상일 때 통과한다. 문자열 score와 누락 score는 제외된다.

문서가 없으면 RP_NO_DOCUMENTS_ANSWER, answerability=false면 RP_NOT_ANSWERABLE_ANSWER다. 두 문구는 fixed_responses.py에서 관리한다. RP_ANSWERABILITY_CHECK_ENABLED는 현재 True이며 통합 query와 documents를 전달한다.

여러 RP 문서 detail은 하나의 batch로 모아 최종 LLM을 한 번 호출한다. APARTMENT_RP_LIST 같은 일반 조회 detail이 RAG batch로 들어오면 오류다. RAG output은 source_documents와 searchPass/documentCount/documentCharacterCount를 반환한다.

## 8. 아파트 주소의 원문 추출 계약

분류는 보정 query를 참고하되 address/address_kind는 현재 원문에서만 추출하도록 한다. refinement에는 아파트 검색 입력 전체를 원문 보존하는 규칙도 있다. 과거 주소를 현재 위치에 덧붙이거나 오탈자·띄어쓰기·번호를 임의 교정하지 않는다.

| address_kind | 의미 | 처리 |
|---|---|---|
| ADDRESS | 주소·지역 또는 허용된 구체적 ~단지 | 검색값 사용 |
| STATION | 역명 위치 | 끝의 역 제거 후 검색 |
| APARTMENT_NAME | 일반 아파트명만 있음 | 주소 재입력 |
| NONE | 검색값 없음 | 구분 선택/주소 입력 |

일반 아파트명·상세 동/호·괄호 참고 부분은 주소 추출 지침에서 제외한다. 목동5단지 같은 구체적 ~단지는 허용하는 별도 규칙이 있다. 도로명/지번과 아파트명이 함께 있으면 주소를 우선한다.

`normalize_apartment_search_address`는 아파트/관리비/RP/주소 같은 일반 단어만 있는 값을 비운다. handler는 APARTMENT_NAME/NONE 또는 아파트·상세 동/호가 남은 invalid_search를 추가 검사한다. 이 Python 방어는 완전한 주소 파서가 아니므로 실제 추출 품질은 LLM 지침과 함께 검증한다.

## 9. 주소구분·주소 재입력 순서

신주소/구주소는 LLM이 주소 모양을 보고 임의 확정하는 값이 아니다. action을 통해 사용자가 선택한다.

| 외부 값 | 내부/MCP inqrDvC |
|---|---|
| new | 1 |
| old | 2 |

`parse_apartment_address_type`은 new/old를 검증한다. `SELECT_ADDRESS_TYPE`은 choice action이며 guardrail_enabled=False다. 코드 선택값을 일반 문장 검사와 혼동하지 않는다.

handler 순서:

1. address/address_kind를 검증하고 잘못된 검색값을 비운다.
2. 아파트명만 있거나 잘못된 검색값이거나 재입력 대기 중인데 주소가 없으면 먼저 INPUT_ADDRESS를 요청한다.
3. 그 외 address_type이 1/2가 아니면 SELECT_ADDRESS_TYPE을 요구한다.
4. 구분은 있지만 주소가 없으면 신주소/구주소 입력 문구를 반환한다.
5. 둘 다 준비되면 MCP를 호출한다.

따라서 모든 질문에서 무조건 신주소/구주소 선택이 먼저 나오는 구조는 아니다. 아파트명만 있는 입력은 주소 재입력이 먼저일 수 있다.

INPUT_ADDRESS는 `await_message_input=True`로 일반 채팅 재입력을 유도한다. 다음 채팅은 의도분류와 주소 추출을 다시 수행하고, 저장된 주소구분을 pending 문맥으로 유지한다. 재입력한 문장 전체가 검증 없이 MCP address가 되는 것으로 설명하면 안 된다.

## 10. 아파트 MCP 인자와 결과

| key | 값 |
|---|---|
| bearerToken | 현재 요청 access_token |
| emdNm | 추출·검증된 address |
| atrRgno | 실제 context.employee_id |
| inqrDvC | 1 또는 2 |
| inqrCt | 50 |
| nextEtxtKeyCn / no2NextKeyCn | 다음 페이지 yes 때 저장 키, 최초는 빈 값 |
| session_id / employee_id | 공통 MCP 실행기 주입 |

현재 도구명은 test_tool이고 step_code는 APARTMENT_RP_LIST다. 운영 실제 도구명과 envelope를 검증한다. 코드 1001은 공통 client에서 NO_DATA로 정규화한다.

`apartment_rp_list_output`은 기존 2컬럼 output을 이용해 아파트명·주소 표를 만들고 `N페이지 조회 결과입니다`를 붙인다. 별도 자연어 생성 LLM으로 임의 아파트를 추가하는 구조가 아니다.

## 11. NEXT_PAGE 흐름

```text
현재 페이지 SUCCESS
→ nextEtxtYn == Y 확인
→ post_answer_action에 NEXT_PAGE와 다음 키 저장
→ 현재 표/문장 응답 후 action 제공
→ 사용자 yes/no
→ HITL 입력 검증
→ no: 완료
→ yes: 기존 조회 step 무효화, 페이지 번호 증가, 저장 키로 다음 호출
```

다음 페이지 유무는 `_has_next_apartment_page`가 응답의 nextEtxtYn을 확인한다. `_apartment_page_value`는 직접 키와 objId/objVal 및 중첩 구조에서 값을 찾는다. `result/structuredContent/structuredContext`가 중첩되는 경우를 처리한다.

post_answer_action에는 emdNm/atrRgno/inqrDvC/inqrCt/다음 키/page_number를 보존한다. page_number는 내부 화면 상태이며 MCP 인자는 아니다. no1Grid 원본을 재개 상태에 불필요하게 저장하지 않는다.

`context.complete`는 원장에 기록한 동일 terminal 객체를 요구한다. post action을 붙이려고 result.model_copy로 새 객체를 만들어 반환하면 검증 실패가 생길 수 있어 원래 result의 메타데이터를 갱신한다.

## 12. 무데이터 문구의 주소 치환

handler의 APARTMENT_RP_NO_DATA_MESSAGE만 바꿔 최종 문구가 바뀐다고 가정하지 않는다. answers에서 detail별 SUBAGENT_NO_DATA_RESPONSES를 적용하는 경로가 있다.

SubagentFixedResponse.message_for는 user_name, address, address_label을 받는다. address_message가 있고 주소와 라벨이 모두 있으면 주소용 문구에 `{address_label}`/`{address}`를 치환한다. 없으면 모집인 구분별/default_message를 사용한다.

문구 변경 후에는 new/old, 주소 있음/없음, 최초 1001/다음 페이지 1001을 나누어 확인한다. 모듈 import 시 가져오는 RAG 고정문 상수도 있으므로 프로세스 재시작이 필요하다.

## 13. 변경 작업별 최소 수정 지점

| 요구사항 | 우선 수정 위치 | 함께 확인 |
|---|---|---|
| 전환 문의가 고객 제한으로 감 | system + 해당 scenario + manifest description | 원문/보정문, 실제 선택 코드 |
| 문서 검색어 이상 | RP 분류 지침/parameters | query/keywords·문서번호 |
| 문서번호 변경 | RP_DOCUMENT_NUMBER_BY_DETAIL_CODE | 검색 filter·운영 권한 |
| 검색 schema 변경 | preprocess_rp_documents | score 자료형, cnk_nm fallback |
| 주소에 아파트명 포함 | 주소 추출 지침 + handler 검증 | 원문 재입력 경로 |
| 주소 선택 문구 변경 | action 정의/상수 | API의 message 입력 모드 |
| 무데이터에 주소 표시 | fixed_responses + answer 전달 | address_type 라벨 |
| 다음 페이지 안 뜸 | nextEtxtYn 추출·post action·HITL | keys·무효화 step·no 종료 |
| 표 컬럼 변경 | apartment_rp_list_output 및 정제 | 실제 그리드 계약 |

## 14. 인수 테스트 시나리오

- 전기 타사 자동이체건 연결돼? → 전기 GUIDE만 선택.
- 전기 접수건 연결 완료 조회 → 고객 상태 제한 유지.
- 도시가스 타카드 전환/은행 해지 필요 여부 → 도시가스 GUIDE.
- 사회보험 신청 조건과 실제 고객 납부은행 조회를 분리.
- 일반 RP 신청방법과 특정 전기 신청방법을 분리.
- 소공동 자동이체 연결되는 곳 → 아파트 검색.
- 아파트명만, 주소+아파트명, 역명, 구체적 ~단지, 상세 동/호를 비교.
- new/old 선택 전후 재입력, 잘못된 선택값, pending 유지/주제 변경.
- 첫 페이지/yes/no/만료/다른 사번/세션 변경 재개.
- nextEtxtYn=Y/N, 키 누락, 중첩 envelope, 1001.
- RAG 점수 경계·문자열 score·문서 없음·answerability false·LLM 오류.

관련 테스트는 test_rp_original_query.py, test_rp_page_completion.py, test_rp_score_master_routing_prompt.py, test_rag_stream_guardrail_policy.py다. prompt 문자열 검사는 실제 LLM의 정답률 평가와 다르다. 문서 변경이나 프롬프트 변경 후 활성 버전과 모든 워커 재시작 여부를 함께 기록한다.

## 15. 일반 주소 재입력의 상태 수명주기

INPUT_ADDRESS는 일반 채팅으로 돌아오므로 다음 요청에 thread_id가 없을 수 있다. API는 사번·세션·서비스의 RP pending 포인터로 기존 대기를 찾는다. body thread가 오래되어 찾지 못한 경우 최신 포인터 fallback도 확인한다.

검증 조건은 같은 직원, await_message_input=True, action_code=INPUT_ADDRESS, 저장 address_type이 빈 값/1/2 중 하나라는 것이다. 유효하면 이전 HITL과 포인터를 제거하고 새 thread를 만든다. request_context.rp_apartment_pending에는 주소구분만 전달한다.

새 subagent가 APARTMENT_RP_LIST를 선택했을 때 graph._run_subagent가 pending 주소구분을 해당 match.parameters에 합친다. 다른 RP detail이나 다른 업무를 선택했는데 아파트 주소구분을 강제로 적용하지 않는다. 이 흐름 때문에 일반 주소 입력과 humanInput action 재개를 같은 것으로 구현하면 안 된다.

포인터만 남고 본 상태가 만료됐다면 포인터를 정리한다. 실제 배포에서는 TTL·새 대기 생성·다른 세션·직원 변경 사례를 같이 검증한다.

## 16. 실제 연결 테스트를 재현하는 기록 양식

| 기록 항목 | 예 |
|---|---|
| 원문 | 전기요금 타사 자동이체건 연결돼? |
| 보정문 | 의미가 같은 전환 가능 문의인지 기록 |
| 활성 버전/워커 재시작 | RP v1 / 배포 시각 |
| 서브 원선택 | ELECTRICITY_TV_FEE_AUTOPAY_GUIDE 또는 실제 오선택 |
| 후처리 detail | 최종 matches |
| 검색 호출 여부 | RP_DOCUMENT_SEARCH 존재 여부 |
| 문서 통과 수 | score 0.58 이상 건수 |
| answerability | True/False/예외 |
| 사용자 답변 종류 | 문서 답변/고객 제한/무데이터/근거 부족 |

이 기록으로 분류 품질과 검색 품질을 분리한다. 분류가 맞아도 실제 전환 가능 여부는 검색 문서에 따라 답해야 하며 프롬프트 예시만 보고 무조건 가능하다고 응답하면 안 된다.

## 상세 로그 삽입 가이드 — 기존 설명 복원 및 현행화

이 절은 기존 문서의 단계별 삽입 위치와 코드 예시를 복원한 실무 가이드다. **문서용 적용 예시이며 이번 작업에서 실행 코드에 로그를 추가한 것은 아니다.** 각 블록의 파일·함수·삽입 전후를 함께 읽고 기존 return/raise와 업무 인자를 유지한다. 코드의 실제 함수명을 기준으로 찾고 이전 줄번호를 고정 위치로 사용하지 않는다.

`[MASTER]`, `[SUBAGENT]`, `[MCP]`, `[ANSWER]` 또는 `FLOW` 접두어는 현재 compact INFO 필터의 `========` 숨김 대상이 아니다. 같은 의미의 기존 logger가 있으면 교체하고 중복 출력하지 않는다. 원문·토큰·고객정보를 로그에 무조건 추가하지 말고 길이·건수·상태·필요한 안전한 업무값으로 확인한다. `%s`는 dict/날짜/None에도 사용할 수 있고 `%d`는 정수, `%.3f`는 숫자 시간에 사용한다.

### 단계별 logger 삽입 가이드

아래는 문서용 예시이며 실행 코드에는 적용하지 않았다. 동일 위치의 기존 로그를 교체하여 중복을 줄인다. 로그 순번 없이 `[SUBAGENT]`, `[MCP]`, `[ANSWER]`로 역할을 구분하고 기존 request_id 등 추적 필드를 유지한다. 정상 완료와 예외 로그를 구분하며 기존 예외 진단·raise는 삭제하지 않는다.

시간 측정 파일에 없는 import만 추가한다. 로그 포맷에 파일·줄 번호가 이미 있으므로 함수별 직접 logger 호출 위치가 표시된다. 기존 포맷터의 객체 요약·마스킹은 별도 정책이다.

```python
from time import perf_counter
from app.observability import logger
```

#### 최종 분류와 실행 연결

**파일:** graph.py, `_run_subagent()`의 상태 결합 이후 `return update` 직전. 전체 매칭을 확인한다.

```python
if result.agent_code == "RP":
    logger.info(
        "[SUBAGENT] 세부시나리오 확정 | 에이전트=%s | 세부코드=%s",
        result.agent_code,
        [item.detail_scenario_code for item in result.matches],
    )
```

**파일:** graph.py, `_call_mcp()`에서 function_handler의 None 검사 이후, run_scenario_handler 호출 전.

```python
if single.agent_code == "RP":
    logger.info(
        "[MCP] 실행 연결 | 세부시나리오=%s | handler=%s",
        single.detail_scenario_code,
        function_handler.code,
    )
```

#### 검색 요청·반환 시간

**파일:** rp.py, `rp_document_search()`의 마지막 `return await context.call(...)`을 아래로 교체하는 예시. 원본의 도구명은 원본 계약대로 유지한다. arguments와 step_code 구성이 모두 끝난 위치다.

```python
logger.info(
    "[MCP] 문서 검색 시작 | 에이전트=RP | 세부시나리오=%s | "
    "검색차수=%s | output_type=%s | 요청건수=%s | 질문길이=%d | 키워드수=%d",
    detail_code,
    context.rag_search_pass,
    arguments.get("output_type"),
    arguments.get("num_results"),
    len(query),
    len(keywords),
)
search_started = perf_counter()
execution = await context.call(
    step_code=step_code,
    tool_name="databricks_hybrid_search",
    arguments=arguments,
)
logger.info(
    "[MCP] 문서 검색 반환 | 에이전트=RP | 세부시나리오=%s | "
    "검색차수=%s | 결과=%s | 업무코드=%s | 소요시간=%.3f초",
    detail_code,
    context.rag_search_pass,
    execution.outcome,
    execution.business_code,
    perf_counter() - search_started,
)
return execution
```

검색 결과의 반환을 기록하는 것이므로 outcome이 ERROR일 수도 있다. 업무코드 None만으로 실패라고 판단하지 않는다. 실제 query·filter를 확인해야 하면 특정 요청에 한정하여 해당 업무값을 추가하고 arguments 전체나 문서 본문을 일괄 출력하지 않는다.

#### 2차 검색 판단

**파일:** graph.py, `_apply_rag_batch_second_search()`에서 `should_search_again = decision["should_search_again"]` 바로 뒤. 공통 변수이므로 업무 조건을 붙인다.

```python
if subagent.agent_code == "RP":
    logger.info(
        "[MCP] 재검색 판단 | 에이전트=%s | 본문글자수=%d | 임계값=%d | "
        "1차전체성공=%s | 이미2차=%s | 재검색=%s",
        subagent.agent_code,
        total_character_count,
        character_threshold,
        all_initial_searches_succeeded,
        already_second,
        should_search_again,
    )
```

이후 `results[result_index] = second_result` 바로 다음에 최종 선택 결과를 확인할 수 있다.

```python
if subagent.agent_code == "RP":
    logger.info(
        "[MCP] 2차 결과 선택 | 세부시나리오=%s | 결과=%s | 본문글자수=%d",
        match.detail_scenario_code,
        second_result.outcome,
        character_counter(second_result),
    )
```

#### 문서 전처리와 필터 완료

**파일:** rp.py, `preprocess_rp_documents()`의 마지막 `return documents` 직전. 실제 외부 행 수와 content 있는 문서 수를 비교한다.

```python
logger.info(
    "[ANSWER] 문서 전처리 | 에이전트=RP | 세부시나리오=%s | 원본행수=%d | 유효문서수=%d",
    detail_scenario_code,
    len(rows),
    len(documents),
)
```

**파일:** 같은 파일, `_filter_rp_documents()`의 마지막 `return selected` 직전.

```python
logger.info(
    "[ANSWER] 검색 점수 필터 | 에이전트=RP | 임계값=%.3f | 입력문서수=%d | 통과문서수=%d",
    threshold,
    len(documents),
    len(selected),
)
```

이 두 함수의 기존 완료 로그를 교체하면 된다. 문서별 제외 로그까지 전부 켜면 같은 요청에 로그가 많이 쌓일 수 있으므로 우선 합계로 확인한다.

#### answerability 결과·시간·토큰

**파일:** rp.py, `rp_document_rag_output()`의 기존 활성 플래그 if 안. 기존 `answerable = await context.answerability.is_answerable(...)`만 아래로 교체하고 뒤의 `if not answerable:` 분기는 그대로 둔다.

```python
# 파일 상단에 추가할 import
from app.observability import collect_llm_usage
```

```python
answerability_started = perf_counter()
with collect_llm_usage() as answerability_usage:
    answerable = await context.answerability.is_answerable(
        query=answer_query,
        documents=documents,
    )
usage = answerability_usage.snapshot()
logger.info(
    "[ANSWER] 답변 가능성 판단 | 에이전트=RP | 문서수=%d | 가능=%s | "
    "입력토큰=%s | 출력토큰=%s | 총토큰=%s | 소요시간=%.3f초",
    len(documents),
    answerable,
    usage["input_tokens"],
    usage["output_tokens"],
    usage["total_tokens"],
    perf_counter() - answerability_started,
)
```

사용량 미제공 또는 LLM을 사용하지 않는 구현은 None이 가능하다. 체크가 꺼져 있으면 이 블록은 실행되지 않는다. false를 API 장애로 기록하지 않는다.

#### 문서 없음·답변 불가 분기

**파일:** 같은 rag_output 함수의 `if not documents:` 안에서 고정답변 return 직전.

```python
logger.info("[ANSWER] RAG 고정답변 | 에이전트=RP | 사유=필터후문서없음")
```

`if not answerable:` 안에서 해당 고정답변 return 직전에는 다음 로그를 둔다.

```python
logger.info("[ANSWER] RAG 고정답변 | 에이전트=RP | 사유=답변가능성false")
```

MCP 자체 NO_DATA는 이 함수에 오기 전에 answers.prepare에서 처리될 수 있다. 그 경우 기존 MCP 무데이터 로그를 확인한다.

#### 통합 답변 스트림 준비

**파일:** 같은 rag_output 함수의 정상 `return ScenarioRagOutput(answer=...` 직전. 답변 LLM 완료라고 이름 붙이지 않는다.

```python
logger.info(
    "[ANSWER] 통합 스트림 준비 | 에이전트=RP | 세부코드=%s | 문서수=%d | 검색차수=%s",
    [item.detail_scenario_code for item in context.items],
    len(documents),
    "SECOND" if second_search_used else "FIRST",
)
```

#### 실제 답변 스트리밍 시작과 완료

**파일:** rp.py, `_stream_rp_document_answer()`에서 실제 `try` 안의 `context.llm is None` 검증을 유지하고, `async for chunk in context.llm.astream(...)` 바로 위. 현재는 테스트 답변 fallback이 없고 LLM 미설정이면 오류다.

```python
stream_started = perf_counter()
logger.info("[ANSWER] 답변 스트리밍 시작 | 에이전트=RP | 문서수=%d", len(documents))
```

기존 try/except 및 yield는 그대로 유지하고, 정상 루프 종료 뒤 기존 스트리밍 완료 logger를 다음으로 교체한다.

```python
logger.info(
    "[ANSWER] 답변 스트리밍 소비 완료 | 에이전트=RP | 세부코드=%s | 소요시간=%.3f초",
    [item.detail_scenario_code for item in context.items],
    perf_counter() - stream_started,
)
```

이 시간에는 yield 이후 소비자의 출력 검사·전송 대기도 포함될 수 있다. 순수 LLM 호출시간으로 표시하지 않는다. LLM의 실제 토큰·호출시간은 기존 observability의 generation 콜백에서 확인한다. 스트림을 만들기만 한 rag_output 함수에 타이머·수집함을 두면 실제 소비 시점과 어긋난다.

마스터용 ContextVar 수집 예시를 async generator 전체의 yield를 가로질러 그대로 감싸는 것은 권하지 않는다. 소비·종료 태스크와 취소 수명을 고려해야 하며, 현재 문서는 그 구조를 변경하지 않는다. 토큰 로그는 요청 추적 식별자로 기존 generation 로그와 연결한다. 정상 스트림을 끝까지 소비하지 않았다면 위 정상 완료 로그가 없어도 된다.

#### API 출력 결과 확인

**파일:** api.py, 답변 출력 루프 이후 기존 `if output_blocked:` 바로 위. token 반복문 안에 넣지 않는다.

```python
if result.classification.agent_code == "RP":
    logger.info("[ANSWER] 출력 판정 | 에이전트=RP | BLOCK=%s", output_blocked)
```

BLOCK=False가 검사 활성화·실제 검사 성공까지 모두 보장하는 것은 아니다. 설정·fail-open은 별도 확인한다. 클라이언트 수신 확인 로그도 아니다.

### 정상·분기 로그를 읽는 순서

```text
세부시나리오 확정 → 실행 연결 → 1차 문서 검색 반환
→ 재검색 판단 → 필요한 경우 2차 검색 반환·선택
→ 전처리 → 점수 필터 → 답변 가능성 판단
→ 통합 스트림 준비 → 답변 스트리밍 시작
→ 정상 소비 완료 또는 중단 → 출력 판정
```

문서 없음과 answerability false에서는 최종 답변 스트리밍 로그가 없는 것이 정상이다. 복수 detail은 검색·전처리가 반복되지만 통합 답변 준비와 최종 답변 LLM은 정상 문서 batch 기준 한 번이다. 서브 분류 LLM, answerability LLM, 최종 답변 LLM을 서로 다른 단계로 구분한다.


### 아파트 조회 전용 로그 위치

아래는 문서 검색 경로의 로그와 별개다. 아파트 조회에 문서수·answerability 로그가 나오지 않는 것이 정상이다.

#### 원본 추출값의 검증 결과

**파일:** rp.py, `apartment_rp_list()`에서 `parameters["address"] = address or None` 다음. address_kind 검증과 STATION 처리까지 반영된 값이다.

```python
logger.info(
    "[SUBAGENT] 아파트 검색값 검증 | 입력유형=%s | 주소있음=%s | 주소구분=%s | 대기문맥있음=%s",
    address_kind,
    bool(address),
    address_type,
    pending is not None,
)
```

추출 직후의 원본 parameters와 비교할 때는 이 로그가 Python 검증 후라는 점에 유의한다. 주소 문자열 자체가 필요하면 이 함수의 address를 특정 요청에 한정해 확인한다.

#### 주소 입력·선택을 요청하기 직전

**파일:** 같은 함수. require/request는 대기 예외를 일으킬 수 있으므로 뒤에 로그를 넣으면 찍히지 않을 수 있다. 각 분기의 호출 바로 앞에 넣는다.

첫 번째 `APARTMENT_ADDRESS_INPUT_ACTION.request(...)` 앞:

```python
logger.info(
    "[SUBAGENT] 아파트 주소 재입력 요청 | 입력유형=%s | 유지주소구분=%s",
    address_kind,
    address_type if address_type in {"1", "2"} else "미선택",
)
```

`APARTMENT_ADDRESS_TYPE_ACTION.require(parameters)` 앞:

```python
logger.info("[SUBAGENT] 아파트 주소구분 선택 요청 | action=SELECT_ADDRESS_TYPE")
```

주소구분 선택 후 주소가 없는 `if not address:` 분기에서 두 번째 request 호출 앞:

```python
logger.info(
    "[SUBAGENT] 아파트 주소 입력 대기 | action=INPUT_ADDRESS | 주소구분=%s | 일반채팅입력=True",
    address_type,
)
```

이 로그는 HITL 저장 성공이 아니라 입력 요구 발생 지점이다. 저장 실패 여부는 graph/API의 기존 오류 진단에서 확인한다.

#### 아파트 한 페이지 MCP 호출과 반환

**파일:** 같은 함수. page_number와 next-key 변수를 만든 뒤, `result = await context.call(...)` 직전에 다음을 넣는다.

```python
apartment_started = perf_counter()
logger.info(
    "[MCP] 아파트 페이지 조회 시작 | 페이지=%d | 주소구분=%s | 다음페이지승인=%s | 다음키있음=%s",
    page_number,
    address_type,
    is_next_page,
    bool(next_text_key or no2_next_key),
)
```

기존 context.call을 유지하고 호출 반환 직후, NO_DATA 분기보다 앞에 다음을 둔다.

```python
logger.info(
    "[MCP] 아파트 페이지 반환 | 페이지=%d | 결과=%s | 업무코드=%s | 소요시간=%.3f초",
    page_number,
    result.outcome,
    result.business_code,
    perf_counter() - apartment_started,
)
```

이 로그는 페이지별 한 번이다. 다음 페이지를 모두 자동 호출한 총시간이 아니다. arguments 전체를 출력하면 bearerToken이 포함되므로 업무 필드만 선택한다.

#### NO_DATA와 마지막 페이지

**파일:** 같은 함수의 NO_DATA 분기에서 return 직전.

```python
logger.info("[MCP] 아파트 무데이터 | 페이지=%d | NEXT_PAGE=False", page_number)
```

`if result.outcome != "SUCCESS" or not _has_next_apartment_page(result.result):` 분기에서 return 직전에는 결과 상태도 함께 적는다.

```python
logger.info(
    "[SUBAGENT] 아파트 후속 조회 없음 | 페이지=%d | 결과=%s | NEXT_PAGE=False",
    page_number,
    result.outcome,
)
```

이 분기는 오류에도 진입할 수 있으므로 항상 “마지막 페이지 성공”으로 기록하지 않는다.

#### 답변 뒤 NEXT_PAGE 예약

**파일:** 같은 함수 마지막 `result.post_answer_action = {...}` 대입 이후 `return result` 직전.

```python
logger.info(
    "[SUBAGENT] 아파트 후속 action 준비 | 현재페이지=%d | action=NEXT_PAGE | 키1있음=%s | 키2있음=%s",
    page_number,
    bool(next_keys["nextEtxtKeyCn"]),
    bool(next_keys["no2NextKeyCn"]),
)
```

action을 준비한 시점이며 사용자에게 이미 전송했다는 의미는 아니다. 실제 저장·전송은 graph와 API 후속 처리다. yes/no를 받고 재개하는 경우 기존 graph의 입력 검증 결과도 함께 확인한다.

#### 아파트 표·문장 정제

**파일:** rp.py, `apartment_rp_list_output()`에서 `page_number = apartment_page_number(context.parameters)` 다음, 마지막 ScenarioMcpOutput return 직전.

```python
logger.info(
    "[ANSWER] 아파트 출력 구성 | 페이지=%d | 문장길이=%d | 출력요소수=%d",
    page_number,
    len(output.answer.text) if output.answer is not None else 0,
    len(output.answer.renderables) if output.answer is not None else 0,
)
```

이 길이는 페이지 접두 문장을 붙이기 전 output 문장의 길이다. 로컬 반환 구조 기준 예시이며 원본이 표를 output.renderables에 따로 담는다면 그 구조에 맞춰 개수를 확인한다. 답변 LLM 토큰이 없는 것은 이 함수가 Python에서 문장·표를 구성하기 때문이다.

### 아파트 경로별 예상 흐름

| 요청 상태 | 확인할 흐름 |
|---|---|
| 주소·구분이 모두 유효 | 검증 → 페이지 조회 → 출력 구성 → 출력 판정 |
| 주소구분만 없음 | 검증 → 주소구분 선택 요청 → action 저장·전송 → 재개 |
| 일반 아파트명만 있음 | 검증 → 주소 재입력 → 일반 채팅 주소 질문 → 재분류·상태 결합 |
| 다음 페이지 있음 | 페이지 출력 후 NEXT_PAGE action, yes면 후속 키 조회 |
| 다음 페이지 no | 취소/완료 처리, 새 페이지 조회 없음 |
| 실제 무데이터 | 페이지 반환 NO_DATA → 무데이터 문장, NEXT_PAGE 없음 |

## 부록 A. 현재 manifest와 Python 연결 대조표

아래 목록은 현재 활성 manifest와 고정답변/handler registry를 대조한 것이다. 고정답변이 등록되면 handler 존재 여부와 무관하게 고정 경로를 우선한다. parameter 목록은 선언값이며 runtime이 추가하는 식별자·action 값과 구분한다.

| scenario / detail | 이름 | 선언 parameter | 실제 우선 경로 |
|---|---|---|---|
| RP_DOCUMENTS / APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE | 아파트 관리비 자동납부 기준 및 절차 안내 | rag_query, keywords | rp_document_search → rp_document_rag_output |
| RP_DOCUMENTS / CITY_GAS_AUTOPAY_GUIDE | 도시가스 요금 자동납부 기준 및 절차 안내 | rag_query, keywords | rp_document_search → rp_document_rag_output |
| RP_DOCUMENTS / SOCIAL_INSURANCE_AUTOPAY_GUIDE | 4대 사회보험 자동납부 기준 및 절차 안내 | rag_query, keywords | rp_document_search → rp_document_rag_output |
| RP_DOCUMENTS / ELECTRICITY_TV_FEE_AUTOPAY_GUIDE | 전기요금 및 TV수신료 자동납부 기준 및 절차 안내 | rag_query, keywords | rp_document_search → rp_document_rag_output |
| RP_DOCUMENTS / SAMSUNG_POSTPAID_HIPASS_CARD_GUIDE | 삼성 후불하이패스 카드 기준 및 절차 안내 | rag_query, keywords | rp_document_search → rp_document_rag_output |
| RP_DOCUMENTS / PAYMENT_NOTIFICATION_SERVICE_GUIDE | 바로알림 및 휴대폰 알림서비스 기준 및 절차 안내 | rag_query, keywords | rp_document_search → rp_document_rag_output |
| RP_DOCUMENTS / PAYMENT_DATE_CREDIT_PERIOD_GUIDE | 결제일별 카드 여신기간 안내 | rag_query, keywords | rp_document_search → rp_document_rag_output |
| APARTMENT_MANAGEMENT_FEE_RP_ELIGIBILITY / APARTMENT_RP_LIST | 아파트 관리비 자동납부 연결 가능 단지 목록 조회 | address, address_kind | apartment_rp_list → apartment_rp_list_output |
| RP_FIXED_GUIDANCE / RP_TELECOM_AUTOPAY_GUIDANCE | 통신요금 자동납부 신청 경로 안내 | 없음 | 고정답변 (MCP 생략) |
| RP_FIXED_GUIDANCE / RP_APPLICATION_CANCEL_GUIDANCE | 고객 RP 접수 취소 안내 | 없음 | 고정답변 (MCP 생략) |
| RP_FIXED_GUIDANCE / RP_CUSTOMER_PAYMENT_GUIDANCE | 고객 자동납부 내역 확인 제한 | 없음 | 고정답변 (MCP 생략) |
| RP_FIXED_GUIDANCE / RP_POST_ISSUANCE_APPLICATION_GUIDANCE | RP 사후 신청 안내 | 없음 | 고정답변 (MCP 생략) |

## 부록. 함수 탐색 지도

줄번호는 2026-11-19 작업본 기준의 탐색 보조값이다. 이후 변경 시 함수명을 검색하여 확인한다.

| 파일 | 함수 | 시작 줄 | 책임 |
|---|---|---:|---|
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `rp_document_search` | 162 | RP 1차/2차 MCP payload를 이 함수에서 직접 구성해 호출한다. |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `rp_second_search_decision` | 258 | RP RAG 1차 결과 전체 길이로 2차 조회 여부를 직접 결정한다. |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `rp_document_rag_output` | 291 | 한 요청의 모든 RP 문서 결과를 합쳐 최종 LLM을 한 번 호출한다. |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `preprocess_rp_documents` | 393 | RP Databricks MCP 결과를 RP 전용 RAG 문서 구조로 변환한다. |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `normalize_apartment_search_address` | 75 | LLM이 일반 업무명을 주소로 추출해도 MCP 검색값으로 사용하지 않는다. |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `parse_apartment_address_type` | 92 | 프론트의 old/new를 MCP와 내부 HITL에서 사용하는 1/2로 변환한다. |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `apartment_rp_list` | 606 | 본문의 호출·분기 계약 참고 |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `_apartment_page_value` | 723 | MCP 응답 전체에서 직접 key 또는 data(objId/objVal)를 찾는다. |
| [app/mcp/scenarios/rp.py](../../app/mcp/scenarios/rp.py) | `apartment_rp_list_output` | 845 | 본문의 호출·분기 계약 참고 |
| [app/streaming.py](../../app/streaming.py) | `build_action_event` | 201 | 하나의 action 객체를 반환한다. 복수 입력칸만 inputs 배열로 유지한다. |

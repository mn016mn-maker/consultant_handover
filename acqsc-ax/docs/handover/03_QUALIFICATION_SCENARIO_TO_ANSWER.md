# 03. 자격기준 분류·만나이·문서 검색·답변 인수인계

기준일: 2026-11-19. 로컬 실행 코드와 프롬프트를 대조한 설명이다. 운영 문서번호·모델 응답·외부 MCP 실호출은 별도 검증 대상이다. 공통 입구는 [01](01_MASTER_AGENT_REQUEST_TO_SUBAGENT.md), 장애 진단은 [05](05_ERROR_WARNING_CRITICAL_LOGGING.md)를 참고한다.

## 목차

- [1. 먼저 이해할 구조](#1-먼저-이해할-구조)
- [2. 파일별 수정 책임](#2-파일별-수정-책임)
- [3. 네 가지 detail과 우선순위](#3-네-가지-detail과-우선순위)
- [4. 출생 표현 파싱의 실제 범위](#4-출생-표현-파싱의-실제-범위)
- [5. 만 나이 공식](#5-만-나이-공식)
- [6. 검색용 birth category 계산](#6-검색용-birth-category-계산)
- [7. LLM 검색어와 Python 후처리의 연결](#7-llm-검색어와-python-후처리의-연결)
- [8. 날짜와 action 경로](#8-날짜와-action-경로)
- [9. 문서 검색 인자](#9-문서-검색-인자)
- [10. 2차 검색](#10-2차-검색)
- [11. 정제와 score 필터](#11-정제와-score-필터)
- [12. answerability 단계에도 날짜를 전달한다](#12-answerability-단계에도-날짜를-전달한다)
- [13. 최종 답변 구성과 정확한 나이 주입](#13-최종-답변-구성과-정확한-나이-주입)
- [14. 생일을 되묻는 조건](#14-생일을-되묻는-조건)
- [15. 실패와 사용자 노출](#15-실패와-사용자-노출)
- [16. 진단 순서](#16-진단-순서)
- [17. 회귀 검증표](#17-회귀-검증표)
- [18. 단계별 입력·출력 추적 예시](#18-단계별-입력출력-추적-예시)
- [19. 사용량 로그를 볼 때](#19-사용량-로그를-볼-때)
- [상세 로그 삽입 가이드 — 기존 설명 복원 및 현행화](#상세-로그-삽입-가이드--기존-설명-복원-및-현행화)
  - [단계별 logger 삽입 가이드](#단계별-logger-삽입-가이드)
  - [정상·분기 로그를 읽는 순서](#정상분기-로그를-읽는-순서)
- [만나이 전용 로그 — 파싱부터 최종 답변까지](#만나이-전용-로그--파싱부터-최종-답변까지)
  - [Q1. 서버 생일 분류가 호출됐는지 확인](#q1-서버-생일-분류가-호출됐는지-확인)
  - [Q2. 검색 유형 계산을 확인](#q2-검색-유형-계산을-확인)
  - [Q3. 모델 입력에 실제 검색 유형을 전달했는지 확인](#q3-모델-입력에-실제-검색-유형을-전달했는지-확인)
  - [Q4. NEW/MINOR 후처리 전후를 확인](#q4-newminor-후처리-전후를-확인)
  - [Q5. 검색어와 detail이 함께 바뀌었는지 확인](#q5-검색어와-detail이-함께-바뀌었는지-확인)
  - [Q6. 최종 서버 만 나이가 들어갔는지 확인](#q6-최종-서버-만-나이가-들어갔는지-확인)
  - [Q7. 최종 생성의 토큰·시간 로그를 넣는 정확한 범위](#q7-최종-생성의-토큰시간-로그를-넣는-정확한-범위)
  - [Q8. 사례별 예상 로그 조합](#q8-사례별-예상-로그-조합)
- [부록 A. 현재 manifest와 Python 연결 대조표](#부록-a-현재-manifest와-python-연결-대조표)
- [부록. 함수 탐색 지도](#부록-함수-탐색-지도)

## 1. 먼저 이해할 구조

자격기준은 문서 기반 업무다. Python이 나이를 계산하고 검색 분류를 보정하지만 카드 발급 승인 자체를 판정하는 엔진은 아니다. 문서의 자격 조건과 사용자가 제공한 조건을 바탕으로 LLM이 안내한다. 나이가 맞다는 사실만으로 소득·서류·다른 발급 조건까지 충족했다고 답하면 안 된다.

```text
마스터 보정 질문
→ ScenarioSubagent.classify(today=한국 날짜)
→ 출생 정보 추출 / 일반 개인회원 검색 유형 계산
→ LLM detail·rag_query·keywords 생성
→ NEW/MINOR detail 및 member_category 후처리
→ qualification_document_search
→ graph의 전체 1차 결과 길이 판정 / 필요하면 SECOND
→ 문서 스키마 정제 / detail별 점수 필터
→ 문서 없음 고정답변 또는 answerability
→ 날짜·이력·정제 문서·서버 만 나이를 넣은 최종 LLM
→ 문장 단위 OUTPUT 검사 / SSE
```

## 2. 파일별 수정 책임

| 코드 | 역할 |
|---|---|
| [query_period.py](../../app/query_period.py) | extract_birth_parts, full_age: 출생 표현 파싱과 날짜 계산 |
| [subagents/router.py](../../app/subagents/router.py) | _qualification_birth_category, ScenarioSubagent.classify: 검색 유형·LLM 입력·detail 후처리 |
| [자격기준 system](../../prompts/subagents/qualification/v1/system.md) | 회원 유형, 연령 관련 분류, 검색어 생성 원칙 |
| [자격기준 manifest](../../prompts/subagents/qualification/v1/manifest.yaml) | detail과 파라미터 구조 |
| [qualification.py](../../app/mcp/scenarios/qualification.py) | 검색 인자·필터·answerability 입력·답변 날짜 보강 |
| [answerability.py](../../app/answerability.py) | 구조화 answerable 판정 |
| [answers.py](../../app/answers.py) | 공통 system과 detail별 답변 지침 결합 |
| [답변 지침 디렉터리](../../prompts/answer-generation/v1/rag/qualification) | 신규/미성년/외국인/가족별 설명 지침 |
| [fixed_responses.py](../../app/subagents/fixed_responses.py) | NO_DOCUMENTS, NOT_ANSWERABLE 문구 |

별도 qualification_age.py는 없다. 현재 날짜 관련 공통 계산은 query_period.py에 있다. 마스터 refinement에서 문맥을 복원하는 것, 서브에이전트에서 검색 유형을 정하는 것, 최종 답변에서 정확한 나이를 설명하는 것을 서로 혼동하지 않는다.

## 3. 네 가지 detail과 우선순위

| detail | member category 의미 | 검색/답변 연결 |
|---|---|---|
| NEW_MEMBER_QUALIFICATION | 일반 신규 기준 또는 생일 미확정 시 일반 검색 | qualification_document_search / qualification_rag_output |
| MINOR_QUALIFICATION | 미성년 기준 | 동일 |
| FOREIGNER_QUALIFICATION | 외국인 기준 | 동일 |
| FAMILY_CARD_ISSUANCE_QUALIFICATION | 가족카드 기준 | 동일 |

외국인·가족카드는 나이가 있어도 해당 업무 유형을 우선한다는 지침이 있다. Python 후처리도 기존 선택이 NEW_MEMBER_QUALIFICATION 또는 MINOR_QUALIFICATION일 때만 교체한다. 외국인/가족 detail을 강제로 NEW/MINOR로 바꾸지 않는다. 다만 LLM이 외국인/가족 문맥 자체를 놓쳤다면 이 후처리가 이를 자동 복원해 주지는 않는다.

출생 정보가 없으면 birth_category=None이다. 이때 학생·초등학생·미성년 명시 같은 자연어 분류는 LLM 지침에 맡긴다. 출생 정보를 못 찾았다는 이유로 모든 학생 질문을 Python에서 NEW_MEMBER로 강제하지 않는다.

## 4. 출생 표현 파싱의 실제 범위

`extract_birth_parts(query)`는 정규식으로 다음 형태를 찾는다.

```text
2006년생
2006년 11월생
2006 년 11 월 15 일생
06년 11월 생
```

연도는 4자리 또는 2자리다. 두 자리면 무조건 2000을 더한다. `06년`은 2006년, `91년`은 2091년이다. 세기 추론이나 현재 나이에 맞춘 1900년대 자동 선택을 하지 않는다. 1991년은 4자리 입력해야 그 의미가 보존된다.

이 함수가 직접 인식하는 접미사는 `생`이다. ISO 날짜만 입력한 `2006-11-15`, `2006년 11월 15일 출생`, 나이만 말한 `만 19세`가 모두 자동으로 같은 파서에 잡힌다고 가정하지 않는다. 앞단 refinement가 표현을 바꾸었는지도 함께 확인한다.

일치한 tuple을 set으로 모아 서로 다른 출생 정보가 정확히 한 개일 때만 반환한다. 동일 출생 표현의 반복은 하나지만 서로 다른 두 생년월일 비교는 None이다. 값은 `(year, month 또는 None, day 또는 None)`이다. 정규식 일치와 실제 달력 날짜 유효성 검사는 별개다.

## 5. 만 나이 공식

```python
birthday_pending = (reference_date.month, reference_date.day) < (birth_date.month, birth_date.day)
age = reference_date.year - birth_date.year - int(birthday_pending)
```

생일 전이면 연도 차에서 1을 빼고, 생일 당일과 이후면 빼지 않는다. 한국식 세는나이나 단순 연나이가 아니다. 한국 날짜는 호출자가 전달한다. `full_age` 자체는 timezone을 읽거나 미래 출생일을 거부하지 않는 순수 계산 함수다.

검산용 고정 기준일은 아래 표에서만 2026-11-18이다. 운영 코드의 오늘을 이 날짜로 고정하는 지침이 아니다.

| 출생일 | 기준일 | full_age |
|---|---|---:|
| 2006-11-11 | 2026-11-18 | 20 |
| 2007-11-18 | 2026-11-18 | 19 |
| 2007-11-19 | 2026-11-18 | 18 |
| 1991-08-08 | 2026-11-18 | 35 |

윤년 출생도 tuple 비교 공식을 사용한다. 2월 29일 출생의 비윤년 법적 생일 간주 규정을 별도로 구현한 코드는 아니다. 법적 기준 변경이 필요하면 업무 확정 후 별도 검증해야 한다.

## 6. 검색용 birth category 계산

`_qualification_birth_category(query, today)`는 파싱된 정보로 가능한 가장 이른 생일을 만든다. 월이 없으면 1월, 일이 없으면 1일이다. 따라서 생일 일부가 없을 때 계산되는 것은 가능한 최대 만 나이다.

```text
출생 표현 없음/서로 다른 여러 표현 → None (LLM 분류 유지)
달력 날짜 생성 실패 → NEW_MEMBER
가장 이른 생일이 오늘 이하이고 최대 만 나이 < 19 → MINOR
그 외 → NEW_MEMBER
```

이는 검색 분기를 안정화하기 위한 구현이다. NEW_MEMBER가 성년 확정이라는 뜻은 아니다. 잘못된 날짜나 미래 출생도 현재 함수에서는 NEW_MEMBER로 돌아간다. 이런 입력을 실제 발급 가능으로 안내해서는 안 된다.

기준일 2026-11-18의 예:

| 입력 | 검색용 계산 | 결과 | 답변 시 주의 |
|---|---|---|---|
| 2006년 11월생 | 11월 1일 기준 최대 20 | NEW_MEMBER | 정확한 나이는 일자에 따라 19/20, 일자 확인 필요 |
| 2007년 11월생 | 11월 1일 기준 최대 19 | NEW_MEMBER | 실제 18/19 경계, 성년 확정 금지 |
| 2007년 12월생 | 12월 1일 기준 최대 18 | MINOR | 현재 월보다 뒤여서 일자와 무관하게 18 |
| 2008년생 | 1월 1일 기준 최대 18 | MINOR | 17/18 가능, 정확한 나이 문의라면 월·일 확인 |
| 2007년 11월 19일생 | 정확한 날짜 기준 18 | MINOR | 기준일 다음 날 생일 |
| 2027년생 | 가장 이른 날짜도 미래 | NEW_MEMBER | 미래 입력은 오류/확인 대상, 성년 의미 아님 |

19세 임계값은 검색 분기 코드에 들어 있다. 실제 카드의 업무상 연령 조건은 검색 문서로 확인한다. 제도 기준을 바꾸려면 Python 임계값뿐 아니라 분류·answerability·답변 지침을 함께 점검한다.

## 7. LLM 검색어와 Python 후처리의 연결

birth_category는 LLM 호출 전에 계산되어 qualification_age_context에 들어간다. 일반 개인회원 검색 유형을 따르고 같은 유형으로 rag_query·keywords를 만들며 원문의 출생 정보를 보존하라는 지침을 제공한다.

LLM 원선택 후에는 NEW/MINOR detail과 member_category를 계산값으로 보정한다. 이 후처리가 rag_query와 keywords 문자열까지 다시 작성하는 것은 아니다. 따라서 최종 detail이 NEW인데 keywords에 미성년자가 남았다면 다음을 비교한다.

1. 실제 query에서 파서가 출생 정보를 찾았는가.
2. qualification_age_context가 모델 입력에 포함됐는가.
3. LLM 원선택은 무엇이었는가.
4. 후처리 뒤 detail·member_category는 무엇인가.
5. MCP에 들어간 rag_query·keywords는 무엇인가.

분류 결과만 맞고 검색어가 틀리면 잘못된 문서를 검색할 수 있다. 문서 필터와 검색어를 함께 점검한다.

## 8. 날짜와 action 경로

ScenarioSubagent.classify의 reference_date는 명시된 today 또는 `datetime.now(ZoneInfo("Asia/Seoul")).date()`다. 자격기준 최종 output도 한국 오늘 날짜를 구해 answerability와 최종 스트림에 사용한다. 일반 조회 handler의 date.today와 동일한 방식이라고 혼동하지 않는다.

action 재개는 저장된 detail/parameters에서 후속 노드로 들어갈 수 있다. 모든 action이 classify를 다시 호출하는 것은 아니므로 birth category 함수 로그가 없는 경우 entry_stage와 HITL 유형부터 확인한다. 최종 자격기준 RAG 답변까지 도달하면 그 단계에서도 현재 한국 날짜를 새로 구한다.

정확한 날짜로 하루 경계 테스트를 할 때는 router의 today 주입 테스트와 최종 RAG의 시간 mocking을 분리한다. 두 단계가 자정을 사이에 두고 실행될 수 있다는 점도 인지한다.

## 9. 문서 검색 인자

`rag_query`가 있으면 사용하고 없으면 context.refined_query를 쓴다. keywords는 helper로 목록 정규화하며 비었을 때 query를 fallback으로 사용한다. 사용자가 검색어를 별도 action으로 입력하는 구조는 아니다.

문서번호 우선순위는 실제 코드 기준으로 다음과 같다.

1. QUALIFICATION_DOCUMENT_NUMBER_BY_DETAIL_CODE의 detail 매핑
2. subagent.parameters.document_number
3. request_context.document_number
4. detail_code 문자열 fallback

현재 매핑 dict는 비어 있다. detail fallback이 운영 blsm_doc_id로 유효하다는 뜻이 아니다. filter는 blsm_doc_id 배열을 가진 JSON 문자열로 구성한다.

| 항목 | 현재 로컬 값 |
|---|---|
| tool | databricks_hybrid_search |
| query_type | HYBRID |
| index_name | qualification_documents |
| 1차 | output_type=summary, num_results=5 |
| 2차 | output_type=full, num_results=30 |
| 재검색 길이 기준 | 12,000자 초과 |

columns는 document_id/title/content/source_uri/updated_at이다. 반환 score가 필터에 필요하므로 MCP가 score를 어떤 형태로 제공하는지 확인해야 한다. 테스트용 output_type과 index를 운영 확정값으로 오해하지 않는다.

## 10. 2차 검색

`qualification_second_search_decision`과 graph의 `_apply_rag_batch_second_search`가 담당한다. 모든 대상 1차 결과가 성공이고 아직 SECOND가 아니며 전체 문서 content 합계가 임계값을 초과할 때 진행한다. 검색 결과 부족이나 answerability=false 때문에 자동 재검색하는 구조가 아니다.

SECOND 문맥으로 같은 검색 handler를 다시 호출하고 최종 terminal을 2차 결과로 교체한다. 원장은 중간 호출 확인용으로 남는다. 1·2차 문서를 무조건 합치거나 2차 실패 시 1차를 자동 fallback으로 쓰는 것으로 가정하지 않는다.

## 11. 정제와 score 필터

structuredContent는 object, data는 list, 각 문서는 object여야 한다. 스키마가 다르면 ValueError가 발생한다. content가 비어 있으면 제외한다. document_id가 없으면 MCP request_id와 순번으로 생성한다. title 기본값과 source=tool_name, metadata의 detail·MCP ID·source_uri·updated_at·score·검색 인자를 구성한다.

| detail | 점수 임계값 |
|---|---:|
| NEW_MEMBER_QUALIFICATION | 0.60 |
| MINOR_QUALIFICATION | 0.62 |
| FOREIGNER_QUALIFICATION | 0.62 |
| FAMILY_CARD_ISSUANCE_QUALIFICATION | 0.60 |

score는 bool이 아닌 int/float여야 한다. 문자열 `"0.8"`은 통과하지 않는다. score 누락도 제외된다. 문서가 있었는데 최종 근거가 없으면 raw data 수와 필터 통과 수를 구분한다. 모두 제외되면 NO_DOCUMENTS 고정답변이며 최종 생성 LLM을 호출하지 않는다.

## 12. answerability 단계에도 날짜를 전달한다

QUALIFICATION_ANSWERABILITY_CHECK_ENABLED는 현재 True다. query에 통합 질문과 한국 오늘 날짜, 문서의 연령 기준을 설명하거나 계산해 적용할 수 있으면 답변 가능하다는 지침, 같은 에이전트의 이력을 붙인다. 문서 작성·수정일을 오늘 날짜로 사용하지 말라고 명시한다.

이 단계는 단순히 사용자 생일이 문서에 그대로 있는지를 검사하는 것이 아니다. 문서의 기준과 사용자 정보로 안내할 근거가 있는지 판정한다. answerable=false면 NOT_ANSWERABLE 고정답변을 반환한다. LLM 예외를 false로 숨기는 구현은 아니며 오류는 상위로 전달된다.

토큰 없는 테스트 구성의 AssumeAnswerableService는 True를 반환한다. 이것으로 실제 모델의 연령 질문 통과를 검증했다고 보고하면 안 된다.

## 13. 최종 답변 구성과 정확한 나이 주입

`AnswerPromptBundle.system_for`가 공통 답변 system과 detail 지침을 합친다. `_stream_qualification_answer`가 그 앞에 현재 한국 날짜 필수 지침을 넣고 뒤에 자격기준 후속 질문·연령 계산 지침을 추가한다.

human에는 한국 오늘 날짜, master_query, request_user, detail별 rag_query/keywords, 같은 에이전트 이력, 점수 통과 문서가 들어간다. master_query에서 하나의 유효한 완전 생년월일을 찾고 미래가 아니면 Python full_age 결과도 주입한다. 모델은 제공된 계산값을 다시 계산하지 않고 사용하도록 지시받는다.

월·일이 빠졌거나 날짜가 유효하지 않거나 서로 다른 여러 생년월일이면 이 정확한 서버 계산 문장은 생성되지 않는다. 앞단 검색 유형 계산과 최종 정확한 나이 주입은 조건이 다르다.

여러 detail의 문서는 모아 최종 답변 LLM을 한 번 스트리밍한다. 각 detail마다 최종 생성 LLM을 별도로 호출하는 실적 데이터 답변과 다르다. 문서 필터/answerability는 그 전에 완료된다.

## 14. 생일을 되묻는 조건

현재 Python이 생일 입력 action을 강제 생성하는 것은 아니다. 최종 답변 system 지침으로 자연어 확인 질문을 생성한다.

- 현재 질문에 나이·출생 정보·연령 조건이 있거나 같은 대상의 나이 확인 대화를 직접 이어갈 때만 확인 질문을 한다.
- 일반 신청 방법·필요 서류 질문은 문서 기준으로 답하며 과거 이력에 생일이 있다는 이유만으로 묻지 않는다.
- 빠진 월·일에 따라 정확한 만 나이가 달라지면 가능한 나이가 모두 성년이어도, 모두 미성년이어도 빠진 부분을 묻는다.
- 월까지 알면 일자만 묻는다. 이미 받은 연도·월을 다시 요구하지 않는다.
- 18/19세 경계에서 NEW_MEMBER 검색 결과를 성년 확정으로 표현하지 않는다.
- 사용자가 특정 기준일을 명시하면 그 질문의 계산 시점을 구분한다. 현재 서버 계산 문장은 오늘 기준이므로 과거/미래 질문 검증도 별도로 필요하다.

예를 들어 2026-11-18에 2006년 11월생은 19/20세 범위다. 성년 범위라도 정확한 나이 설명에는 일자 확인이 필요하다는 현재 지침이다. 이 확인의 실행은 LLM에 의존하므로 프롬프트만으로 매번 보장되는 것은 아니다.

## 15. 실패와 사용자 노출

LLM이 None이면 RuntimeError를 발생시킨다. 스트림이 공백만 반환하거나 텍스트가 없으면 빈 응답 오류를 발생시킨다. 테스트 RAG 문구를 정상 사용자 답변으로 반환하는 fallback은 없다.

NO_DOCUMENTS와 NOT_ANSWERABLE은 fixed_responses.py에서 관리한다. 기술 오류는 공통 오류 처리로 이어진다. 문서 없음, 근거 부족, LLM 연결 실패를 같은 원인으로 묶지 않는다. 최종 stream에서 이미 보낸 문장은 뒤늦은 예외로 회수할 수 없다.

## 16. 진단 순서

| 증상 | 확인 순서 |
|---|---|
| 2006년생이 미성년 검색 | master_query → extract_birth_parts → 한국 today → birth_category → 원선택/후처리 → keywords |
| 생일 로그가 없음 | action 재개 여부 → 분류 호출 여부 → 현재 agent → 파서 일치 여부 |
| 2024년 기준 답변 | 최종 human/system 날짜 → 실제 활성 프롬프트 → 문서 updated_at·이력 날짜 혼동 |
| 정확한 나이 1세 차이 | 완전 생일 파싱 → 서버 계산 문장 존재 → 모델이 제공값을 재계산했는지 |
| 생일을 안 물음 | 실제 나이가 월·일에 따라 달라지는지 → 최종 생성까지 도달했는지 → LLM 지침 준수 |
| 무조건 나이를 물음 | 현재 질문과 이력 대상의 관계 → 답변 system과 detail 지침 충돌 |
| 문서 검색이 없었음 | master 예외·HITL·고정응답·MCP 오류 분기 |
| 문서가 있는데 무데이터 | content·score 자료형·임계값·2차 결과 교체 |

## 17. 회귀 검증표

아래는 실행해야 할 인수 테스트이며 이 문서 작성 중 실모델에서 통과했다고 주장하는 목록이 아니다.

1. 생일 전날/당일/다음날에서 full_age와 검색 유형을 확인한다.
2. 연도만/연월만/완전 생일/공백 포함/두 자리 연도를 비교한다.
3. 잘못된 2월 30일·미래 출생·서로 다른 두 생일 비교를 확인한다.
4. 초등학생처럼 명시 단어만 있는 질문은 LLM 분류 경로를 확인한다.
5. 외국인 미성년·가족카드 생일 질문에서 detail 우선순위를 확인한다.
6. 18/19 경계의 연월생과 모두 성년이지만 정확한 나이가 다른 연월생을 확인한다.
7. 일반 서류 질문에서 불필요하게 나이를 요구하지 않는지 확인한다.
8. 이력의 다른 사람 생일과 현재 질문을 합치지 않는지 확인한다.
9. score 누락·문자열 score·문서 없음·answerability false·LLM None/빈 응답을 구분한다.
10. 신규 질문과 action 재개를 나누어 날짜 전달을 확인한다.

관련 테스트 시작점은 test_qualification_flat_schema.py, test_refinement_and_unsupported.py, test_rag_stream_guardrail_policy.py와 자격기준 handler를 호출하는 테스트다. 실모델 평가에는 별도 자격증명과 통제된 테스트 데이터가 필요하다.

## 18. 단계별 입력·출력 추적 예시

고정 기준일 2026-11-18에 `2007년 11월생은 카드 발급 가능한가요?`가 들어온 사례다.

| 단계 | 확인할 값 | 해석 |
|---|---|---|
| refinement | 출생연월과 발급 질문 유지 | 과거 다른 사람의 생일과 합치지 않음 |
| extract_birth_parts | (2007, 11, None) | 일자 미확정 |
| birth category | NEW_MEMBER | 가장 이른 11월 1일 기준 최대 19세 |
| LLM 입력 | 오늘 날짜와 일반 검색 유형 | 신규 기준 rag_query/keywords 생성 유도 |
| 후처리 | NEW_MEMBER_QUALIFICATION | 성년 확정값이 아님 |
| 검색 | 신규 문서번호 필터와 원문 출생 정보 | 실제 운영 문서 매핑 필요 |
| answerability | 문서 연령 기준 + 현재 날짜 + 관련 이력 | 사용자 생일이 문서에 없어도 적용 가능 여부 판정 |
| 최종 서버 나이 문장 | 생성하지 않음 | 완전 생일이 아니기 때문 |
| 최종 답변 | 문서 조건 안내 + 일자 확인 | 18/19세 중 확정할 수 없음 |

사용자가 다음에 `20일이요`라고 답하면 refinement가 같은 대상의 2007년 11월 20일과 발급 질문을 복원해야 한다. 이때 파싱 가능한 완전 출생 표현이 생성되었는지 확인한다. 검색 분기는 MINOR가 되고 최종 서버 만 나이 문장은 18세가 된다. 실제 기준일이 바뀌면 결과도 바뀐다.

## 19. 사용량 로그를 볼 때

최종 답변의 collect_llm_usage 삽입 예시는 [05의 사용량 설명](05_ERROR_WARNING_CRITICAL_LOGGING.md)에 있다. 실제 코드에는 이 문서 작업으로 삽입하지 않았다. answerability와 최종 생성은 서로 다른 호출이며 문서 검색 MCP는 LLM token 집계 대상이 아니다.

프롬프트가 길어졌다고 바로 나이 공식을 바꾸지 않는다. 첫 번째로 서버 계산 문장이 들어갔는지, 두 번째로 실제 모델이 그 값을 따랐는지, 세 번째로 업무 문서 판정일을 현재 나이와 혼동했는지를 확인한다.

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
if result.agent_code == "QUALIFICATION":
    logger.info(
        "[SUBAGENT] 세부시나리오 확정 | 에이전트=%s | 세부코드=%s",
        result.agent_code,
        [item.detail_scenario_code for item in result.matches],
    )
```

**파일:** graph.py, `_call_mcp()`에서 function_handler의 None 검사 이후, run_scenario_handler 호출 전.

```python
if single.agent_code == "QUALIFICATION":
    logger.info(
        "[MCP] 실행 연결 | 세부시나리오=%s | handler=%s",
        single.detail_scenario_code,
        function_handler.code,
    )
```

#### 검색 요청·반환 시간

**파일:** qualification.py, `qualification_document_search()`의 마지막 `return await context.call(...)`을 아래로 교체하는 예시. 원본의 도구명은 원본 계약대로 유지한다. arguments와 step_code 구성이 모두 끝난 위치다.

```python
logger.info(
    "[MCP] 문서 검색 시작 | 에이전트=QUALIFICATION | 세부시나리오=%s | "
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
    "[MCP] 문서 검색 반환 | 에이전트=QUALIFICATION | 세부시나리오=%s | "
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
if subagent.agent_code == "QUALIFICATION":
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
if subagent.agent_code == "QUALIFICATION":
    logger.info(
        "[MCP] 2차 결과 선택 | 세부시나리오=%s | 결과=%s | 본문글자수=%d",
        match.detail_scenario_code,
        second_result.outcome,
        character_counter(second_result),
    )
```

#### 문서 전처리와 필터 완료

**파일:** qualification.py, `preprocess_qualification_documents()`의 마지막 `return documents` 직전. 실제 외부 행 수와 content 있는 문서 수를 비교한다.

```python
logger.info(
    "[ANSWER] 문서 전처리 | 에이전트=QUALIFICATION | 세부시나리오=%s | 원본행수=%d | 유효문서수=%d",
    detail_scenario_code,
    len(rows),
    len(documents),
)
```

**파일:** 같은 파일, `_filter_qualification_documents()`의 마지막 `return selected` 직전.

```python
logger.info(
    "[ANSWER] 검색 점수 필터 | 에이전트=QUALIFICATION | 임계값=%.3f | 입력문서수=%d | 통과문서수=%d",
    threshold,
    len(documents),
    len(selected),
)
```

이 두 함수의 기존 완료 로그를 교체하면 된다. 문서별 제외 로그까지 전부 켜면 같은 요청에 로그가 많이 쌓일 수 있으므로 우선 합계로 확인한다.

#### answerability 결과·시간·토큰

**파일:** qualification.py, `qualification_rag_output()`의 기존 활성 플래그 if 안. 기존 `answerable = await context.answerability.is_answerable(...)`만 아래로 교체하고 뒤의 `if not answerable:` 분기는 그대로 둔다. `today`와 `history_text`를 만드는 기존 코드도 유지한다. 아래 query는 현재 코드의 날짜·이력 지침 전체를 보존한 예시다.

```python
# 파일 상단에 추가할 import
from app.observability import collect_llm_usage
```

```python
answerability_started = perf_counter()
with collect_llm_usage() as answerability_usage:
    answerable = await context.answerability.is_answerable(
        query=(
            f"{answer_query}\n\n오늘 날짜(한국 시간): {today.isoformat()}\n"
            "현재 만 나이의 기준일은 제공된 오늘 날짜다. 문서 본문이 해당 자격의 "
            "판정일을 명시한 경우에만 그 날짜를 자격 판정에 적용한다. "
            "문서 작성·수정일, 예시 날짜, 이전 대화의 날짜는 현재 나이 기준일로 쓰지 않는다. "
            "문서의 연령 기준을 안내하거나 생년월일로 계산해 적용할 수 있으면 답변 가능하다. "
            "이전 대화는 같은 대상의 생략된 조건을 확인할 때만 참고한다.\n"
            f"같은 에이전트의 이전 대화 이력:\n{history_text}"
        ),
        documents=documents,
    )
usage = answerability_usage.snapshot()
logger.info(
    "[ANSWER] 답변 가능성 판단 | 에이전트=QUALIFICATION | 문서수=%d | 가능=%s | "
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
logger.info("[ANSWER] RAG 고정답변 | 에이전트=QUALIFICATION | 사유=필터후문서없음")
```

`if not answerable:` 안에서 해당 고정답변 return 직전에는 다음 로그를 둔다.

```python
logger.info("[ANSWER] RAG 고정답변 | 에이전트=QUALIFICATION | 사유=답변가능성false")
```

MCP 자체 NO_DATA는 이 함수에 오기 전에 answers.prepare에서 처리될 수 있다. 그 경우 기존 MCP 무데이터 로그를 확인한다.

#### 통합 답변 스트림 준비

**파일:** 같은 rag_output 함수의 정상 `return ScenarioRagOutput(answer=...` 직전. 답변 LLM 완료라고 이름 붙이지 않는다.

```python
logger.info(
    "[ANSWER] 통합 스트림 준비 | 에이전트=QUALIFICATION | 세부코드=%s | 문서수=%d | 검색차수=%s",
    [item.detail_scenario_code for item in context.items],
    len(documents),
    "SECOND" if second_search_used else "FIRST",
)
```

#### 실제 답변 스트리밍 시작과 완료

**파일:** qualification.py, `_stream_qualification_answer()`에서 실제 `try` 안의 `context.llm is None` 검증을 유지하고, `async for chunk in context.llm.astream(...)` 바로 위. 현재는 테스트 답변 fallback이 없고 LLM 미설정이면 오류다.

```python
stream_started = perf_counter()
logger.info("[ANSWER] 답변 스트리밍 시작 | 에이전트=QUALIFICATION | 문서수=%d", len(documents))
```

기존 try/except 및 yield는 그대로 유지하고, 정상 루프 종료 뒤 기존 스트리밍 완료 logger를 다음으로 교체한다.

```python
logger.info(
    "[ANSWER] 답변 스트리밍 소비 완료 | 에이전트=QUALIFICATION | 세부코드=%s | 소요시간=%.3f초",
    [item.detail_scenario_code for item in context.items],
    perf_counter() - stream_started,
)
```

이 시간에는 yield 이후 소비자의 출력 검사·전송 대기도 포함될 수 있다. 순수 LLM 호출시간으로 표시하지 않는다. LLM의 실제 토큰·호출시간은 기존 observability의 generation 콜백에서 확인한다. 스트림을 만들기만 한 rag_output 함수에 타이머·수집함을 두면 실제 소비 시점과 어긋난다.

마스터용 ContextVar 수집 예시를 async generator 전체의 yield를 가로질러 그대로 감싸는 것은 권하지 않는다. 소비·종료 태스크와 취소 수명을 고려해야 하며, 현재 문서는 그 구조를 변경하지 않는다. 토큰 로그는 요청 추적 식별자로 기존 generation 로그와 연결한다. 정상 스트림을 끝까지 소비하지 않았다면 위 정상 완료 로그가 없어도 된다.

#### API 출력 결과 확인

**파일:** api.py, 답변 출력 루프 이후 기존 `if output_blocked:` 바로 위. token 반복문 안에 넣지 않는다.

```python
if result.classification.agent_code == "QUALIFICATION":
    logger.info("[ANSWER] 출력 판정 | 에이전트=QUALIFICATION | BLOCK=%s", output_blocked)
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

## 만나이 전용 로그 — 파싱부터 최종 답변까지

이 절의 코드는 문서용 삽입 예시다. 출생일 원문을 상시 로그에 남기기보다 파싱 성공·정보 완성도·분류 결과를 먼저 확인한다. 날짜 계산에 사용하는 today는 실제 호출의 기준일이지 문서의 예시 날짜가 아니다.

### Q1. 서버 생일 분류가 호출됐는지 확인

**파일:** app/subagents/router.py, `_qualification_birth_category(query, today)`의 `birth = extract_birth_parts(query)` 바로 다음. 이 로그는 반환 분기보다 앞이므로 파싱 실패에도 남는다.

```python
logger.info(
    "FLOW 자격기준 출생 파싱 | 기준일=%s | 질문길이=%d | 출생정보발견=%s | 월있음=%s | 일있음=%s",
    today.isoformat(), len(query), birth is not None,
    birth is not None and birth[1] is not None,
    birth is not None and birth[2] is not None,
)
```

로그 자체가 없으면 정규식부터 고치지 않는다. 현재 agent가 QUALIFICATION인지, 신규 classify를 호출했는지, action 재개가 분류를 건너뛰었는지 확인한다. 발견=False이면 현재 함수가 받은 query에 파싱 가능한 `년…생` 표현이 있는지 확인한다. 서로 다른 두 생일도 None이므로 “출생 문구 전혀 없음”과 동일하지 않다.

### Q2. 검색 유형 계산을 확인

**같은 함수:** `age = full_age(earliest, today)` 다음의 마지막 return을 아래처럼 바꿔 기록할 수 있다. 값 계산은 원래 식을 유지한다.

```python
category = "MINOR" if earliest <= today and age < 19 else "NEW_MEMBER"
logger.info(
    "FLOW 자격기준 검색 유형 계산 | 기준일=%s | 생일완전=%s | 최대만나이=%d | 미래출생=%s | 검색유형=%s",
    today.isoformat(), month is not None and day is not None,
    age, earliest > today, category,
)
return category
```

월·일이 빠졌을 때 age는 정확한 현재 나이가 아니라 가장 이른 생일 기준 최대 나이다. 로그 필드명을 단순 `만나이`로 적어 확정값처럼 해석하지 않는다. ValueError 분기에는 별도로 `날짜유효=False | 검색유형=NEW_MEMBER`를 남길 수 있다. 예외를 정상 성년으로 설명하지 않는다.

### Q3. 모델 입력에 실제 검색 유형을 전달했는지 확인

**파일:** app/subagents/router.py, `ScenarioSubagent.classify`에서 qualification_inputs 구성 완료 후 `_chain.ainvoke` 전에 넣는다.

```python
if self._bundle.agent_code == "QUALIFICATION":
    logger.info(
        "FLOW 자격기준 분류 입력 | 한국기준일=%s | 검색유형=%s | 나이문맥주입=%s",
        reference_date.isoformat(), birth_category,
        bool(qualification_inputs.get("qualification_age_context")),
    )
```

로그의 기준일과 Q1/Q2가 같아야 한다. 문맥주입=True라도 모델이 지침을 지켰는지는 다음 원선택·후처리·검색어를 비교해야 한다.

### Q4. NEW/MINOR 후처리 전후를 확인

**같은 함수:** `for selected in structured.matches:` 안에서 detail_code/parameters 생성 후 원선택을 보관하고, 나이 후처리 if가 끝난 다음 기록한다. 외국인/가족을 바꾸지 않는 것도 이 위치에서 확인한다.

```python
# detail_code와 parameters를 만든 직후
original_detail_code = detail_code

# 기존 NEW_MEMBER/MINOR 후처리 if 블록은 그대로 유지
# 그 블록 다음, 중복 detail 검사 전에 삽입
if self._bundle.agent_code == "QUALIFICATION":
    logger.info(
        "FLOW 자격기준 나이 후처리 | 원선택=%s | 최종선택=%s | 서버검색유형=%s | member_category=%s",
        original_detail_code, detail_code, birth_category,
        parameters.get("member_category"),
    )
```

이 코드를 한 블록으로 붙여 기존 if를 삭제하지 않는다. 주석으로 표시한 두 삽입 위치 사이에 기존 후처리가 있어야 전후 비교가 된다.

### Q5. 검색어와 detail이 함께 바뀌었는지 확인

**파일:** app/mcp/scenarios/qualification.py, `qualification_document_search`에서 query/keywords/detail_code가 모두 준비된 다음. 질문 본문을 상시 노출하지 않는 기본 로그다.

```python
logger.info(
    "FLOW 자격기준 검색 입력 | detail=%s | member_category=%s | query길이=%d | 키워드수=%d | 차수=%s",
    detail_code, context.subagent.parameters.get("member_category"),
    len(query), len(keywords), context.rag_search_pass,
)
```

실제 keywords 내용이 필요하면 통제된 테스트 요청에서 확인한다. Python detail 보정은 rag_query/keywords를 다시 쓰지 않으므로 detail만 NEW라고 정상 검색을 확정하지 않는다.

### Q6. 최종 서버 만 나이가 들어갔는지 확인

**파일:** qualification.py, `_stream_qualification_answer`의 age_context 계산 완료 뒤 human_prompt 생성 전.

```python
logger.info(
    "FLOW 자격기준 최종 날짜 입력 | 한국기준일=%s | 출생정보발견=%s | 서버정확나이주입=%s | 이력개수=%d",
    today.isoformat(), birth is not None, bool(age_context), len(context.chat_history),
)
```

주입=False는 항상 오류가 아니다. 연월만 주어진 경우·미래 날짜·유효하지 않은 날짜·복수 생일이면 정확한 서버 문장이 없을 수 있다. 문서 검색 유형의 최대 나이와 정확한 답변 나이를 구분한다.

### Q7. 최종 생성의 토큰·시간 로그를 넣는 정확한 범위

기본 진단은 기존 generation callback 로그를 사용한다. 같은 함수에서 수집값을 함께 출력하려면 아래처럼 기존 try 내부의 스트림 소비를 감싼다. `collect_llm_usage`와 `perf_counter` import가 필요하다. 원래 SystemMessage/HumanMessage·공백 검사·except/raise는 유지한다.

```python
if context.llm is None:
    raise RuntimeError("자격기준 답변 생성 LLM이 설정되지 않았습니다.")

stream_started = perf_counter()
has_answer_text = False
chunk_count = 0
text_characters = 0
with collect_llm_usage() as answer_usage:
    async for chunk in context.llm.astream(
        [SystemMessage(content=system_prompt), HumanMessage(content=human_prompt)]
    ):
        chunk_text = _message_content_text(getattr(chunk, "content", ""))
        if chunk_text.strip():
            has_answer_text = True
        if chunk_text:
            chunk_count += 1
            text_characters += len(chunk_text)
            yield chunk_text

usage = answer_usage.snapshot()
logger.info(
    "FLOW 자격기준 최종 생성 소비 완료 | 청크수=%d | 글자수=%d | 입력토큰=%s | 출력토큰=%s | 총토큰=%s | LLM초=%s | 소비초=%.3f",
    chunk_count, text_characters, usage["input_tokens"], usage["output_tokens"],
    usage["total_tokens"], usage["llm_seconds"], perf_counter() - stream_started,
)
if not has_answer_text:
    raise RuntimeError("자격기준 답변 생성 LLM이 빈 응답을 반환했습니다.")
```

이것은 정상 종료 시 집계 예시다. yield를 거치는 ContextVar는 async generator를 생성한 곳이 아니라 소비하는 태스크의 수명에 묶인다. 현재처럼 같은 소비 흐름에서 실행·종료하는지 확인해야 하며, 다른 태스크에서 aclose하거나 중첩 collector를 도입할 때는 그대로 복사하지 않는다. 정상 완료 전 차단/취소에서는 이 완료 로그가 없을 수 있다. 이 경우 기존 callback 오류 로그와 API의 스트림 종료 로그를 사용한다.

`소비초`는 yield 이후 가드레일/전송 대기를 포함할 수 있다. `LLM초`도 callback 시작·종료 측정값이며 네트워크와 소비 방식의 영향을 받는다. 두 값을 더해 요청 총시간으로 계산하지 않는다. answerability 토큰은 별도 Q 단계이고 이 수집 범위에 들어가지 않는다.

### Q8. 사례별 예상 로그 조합

| 상황 | 기대 관찰 | 다음 확인 |
|---|---|---|
| 완전 생일·신규 분류 | 파싱=True, 나이문맥=True, 최종정확나이=True | 제공된 숫자를 답변이 따르는지 |
| 19세 경계 연월생 | 최대나이 19, NEW, 정확나이=False | 답변이 생일 일자를 묻는지 |
| 외국인 생일 질문 | 계산값이 있어도 외국인 detail 유지 | 외국인 문서 필터 |
| 일반 서류 질문 | 파싱=False, 정확나이=False | 불필요한 생일 질문을 만들지 않는지 |
| action 재개 | Q1~Q4가 없을 수 있음 | graph 진입 분기와 최종 Q6 |
| 필터후 문서 없음 | 검색/필터 로그까지, 생성 없음 | score 타입과 문서 매핑 |
| answerability false | 판정 로그 후 고정답변 | 최종 생성 토큰이 없어야 정상 |


## 부록 A. 현재 manifest와 Python 연결 대조표

아래 목록은 현재 활성 manifest와 고정답변/handler registry를 대조한 것이다. 고정답변이 등록되면 handler 존재 여부와 무관하게 고정 경로를 우선한다. parameter 목록은 선언값이며 runtime이 추가하는 식별자·action 값과 구분한다.

| scenario / detail | 이름 | 선언 parameter | 실제 우선 경로 |
|---|---|---|---|
| PERSONAL_MEMBER_QUALIFICATION / NEW_MEMBER_QUALIFICATION | 신규회원 입회 자격기준 | member_category, rag_query, keywords | qualification_document_search → qualification_rag_output |
| PERSONAL_MEMBER_QUALIFICATION / FOREIGNER_QUALIFICATION | 외국인 입회 자격기준 | member_category, rag_query, keywords | qualification_document_search → qualification_rag_output |
| PERSONAL_MEMBER_QUALIFICATION / MINOR_QUALIFICATION | 미성년자 입회 자격기준 | member_category, rag_query, keywords | qualification_document_search → qualification_rag_output |
| FAMILY_CARD_QUALIFICATION / FAMILY_CARD_ISSUANCE_QUALIFICATION | 가족카드 발급 및 자격기준 조회 | rag_query, keywords | qualification_document_search → qualification_rag_output |

## 부록. 함수 탐색 지도

줄번호는 2026-11-19 작업본 기준의 탐색 보조값이다. 이후 변경 시 함수명을 검색하여 확인한다.

| 파일 | 함수 | 시작 줄 | 책임 |
|---|---|---:|---|
| [app/query_period.py](../../app/query_period.py) | `extract_birth_parts` | 8 | 본문의 호출·분기 계약 참고 |
| [app/query_period.py](../../app/query_period.py) | `full_age` | 20 | 본문의 호출·분기 계약 참고 |
| [app/subagents/router.py](../../app/subagents/router.py) | `_qualification_birth_category` | 32 | 두 자리 출생연도는 20xx로 해석하고 가능한 가장 이른 생일로 최대 만 나이를 구한다. |
| [app/subagents/router.py](../../app/subagents/router.py) | `ScenarioSubagent.classify` | 168 | LLM으로 시나리오와 원본 조회 파라미터를 분류한다. |
| [app/mcp/scenarios/qualification.py](../../app/mcp/scenarios/qualification.py) | `qualification_document_search` | 65 | 자격기준 1차/2차 MCP payload를 이 함수에서 직접 구성해 호출한다. |
| [app/mcp/scenarios/qualification.py](../../app/mcp/scenarios/qualification.py) | `qualification_second_search_decision` | 171 | 자격기준 전체 1차 결과를 합산해 2차 조회 여부를 직접 결정한다. |
| [app/mcp/scenarios/qualification.py](../../app/mcp/scenarios/qualification.py) | `qualification_rag_output` | 204 | 모든 자격기준 detail 문서를 합쳐 LLM 답변을 정확히 한 번 만든다. |
| [app/mcp/scenarios/qualification.py](../../app/mcp/scenarios/qualification.py) | `preprocess_qualification_documents` | 321 | 자격기준 MCP ``data`` 행을 RAG 문서 계약으로 변환한다. |
| [app/mcp/scenarios/qualification.py](../../app/mcp/scenarios/qualification.py) | `_filter_qualification_documents` | 388 | 자격기준 검색 점수 정책을 다른 RAG 에이전트와 독립적으로 적용한다. |
| [app/mcp/scenarios/qualification.py](../../app/mcp/scenarios/qualification.py) | `_stream_qualification_answer` | 437 | 자격기준 질문·이력·정제 문서를 LLM에 전달하고 토큰을 그대로 중계한다. |

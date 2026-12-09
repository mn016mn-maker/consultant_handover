# 질문 보정, 업무 분류, 프롬프트 관리

기준: 2026-10-28. 프롬프트의 지시사항과 실제 LLM 응답은 구분한다. 이 문서는 코드·설정 계약을 설명하며 예문별 분류 정확도를 보증하지 않는다.

## 1. 프롬프트를 세 단계로 나누어 이해하기

| 단계 | 로더·호출 코드 | 설정 및 Markdown |
|---|---|---|
| 질문 보정·마스터 분류 | `app/prompt_loader.py`, `app/classifier.py` | `prompts/intent-classification/active.yaml` 및 선택 버전 |
| detail·parameter 분류 | `app/subagents/prompt_loader.py`, `app/subagents/router.py` | `prompts/subagents/registry.yaml`, 각 업무 `active.yaml`, `v1/manifest.yaml` |
| 최종 답변·answerability | `app/answers.py`, `app/answerability.py`, 시나리오 파일 | `prompts/answer-generation/active.yaml`, `v1/manifest.yaml`, `rag/` |

마스터의 `agents` 설명과 서브에이전트 `registry.yaml`의 enabled는 별개다. 문구만 추가해도 미구현 업무가 자동 실행되지는 않는다. 활성 버전 폴더 이름과 manifest 내부 version 문자열도 동일한 개념이 아니다.

## 2. 보정과 마스터는 별도 LLM 호출

`GenOSIntentClassifier.__init__()`은 `_refinement_chain`과 `_classification_chain`을 각각 생성한다. `classify()`가 보정 체인을 먼저 호출하고 보정 결과를 분류 체인에 전달한다. 분류가 보정 문장을 마음대로 다시 쓰는 것을 막기 위해 최종 refined_query는 보정 단계의 결과를 기준으로 한다.

보정 체인 입력은 현재 question, 이전 history, context_mode, 한국 표준시 current_time, 최근 명시 조회 월 후보 active_period다. history는 user 질문만으로 제한되지 않고 role/content로 직렬화된다. 따라서 assistant의 이전 응답도 이력에 존재하면 입력에 포함될 수 있다.

| 값 | 의미 |
|---|---|
| CURRENT_ONLY | 보정에 이전 대화를 전달하지 않음 |
| HISTORY_ALLOWED | 동일 업무 범위의 유효 이력을 사용할 수 있음 |
| COMPLETE | 보정 문맥을 확정한 결과 |
| CONTEXT_REQUIRED / UNRESOLVED | 추가 문맥 필요 또는 의미 미확정 |
| used_history | 실제 보정에 이력을 사용했다고 모델이 보고한 값 |
| inherit_active_period | 동일 기간별 조회에서 최근 명시 조회 월을 이어받을지 판단 |

이력이 허용됐다고 used_history가 항상 true인 것은 아니다. 현재 질문만으로 충분하면 false일 수 있다. 허용되는 이력이 없는데 사용했다고 응답하거나 보정 상태가 미확정이면 코드가 원문으로 되돌린다. 미확정이라는 이유만으로 모든 질문을 EMPTY_QUERY로 보내는 구조는 아니다.

## 3. 기간 보정

상대기간 기준 시각은 `datetime.now(ZoneInfo("Asia/Seoul"))`로 전달한다. 이번 달·저번 달·다음 달은 현재 한국시간 기준이고, ‘그 전달’처럼 명시적으로 앞선 시점을 참조하는 표현은 대화 문맥을 사용하도록 프롬프트가 지시한다.

`query_period.py`는 최근 사용자 조회 월과 기간 표현을 해석하는 보조 코드다. COMPLETE이고 inherit_active_period가 true이며 새 기간이 없는 경우 classifier가 최근 명시 월을 보완한다. 서브에이전트 router의 기간 후처리도 연결된다.

주의: **보정의 한국시간과 MCP 기본기간 계산은 별도다.** 일부 MCP handler는 `date.today()`를 사용한다. 서버 시간대와 기본 CURRENT/PREVIOUS 정책까지 확인해야 실제 조회 기간을 설명할 수 있다. 명시되지 않은 기간을 모든 시나리오에서 무조건 전월로 바꾸는 공통 규칙은 없다.

## 4. 카드명·생략 질문

원질문 의미를 유지하고 오탈자나 생략된 대상만 문맥에서 보충하는 것이 목표다. 카드명만 들어오면 바로 전 질문의 목적을 이어받아야 하며, 모든 카드명에 고정적으로 ‘혜택 알려줘’나 ‘수수료 다 줘’를 붙이는 식으로 해석하지 않도록 지침을 관리한다.

현재 질문이 ‘수수료는?’이고 이전 문맥이 특정 카드의 기준 질문이면 카드명을 이어받을 수 있다. 문맥 없는 본인 수수료 조회와 카드 상품의 수수료 기준 문의는 구분한다. 수정 전에는 원문, 이력 허용 여부, 실제 전달 이력, 보정 상태, refined_query를 함께 확인한다.

## 5. 서브에이전트 분류와 후처리

`ScenarioSubagent`는 manifest에서 동적 구조화 출력 스키마를 만들고 LLM 결과를 검증한다. 각 detail의 parameters는 manifest 정의에 있는 필드만 사용할 수 있다. `required_match_rules`는 특정 복합 요청의 누락을 보완하는 규칙이며 전체 다중 선택의 개수 제한이 아니다.

RP는 original_query를 별도로 전달한다. **APARTMENT_RP_LIST의 address/address_kind는 원본 질문에서 추출**하도록 지시한다. 다른 detail은 기존 보정 질문을 사용한다. 주소를 보정 과정에서 바꾼 문장만 보고 MCP에 넣지 않기 위한 예외다.

프롬프트는 분류·추출을 담당한다. MCP tool 이름, 최종 arguments, pagination, 고정답변 우선순위는 Python 코드가 담당한다. 프롬프트 예시만 고치면 모든 동작이 바뀌는 구조가 아니다.

## 6. 답변 프롬프트

`answer-generation/v1/manifest.yaml`의 `scenario_answer_prompts`가 detail별 파일을 지정한다. PERFORMANCE_FEE에는 전용 answer_handler가 있어 agent_response_modes가 fixed_data여도 LLM 답변이 생성된다. RP 역시 기본 모드는 fixed_data지만 문서 detail은 전용 RAG handler로 간다.

현재 종합조회 파일명은 실제로 `performace_summary_total.md`이다. 철자를 문서에서 임의로 고치면 링크·설정과 달라진다. DISPOSAL_FEE_SUMMARY/FEE_ITEM_DETAILS 등은 같은 파일을 공유하므로 그 파일 변경은 여러 detail에 영향을 준다.

answerability는 문서 RAG의 답변 가능성 판정이며, PERFORMANCE_FEE 수치 답변의 answer_type 판정과 다르다. 문서가 있다는 것과 답변 가능성 true는 동일한 조건이 아니다. 본문 파싱, score 필터, answerability 입력까지 확인한다.

## 7. 어디를 수정할지 결정하기

| 문제 | 먼저 확인할 위치 |
|---|---|
| 원질문 의미가 바뀜 | refinement Markdown, classifier 입력·후처리 |
| 업무 agent가 잘못됨 | intent-classification router/agents 지침 |
| 같은 업무에서 detail이 잘못됨 | 해당 subagent system/scenarios/manifest |
| 주소가 왜곡됨 | RP 원문 입력, address 추출 지침, rp.py 최소 검증 |
| 추출은 맞지만 MCP 날짜가 다름 | handler 및 helpers.py 기본기간 |
| 문서가 검색됐는데 답변불가 | 문서 파싱·score·answerability |
| 숫자·표 설명이 틀림 | output_handler의 llm_markdown, 전용 답변 prompt |
| 고정 문구를 바꾸고 싶음 | subagents/fixed_responses.py |

일반적인 변경 절차는 [09](09_MAINTENANCE_GUIDE.md), 현재 detail 전체 목록은 [10](10_SCENARIO_CATALOG.md)을 참고한다.

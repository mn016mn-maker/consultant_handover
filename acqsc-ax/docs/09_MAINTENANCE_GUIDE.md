# 기능 수정과 세부 시나리오 추가·제거 가이드

기준: 2026-10-28. 코드 파일은 목적에 맞는 가장 좁은 범위에서 수정한다. 공통 runtime의 변경은 모든 활성 업무에 영향을 줄 수 있다.

## 1. 변경 목적별 위치

| 변경 목적 | 수정·확인 위치 |
|---|---|
| 원문 보정 규칙 | intent-classification/router/refinement.md, classifier.py |
| 마스터 업무 경계 | intent-classification/router/system.md 및 agents 지침 |
| 업무 내 detail 경계 | subagents 해당 업무 manifest/system/scenarios |
| 조회 파라미터 추출 | manifest parameter_definitions 및 detail.parameters |
| 실제 MCP 인자·기본값 | app/mcp/scenarios 해당 handler |
| 공통 응답 envelope | app/mcp/client.py |
| 특정 표·컬럼 파싱 | 해당 *_output 함수 |
| 데이터 답변 문구·근거 | answer_handler 및 scenario_answer_prompts |
| 고정답변 | app/subagents/fixed_responses.py |
| 추가 입력 action | 해당 시나리오 action 정의 + scenario_actions.py 계약 |
| 추천질문 | detail의 recommended_questions |
| SSE 외부 필드 | api.py 및 streaming.py |
| history/HITL 보존 | history.py / hitl_store.py / graph.py 저장 필드 |
| 모니터에 남길 정보 | observability.py / api.py 업무 metadata / monitor 화면 |

## 2. 신규 detail을 넣기 전에

먼저 같은 기능이 이미 있는지 [목록](10_SCENARIO_CATALOG.md)을 확인한다. 조회형, 고정답변형, 문서형, 사용자 입력형 중 어떤 처리인지 정한다. 파라미터 추출과 실제 도구 인자 조립을 구분한다. 기존 detail과 경계가 모호하면 예외 문장만 계속 추가하기 전에 책임을 먼저 정의한다.

## 3. 고정답변 detail 추가

1. 해당 업무 manifest의 scenarios.details에 고유 code, name, description, parameters를 정의한다.
2. 연결된 Markdown에 선택 조건과 제외 조건을 작성한다.
3. `SUBAGENT_FIXED_RESPONSES[(agent, detail)]`에 SubagentFixedResponse를 등록한다.
4. 모집인 구분별 문구가 필요하면 messages_by_recruitment_org_type을 사용한다. 공통 default_message는 비우지 않는다.
5. prompt loader 검증과 실제 고정답변 선택 결과를 확인한다.

MCP handler를 새로 만들 필요는 없다. 이미 존재하는 조회를 일시적으로 고정 안내하려면 같은 detail을 고정답변 표에 등록하는 방식이 있다. 원천징수 조회·팩스가 현재 그 예다.

## 4. MCP 조회형 detail 추가

1. manifest에 parameter_definitions와 detail.parameters를 등록한다. default 값도 그 detail이 선언한 parameter여야 한다.
2. 분류·추출 지침을 작성한다. 도구 URL이나 인증값은 프롬프트에서 추출하지 않는다.
3. 해당 시나리오 Python 파일에 async handler를 만든다.
4. `context.call()`에 step_code, 실제 tool_name, arguments를 전달한다.
5. 응답 계약에 맞는 output_handler를 만든다. None·누락 컬럼·업무 무데이터를 구분한다.
6. registry에 handler와 output_handler를 연결한다. LLM 답변이 필요하면 answer_handler도 연결한다.
7. SUCCESS/NO_DATA/ERROR 및 필요한 입력이 없는 경우를 각각 확인한다.

다음은 구조 설명용이며 현재 동작하는 도구명이 아니다.

```python
async def example_lookup(context):
    return await context.call(
        step_code="EXAMPLE_LOOKUP",
        tool_name="<실제 등록된 MCP 도구명>",
        arguments={"employeeId": context.employee_id},
    )
```

YAML에 tool/steps를 적기만 하면 runtime이 실행하는 구조가 아니다. 호출 흐름은 Python handler에 둔다. 반환하는 terminal은 runtime 원장과 연결되어야 하므로 임의의 model_copy 객체로 바꾸기 전에 complete() 계약을 확인한다.

## 5. 사용자 추가 입력이 필요한 경우

`register_scenario_action(ScenarioActionDefinition(...))`으로 action을 등록한다. 각 ScenarioActionInput에 parameter_name/input_code/type/allowed_values/pattern/value_parser 등을 정의한다.

- `require(parameters)`: 필요한 값이 모두 있으면 사용하고, 없으면 입력을 요청한다.
- `request(...)`: 결과에 따라 명시적으로 추가 입력을 요청한다.
- `ScenarioActionRequired`: 일반 처리 오류가 아니라 graph가 HITL로 저장할 신호다.
- `invalidate_step_codes`: 새 입력 후 다시 조회해야 할 완료 단계만 무효화한다.
- `complete_on_values`: no 같은 입력으로 후속 조회 없이 종료한다.

항상 새 값을 받고 전체 MCP를 처음부터 반복하는 것은 아니다. 이미 끝난 단계의 원장 재사용과 무효화 정책을 설계한다. 전송처럼 부수효과가 있는 도구는 응답 유실 후 중복 실행까지 고려해야 한다.

프론트가 입력을 돌려줄 때 thread/session/user/project 범위가 유지되는지 검증한다. `INPUT_ADDRESS`처럼 일반 question을 기다리는 형태는 `inputMode=message`와 API의 pending 처리까지 함께 확인한다.

## 6. 문서 RAG detail 추가

문서 검색 handler, 실제 index/filter/document ID, 응답 컬럼, score 정책, answerability, 최종 답변 prompt를 한 세트로 맞춘다. 기존 RP와 자격기준은 업무별 정책을 분리해 관리한다.

최종 LLM에 전달하는 문서와 Langfuse에 남기는 요약은 다르다. 모니터에 본문이 없다고 검색 결과가 없었다고 판단하지 않는다. 새 LLM 호출에는 공통 usage callback을 연결해야 token_usage에 반영된다.

## 7. detail 제거

manifest의 detail만 지우면 다음 참조가 남을 수 있다.

1. prompt_files와 Markdown 내부 detail 설명.
2. required_match_rules의 detail_codes/skip_if_selected_detail_codes.
3. scenario_answer_prompts의 연결.
4. registry handler, 고정답변 및 무데이터 표.
5. action 등록, 문서번호·threshold mapping.
6. 추천질문 및 해당 code를 직접 참조하는 코드.

공유 helper나 여러 detail이 함께 사용하는 답변 prompt는 단독 사용 여부를 확인한 뒤 처리한다. 관련 호출부와 실제 실행 결과를 검증한다. 함수가 남았다고 활성인 것도 아니고, manifest에서 제외했다고 모든 직접 호출 가능성이 제거된 것도 아니다.

## 8. 추천질문과 다중 답변

recommended_questions는 선택사항이다. 빈 배열 또는 필드 생략이면 해당 detail의 추천질문이 없다. 추천질문은 LLM 즉석 생성이 아니라 manifest 기반 등록 데이터다. 프론트 클릭은 질문 텍스트를 새로운 question으로 전달하는 방식이다.

여러 match가 선택되면 답변 서비스는 match 순서를 유지하면서 MCP 결과와 대응시킨다. 고정답변 detail은 MCP 결과를 소비하지 않는다. 문서 RAG batch는 여러 detail의 결과를 하나의 답변으로 묶을 수 있다. 개수 불일치는 NO_DATA가 아니라 실행 계약 오류로 취급한다.

## 9. 변경 후 확인할 것

| 유형 | 최소 확인 |
|---|---|
| 분류 prompt | 활성 버전·loader 성공·경계 예문·다중 요청 |
| MCP 인자 | 기본/명시 기간·사번·인증·실제 요청 payload |
| 파싱 | 정상 행·빈 행·None·오류 envelope·부분 무데이터 |
| action | 첫 대기·정상값·잘못된 값·거절·만료·다른 사용자 |
| 스트리밍 | 정상·BLOCK·생성 오류·마지막 token_usage/end |
| Redis | 재시도·중복 방지·저장 필드·TTL·완료 삭제 |
| 관측 | 단계·함수·오류·usage·원문 미저장 정책 |

코드 검토에서 문제가 없어도 실제 MCP 명세와 실행 환경이 다르면 실패할 수 있다. 소스 검토, 실서비스 연계 검증, LLM 응답품질 검증을 결과서에서 나누어 기록한다.

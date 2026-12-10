# 세부 시나리오 전체 목록과 실행 연결

기준: 2026-10-28. FEE_POLICY·PRODUCT_GUIDE·TABLET 절은 2026-12-10 활성화 기준으로 갱신했다. 현재 manifest, subagent registry, Python handler registry, 고정답변 표, 답변 manifest를 대조한 목록이다. 설명은 분류 지침이며 실제 LLM 평가 결과가 아니다.

## 읽는 방법

- 활성 여부는 `prompts/subagents/registry.yaml`을 기준으로 한다.
- 고정답변은 handler보다 우선한다. 보존 handler는 실행 경로와 구분한다.
- 비활성 업무는 프롬프트가 있어도 현재 서브에이전트 실행 대상이 아니다.
- 추출 parameters와 실제 도구 arguments는 다르다. 인자 조립은 연결된 함수에서 확인한다.
- 전체 처리 패턴은 [MCP·시나리오 문서](04_MCP_AND_SCENARIOS.md)를 먼저 읽는다.

## PERFORMANCE_FEE — 활성

- manifest: [prompts/subagents/performance-fee/v1/manifest.yaml](../prompts/subagents/performance-fee/v1/manifest.yaml)
- 활성 버전 폴더: `v1`, manifest version: `2.7.3`
- detail 개수: 19

### 분류 프롬프트

- [scenarios/01_performance_summary.md](../prompts/subagents/performance-fee/v1/scenarios/01_performance_summary.md)
- [scenarios/02_composite_conversion.md](../prompts/subagents/performance-fee/v1/scenarios/02_composite_conversion.md)
- [scenarios/03_unregistered_member.md](../prompts/subagents/performance-fee/v1/scenarios/03_unregistered_member.md)
- [scenarios/04_disposal_fee.md](../prompts/subagents/performance-fee/v1/scenarios/04_disposal_fee.md)
- [scenarios/05_fee_details.md](../prompts/subagents/performance-fee/v1/scenarios/05_fee_details.md)
- [scenarios/06_information_inquiry.md](../prompts/subagents/performance-fee/v1/scenarios/06_information_inquiry.md)
- [scenarios/07_access_restriction.md](../prompts/subagents/performance-fee/v1/scenarios/07_access_restriction.md)
- [system.md](../prompts/subagents/performance-fee/v1/system.md)

### 파라미터 정의

| 이름 | 설명 | 제약 |
|---|---|---|
| `closing_year_month` | 마감작업년월. 반드시 YYYYMM 형식이며 질문에 없으면 null | `{'pattern': '^[0-9]{6}$'}` |
| `reference_date` | 기준일자. 반드시 YYYYMMDD 형식이며 질문에 없으면 null | `{'pattern': '^[0-9]{8}$'}` |
| `reference_year` | 기준년도. 반드시 YYYY 형식이며 질문에 없으면 null | `{'pattern': '^[0-9]{4}$'}` |
| `fax_number` | 원천징수 내역을 받을 팩스번호. 질문에 없으면 null | `{'pattern': '^[0-9-]{9,13}$'}` |

### PERFORMANCE_SUMMARY — 실적 종합조회

로그인한 카드 모집인 본인의 환산점수와 실적건수를 조회

#### PERFORMANCE_SUMMARY_TOTAL — 실적 종합 조회

**현재 처리:** MCP 조회 + 전용 답변

본인의 총·신규·무실적·복합·폐기 환산점수와 건수, 카드 발급·가동 현황을 종합 조회. 대상 없는 환산 몇 점·환산점수·환산 실적은 이 detail. 복합/RP 또는 통신·아파트·전기·가스·4대보험 등 복합 항목을 지정하면 COMPOSITE_CONVERSION_SCORE, 폐기·회입·차감만 지정하면 DISPOSAL_FEE_SUMMARY, 수수료·세금은 FEE_DETAILS

- 추출 parameter: `closing_year_month`, `reference_date`
- 실행 handler: `performance_fee.performance_summary_total()`
- output_handler: `performance_fee.performance_summary_total_output()`
- answer_handler: `performance_fee.performance_summary_total_answer()`
- 스트리밍 정책: `whole_answer`
- 답변 prompt: [rag/performance_fee/performace_summary_total.md](../prompts/answer-generation/v1/rag/performance_fee/performace_summary_total.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.


### COMPOSITE_CONVERSION — 복합환산조회

본인의 복합/RP 전체 및 항목별 점수·실적·건수와 환산 미반영·누락·불일치 내역 조회

#### COMPOSITE_CONVERSION_SCORE — 복합판매 구분코드별 환산점수 및 실적 건수 조회

**현재 처리:** MCP 조회 + 전용 답변

복합=RP. 질문에 복합·RP 또는 통신·아파트·전기·가스·리볼빙·4대보험·쇼핑케어·하이패스·모니모·간편결제 항목이 명시된 실제 점수·실적·건수 조회. 대상 없는 환산 몇 점·환산점수·환산 실적은 PERFORMANCE_SUMMARY_TOTAL. RP 뜰 거 있어·올라올 거·몇 점은 포함. 미반영·불일치는 EXCLUDED, 명시적 차감은 DISPOSAL_FEE_SUMMARY

- 추출 parameter: `closing_year_month`, `reference_date`
- 실행 handler: `performance_fee.composite_conversion_score()`
- output_handler: `performance_fee.composite_conversion_score_output()`
- answer_handler: `performance_fee.composite_conversion_score_answer()`
- 스트리밍 정책: `whole_answer`
- 답변 prompt: [rag/performance_fee/composite_conversion_score.md](../prompts/answer-generation/v1/rag/performance_fee/composite_conversion_score.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### COMPOSITE_CONVERSION_EXCLUDED — 환산 미반영 내역 조회

**현재 처리:** MCP 조회 + 전용 답변

점수 안 맞음·덜 뜸·이상함·실적 빠짐 및 환산 다 뜬거에요·모두 반영됐나요 등 전체 반영·누락 여부 확인. 무통장·자동이체/계좌 미연결·자동차 매출·삼성전자 매출·탈회로 미반영된 사유별 건수. 자동이체 연결 안된거 있어·무통장 있어·계좌 연결 안된거 있어·자동이체 미등록건 있어는 환산 언급 없이도 이 detail만 선택. 완료 여부 확인은 SUMMARY·SCORE로 보내지 않음. 명시적 차감 및 단순 탈회 현황은 DISPOSAL_FEE_SUMMARY, 카드 사용등록·대상 없는 미등록 집계는 UNREGISTERED_MEMBER_SUMMARY

- 추출 parameter: `closing_year_month`
- 실행 handler: `performance_fee.composite_conversion_excluded()`
- output_handler: `performance_fee.composite_conversion_excluded_output()`
- answer_handler: `performance_fee.composite_conversion_excluded_answer()`
- 스트리밍 정책: `whole_answer`
- 답변 prompt: [rag/performance_fee/composite_conversion_excluded.md](../prompts/answer-generation/v1/rag/performance_fee/composite_conversion_excluded.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.


### UNREGISTERED_MEMBER — 미등록 회원 조회

카드 사용등록·미등록 현황과 배송·수령 유형별 건수 조회. 자동이체·계좌 미연결·무통장 집계는 EXCLUDED. 실적 미반영 및 개인 식별 요청과 구분

#### UNREGISTERED_MEMBER_SUMMARY — 미등록 회원 현황 조회

**현재 처리:** MCP 조회 + 전용 답변

카드 사용등록·미등록 총 건수와 카드발급완료·배송업체전달·타인수령·카드반송 건수. 사용등록·미등록 몇명이야·카드 미등록 리스트·대상 없는 미등록 리스트는 이 detail. 몇 명이라는 말도 집계 요청이며 실제 건수를 제공. 자동이체·계좌 미연결·무통장·자동이체 미등록 집계는 COMPOSITE_CONVERSION_EXCLUDED. 이름·연락처·특정 고객 상태 요구는 제한 안내

- 추출 parameter: `closing_year_month`
- 실행 handler: `performance_fee.unregistered_member_summary()`
- output_handler: `performance_fee.unregistered_member_summary_output()`
- answer_handler: `performance_fee.unregistered_member_summary_answer()`
- 스트리밍 정책: `whole_answer`
- 답변 prompt: [rag/performance_fee/unregistered_member_summary.md](../prompts/answer-generation/v1/rag/performance_fee/unregistered_member_summary.md)
- 추천질문 설정: 1개. 표시 여부는 API 결과 조건에 따름.


### DISPOSAL_FEE — 폐기 수수료 조회

폐기실적·폐기환산 점수와 건수·회입점수·폐기/회입 수수료·실적 차감·탈회 현황 및 반영 시기 조회

#### DISPOSAL_FEE_SUMMARY — 폐기 환산 및 회입 수수료 조회

**현재 처리:** MCP 조회 + 전용 답변

본인의 폐기실적·폐기점수·폐기환산건수·회입점수·폐기/회입 수수료·점수/환산/실적 차감 및 반영 시기. 탈회한 사람 많아 등 익명 탈회 현황 포함. 단순 누락·불일치는 EXCLUDED, 세금 공제·실지급액은 FEE_ITEM_DETAILS

- 추출 parameter: `closing_year_month`
- 실행 handler: `performance_fee.disposal_fee_summary()`
- output_handler: `performance_fee.disposal_fee_summary_output()`
- answer_handler: `performance_fee.disposal_fee_summary_answer()`
- 스트리밍 정책: `whole_answer`
- 답변 prompt: [rag/performance_fee/performace_summary_total.md](../prompts/answer-generation/v1/rag/performance_fee/performace_summary_total.md)
- 추천질문 설정: 1개. 표시 여부는 API 결과 조건에 따름.


### FEE_DETAILS — 수수료 내역 조회

로그인한 카드 모집인 본인이 실제 지급받은 항목별 수수료·세금·공제·실지급액과 원천징수 내역 조회

#### FEE_ITEM_DETAILS — 항목별 수수료 조회

**현재 처리:** MCP 조회 + 전용 답변

본인의 급여·월급·수당 및 총수수료·발급·활동·영업활동·증원·팀장·효율·이용·장기효율·기타 지급 항목, 세금·공제·실지급액 명세 조회. RP 수수료도 포함. 팩스 발송·전송 요청 없이 7월 급여·7월급여·이번 달 월급처럼 기간과 지급 항목만 있으면 이 내역 조회이며 지급일 안내를 추가하지 않음. 급여·월급·수당·수수료 내역 팩스 요청은 FEE_FAX_UNAVAILABLE_GUIDANCE이며 별도 조회 요청이 없으면 이 detail을 추가하지 않음. 폐기·회입·환수 수수료는 DISPOSAL_FEE_SUMMARY, 지급일·설명·이상 문의는 INFORMATION_INQUIRY

- 추출 parameter: `closing_year_month`
- 실행 handler: `performance_fee.fee_item_details()`
- output_handler: `performance_fee.fee_item_details_output()`
- answer_handler: `performance_fee.fee_item_details_answer()`
- 스트리밍 정책: `whole_answer`
- 답변 prompt: [rag/performance_fee/performace_summary_total.md](../prompts/answer-generation/v1/rag/performance_fee/performace_summary_total.md)
- 추천질문 설정: 1개. 표시 여부는 API 결과 조건에 따름.

#### WITHHOLDING_TAX — 원천징수 내역 조회

**현재 처리:** 고정답변 우선

카드 모집인 본인의 기준년도 원천징수 내역 조회

- 추출 parameter: `reference_year`
- 기본 고정 문구: 원천징수 내역 조회는 지점을 통해 확인해 주세요.
- 보존된 handler: `performance_fee.withholding_tax()`
- output_handler: `performance_fee.withholding_tax_output()`
- answer_handler: `performance_fee.withholding_tax_answer()`
- 스트리밍 정책: `whole_answer`
- 답변 prompt: [rag/performance_fee/performace_summary_total.md](../prompts/answer-generation/v1/rag/performance_fee/performace_summary_total.md) (현재 고정답변 우선으로 일반 경로에서 사용하지 않음)
- 추천질문 설정: 3개. 표시 여부는 API 결과 조건에 따름.

#### WITHHOLDING_TAX_FAX_SEND — 원천징수 내역 팩스 전송

**현재 처리:** 고정답변 우선

원천징수 조회와 독립적으로 팩스번호를 입력받아 MCP 전송 도구를 실행

- 추출 parameter: `reference_year`, `fax_number`
- 기본 고정 문구: 원천징수 내역 팩스 전송은 지점을 통해 확인해 주세요.
- 보존된 handler: `performance_fee.withholding_tax_fax_send()`
- output_handler: `performance_fee.withholding_tax_fax_send_output()`
- 스트리밍 정책: `whole_answer`
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.


### INFORMATION_INQUIRY — 수수료 고정 안내

실제 지급 숫자 조회가 아닌 수수료 지급일, 항목 의미·이상 문의, 일반 수수료 팩스 발송 불가, 장기 수수료 내역 지원 범위에 관한 정상 고정 안내

#### FEE_DETAIL_GUIDANCE — 수수료 항목 설명 및 이상 문의 안내

**현재 처리:** 고정답변 우선

기타수수료 등 지급 항목 의미·일반 설명과 효율수수료 등 금액 이상 문의. 실제 금액·내역 조회는 FEE_ITEM_DETAILS, 점수 이상·불일치는 COMPOSITE_CONVERSION_EXCLUDED

- 추출 parameter: 없음
- 기본 고정 문구: 수수료 자세한 내용은 지점을 통해 확인해 주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### FEE_PAYMENT_DATE_GUIDANCE — 수수료 지급일 안내

**현재 처리:** 고정답변 우선

급여·월급·수당·일반 수수료의 지급 날짜·시기를 명확히 묻는 경우만 선택. 급여 언제야·7월 급여 언제 들어와·며칠에 지급돼·급여 지급일 등이 해당. 7월 급여·7월급여·이번 달 월급은 해당 월 내역 조회인 FEE_ITEM_DETAILS이며 제외. 월이나 급여라는 단어만으로 지급일 의도를 추론하지 않음. 폐기·회입·차감 적용 시기는 제외

- 추출 parameter: 없음
- 기본 고정 문구: 수수료는 매월 16일에 지급됩니다. (주말·공휴일인 경우 직전 영업일에 지급)
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### FEE_FAX_UNAVAILABLE_GUIDANCE — 일반 수수료 내역 팩스 발송 불가 안내

**현재 처리:** 고정답변 우선

원천징수가 아닌 일반 수수료·급여·월급·수당 내역의 팩스 발송 요청 및 가능 여부에 대한 고정 안내. 급여내역 팩스보내줘·급여 내역 팩스 보내줘·7월 월급 내역 팩스로 보내줘 포함. 기간이 있어도 단일 팩스 요청은 이 detail만 선택하며 FEE_ITEM_DETAILS를 추가하거나 WITHHOLDING_TAX_FAX_SEND로 바꾸지 않음

- 추출 parameter: 없음
- 기본 고정 문구: 수수료 내역은 팩스 발송 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### FEE_LONG_TERM_HISTORY_GUIDANCE — 장기 수수료 내역 안내

**현재 처리:** 고정답변 우선

월별 조회 범위를 넘어 연간·최근 12개월 수수료 합계나 추이를 묻는 문의

- 추출 parameter: 없음
- 기본 고정 문구: 수수료 자세한 내용은 지점을 통해 확인해 주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.


### ACCESS_RESTRICTION — 개인별 상세정보 조회 제한

다른 모집인 데이터·특정 고객의 실적 관련 상세정보·고객 식별 명단 요청을 제한 안내. 고객·회원·사람·리스트 단어만으로 제한하지 않으며 본인의 익명 전체 건수·유형별 집계는 정상 조회

#### OTHER_RECRUITER_DATA_REQUEST — 다른 모집인 정보 조회 제한

**현재 처리:** 고정답변 우선

로그인한 모집인 본인이 아닌 다른 모집인의 개인별 업무 데이터 조회 요청

- 추출 parameter: 없음
- 기본 고정 문구: 로그인한 모집인 본인 이외의 다른 모집인 정보는 조회할 수 없습니다.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### CUSTOMER_DISPOSAL_REASON_REQUEST — 고객 폐기 여부·사유 조회 제한

**현재 처리:** 고정답변 우선

고객 폐기·회입 여부·사유·개인의 폐기 시점 및 대상 식별. 이름 없는 폐기/회입 사유 문의도 포함. 본인 집계의 폐기환산 반영 시기는 DISPOSAL_FEE_SUMMARY

- 추출 parameter: 없음
- 기본 고정 문구: 고객 폐기사유는 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### CUSTOMER_SALES_PERFORMANCE_REQUEST — 고객 매출실적 조회 제한

**현재 처리:** 고정답변 우선

고객 자동차·차량·삼성전자 구매가 환산·회입·수수료에 미치는 영향, 구매 시기 및 고객 매출 확인 요청

- 추출 parameter: 없음
- 기본 고정 문구: 고객 매출건은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### CUSTOMER_PERFORMANCE_DETAIL_REQUEST — 기타 고객 실적 상세 조회 제한

**현재 처리:** 고정답변 우선

다른 전용 제한 detail에 해당하지 않는 특정 고객의 실적·수수료 관련 개인 상세정보 요청. 익명 집계·미등록 리스트는 제외

- 추출 parameter: 없음
- 기본 고정 문구: 특정 고객의 실적·환산·미등록 관련 상세정보는 확인할 수 없습니다. 자세한 내용은 지점을 통해 확인해 주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### CUSTOMER_WITHDRAWAL_REQUEST — 고객 카드 탈회 이력 안내

**현재 처리:** 고정답변 우선

특정 고객 카드 탈회 여부·이력·사유 확인. 탈회한 사람 많아 등 전체 집계는 DISPOSAL_FEE_SUMMARY

- 추출 parameter: 없음
- 기본 고정 문구: 고객 탈회 이력은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### CUSTOMER_CONVERSION_REQUEST — 고객별 환산 반영 확인 제한

**현재 처리:** 고정답변 우선

특정 고객의 관리비·가스·통신·전기·사회보험 등 점수와 환산 반영 여부 확인

- 추출 parameter: 없음
- 기본 고정 문구: 고객별 환산은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### CUSTOMER_UNREGISTERED_IDENTITY_REQUEST — 미등록 고객 식별 정보 안내

**현재 처리:** 고정답변 우선

미등록·타인수령·미수령·배송업체전달·반송 고객의 이름·연락처·개인별 명단 또는 특정 고객의 등록·수령 상태 요청. 사용등록·미등록 몇명이야·미등록 리스트·등록 안한 사람 있어는 UNREGISTERED_MEMBER_SUMMARY. 자동이체/계좌 미연결·무통장 집계는 COMPOSITE_CONVERSION_EXCLUDED이며 개인 제한 안내가 아님

- 추출 parameter: 없음
- 기본 고정 문구: 고객 내역은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

## RP — 활성

- manifest: [prompts/subagents/rp/v1/manifest.yaml](../prompts/subagents/rp/v1/manifest.yaml)
- 활성 버전 폴더: `v1`, manifest version: `1.13.0`
- detail 개수: 12

### 분류 프롬프트

- [scenarios/01_rp_documents.md](../prompts/subagents/rp/v1/scenarios/01_rp_documents.md)
- [scenarios/02_apartment_management_fee_rp_eligibility.md](../prompts/subagents/rp/v1/scenarios/02_apartment_management_fee_rp_eligibility.md)
- [scenarios/04_fixed_guidance.md](../prompts/subagents/rp/v1/scenarios/04_fixed_guidance.md)
- [system.md](../prompts/subagents/rp/v1/system.md)

### 파라미터 정의

| 이름 | 설명 | 제약 |
|---|---|---|
| `rag_query` | 마스터 보정 질문에서 RP 문서 조회 요청만 분리해 만든 독립적인 Databricks 검색 질문. 원래 의미를 유지하고 새로운 조건을 추가하지 않음 | `{}` |
| `keywords` | 선택한 RP 문서 세부 시나리오의 Databricks 하이브리드 검색에 사용할 핵심 업무 키워드 배열. 실제 조회형 세부 시나리오에는 사용하지 않음 | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 10}` |
| `address` | 아파트 검색용 값. 구체적인 지역명·고유명·번호와 결합한 ~단지 표현은 조회용 주소로 허용하여 전체를 보존한다(목동5단지 등). 단독 단지나 여기 단지는 제외한다. 명시된 도로명/지번주소가 함께 있으면 그 주소를 우선한다. 이 규칙은 아래 일반 단지명 제외 규칙보다 우선한다. 별도 제공된 보정 전 원본 질문만 사용한다. 보정 질문에서 위치를 가져오지 않는다. 원본의 주소·지역·위치 구간을 재작성하지 않고 그대로 복사한다. 허용된 ~단지 이외의 일반 아파트명·요청 문구·상세주소(건물 동/층/호)·괄호 참고항목은 제외하고 기본 주소의 지번/건물번호는 유지한다. 지번주소·도로명주소의 철자·내부 띄어쓰기·숫자(앞자리 0 포함)·하이픈·동/리/로/길은 보존한다. 주소 교정·공백 추가/삭제·숫자와 한글 분리를 금지한다. 역명만 있으면 마지막 역만 제외(사당역→사당). 주소를 추측하거나 변환하지 않는다. 허용된 ~단지가 아닌 일반 아파트명만 있거나 검색값이 없으면 null. 상세 규칙은 02 시나리오를 따른다 | `{}` |
| `address_kind` | APARTMENT_RP_LIST 전용 입력 구분. 보정 전 원본 질문만으로 판단한다. 주소·지역 또는 구체적인 ~단지 표현이 있으면 ADDRESS, 주소 없이 역명 위치가 있으면 STATION, 주소·지역·구체적 ~단지 없이 일반 아파트명만 있으면 APARTMENT_NAME, 검색값 없는 일반 아파트 조회는 NONE. 주소와 단지명이 섞이면 ADDRESS 우선. APARTMENT_NAME/NONE은 address=null. 다른 detail은 null | `{'allowed_values': ['ADDRESS', 'STATION', 'APARTMENT_NAME', 'NONE']}` |

### RP_DOCUMENTS — RP 업무 문서 조회

환산점수·실적 데이터 조회가 아닌 RP 서비스별 신청 방법, 처리 절차, 변경, 해지, 이용 기준, 제한사항 및 운영 정책을 문서에서 조회

#### APARTMENT_MANAGEMENT_FEE_AUTOPAY_GUIDE — 아파트 관리비 자동납부 기준 및 절차 안내

**현재 처리:** 문서 RAG

아파트명·지역명으로 실제 연결 가능 단지를 검색하는 요청이 아닌 일반 문의. 아파트 관리비 자동납부의 일반 신청 절차·변경·해지·타기관 자동이체 전환 기준·조건·제한을 문서에서 조회

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `rp.rp_document_search()`
- rag_output_handler: `rp.rp_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/rp/apartment_management_fee_autopay_guide.md](../prompts/answer-generation/v1/rag/rp/apartment_management_fee_autopay_guide.md)
- 추천질문 설정: 3개. 표시 여부는 API 결과 조건에 따름.

#### CITY_GAS_AUTOPAY_GUIDE — 도시가스 요금 자동납부 기준 및 절차 안내

**현재 처리:** 문서 RAG

도시가스·가스요금·지역별 가스사·공급지역·주택용 조건·신청 방법·발급 후 신청 조건·타카드 전환·은행 자동이체 해지 필요 여부의 문서 문의. 구로구 가스사, 삼천리 타카드 전환, 주택용만 신청 가능해도 포함. 본인 가스비 RP 실적 직접 조회와 실제 개인 상태 조회·접수 실행은 제외

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `rp.rp_document_search()`
- rag_output_handler: `rp.rp_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/rp/city_gas_autopay_guide.md](../prompts/answer-generation/v1/rag/rp/city_gas_autopay_guide.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### SOCIAL_INSURANCE_AUTOPAY_GUIDE — 4대 사회보험 자동납부 기준 및 절차 안내

**현재 처리:** 문서 RAG

RP 문맥의 보험·국민연금·연금·건강보험·의료보험·의보·고용보험·산재보험의 신청·단독 연결·은행 및 타카드 납부 전환·해지 처리 방법 안내. 건강보험만 연결 가능, 은행납부 중 신청, 타카드 자동이체 중 가능 여부, 우리쪽에서 기존 은행건 해지되는지 모두 포함. 실제 개인 상태 조회나 본인 실적 조회와 구분

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `rp.rp_document_search()`
- rag_output_handler: `rp.rp_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/rp/social_insurance_autopay_guide.md](../prompts/answer-generation/v1/rag/rp/social_insurance_autopay_guide.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### ELECTRICITY_TV_FEE_AUTOPAY_GUIDE — 전기요금 및 TV수신료 자동납부 기준 및 절차 안내

**현재 처리:** 문서 RAG

한국전력·한전·전기요금·전기료·TV수신료의 신청·변경·해지 방법·연결 조건·은행/타카드 자동이체 전환 기준. 전기요금 다른카드로 내고있는데 연결 가능해 및 자동이체 중인데 끌고 올 수 있어는 이 GUIDE만 선택. 기존 납부 조건을 실제 고객 상태 조회나 실적 미반영으로 추측하지 않음

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `rp.rp_document_search()`
- rag_output_handler: `rp.rp_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/rp/electricity_tv_fee_autopay_guide.md](../prompts/answer-generation/v1/rag/rp/electricity_tv_fee_autopay_guide.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### SAMSUNG_POSTPAID_HIPASS_CARD_GUIDE — 삼성 후불하이패스 카드 기준 및 절차 안내

**현재 처리:** 문서 RAG

삼성 후불하이패스 카드의 신청·발급·이용 방법·변경·해지·제한 기준을 문서에서 조회

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `rp.rp_document_search()`
- rag_output_handler: `rp.rp_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/rp/samsung_postpaid_hipass_card_guide.md](../prompts/answer-generation/v1/rag/rp/samsung_postpaid_hipass_card_guide.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### PAYMENT_NOTIFICATION_SERVICE_GUIDE — 바로알림 및 휴대폰 알림서비스 기준 및 절차 안내

**현재 처리:** 문서 RAG

바로알림서비스·휴대폰 알림서비스의 신청·이용·변경·해지·요금·제한 기준을 문서에서 조회

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `rp.rp_document_search()`
- rag_output_handler: `rp.rp_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/rp/payment_notification_service_guide.md](../prompts/answer-generation/v1/rag/rp/payment_notification_service_guide.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### PAYMENT_DATE_CREDIT_PERIOD_GUIDE — 결제일별 카드 여신기간 안내

**현재 처리:** 문서 RAG

카드 결제일별 일시불·할부 이용기간과 신용 제공기간, 결제일 변경에 따른 기간 기준을 문서에서 조회

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `rp.rp_document_search()`
- rag_output_handler: `rp.rp_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/rp/payment_date_credit_period_guide.md](../prompts/answer-generation/v1/rag/rp/payment_date_credit_period_guide.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.


### APARTMENT_MANAGEMENT_FEE_RP_ELIGIBILITY — 아파트 관리비 자동납부 연결 가능 단지 조회

주소·위치로 연결 가능 단지를 검색. 아파트명만 있으면 주소 구분 선택 없이 주소 재입력 대기. 일반 아파트 조회는 주소 구분 선택 후 주소 입력 대기

#### APARTMENT_RP_LIST — 아파트 관리비 자동납부 연결 가능 단지 목록 조회

**현재 처리:** MCP 조회

주소·지역·역명 위치로 연결 가능 단지 검색. 단지명만 있으면 address_kind=APARTMENT_NAME, address=null로 주소 재입력. 검색값 없는 일반 조회는 NONE, address=null. 여기/이 아파트는 장소 검색 의도이며 고객 상태 조회가 아님

- 추출 parameter: `address`, `address_kind`
- 실행 handler: `rp.apartment_rp_list()`
- output_handler: `rp.apartment_rp_list_output()`
- 스트리밍 정책: `whole_answer`
- 추천질문 설정: 3개. 표시 여부는 API 결과 조건에 따름.


### RP_FIXED_GUIDANCE — 고객 RP 업무 고정 안내

통신사별 자동납부 신청 경로, 고객 RP 접수 취소, 개별 연결·매출 확인, 발급 후 사후 신청을 문서나 MCP 없이 안내

#### RP_TELECOM_AUTOPAY_GUIDANCE — 통신요금 자동납부 신청 경로 안내

**현재 처리:** 고정답변 우선

SKT·KT·LGU+·알뜰폰의 통신/전화/휴대폰요금 자동납부 연결 가능 여부와 신청 경로 고정 안내. 실제 실적·환산점수, 고객별 접수·연결 상태, 취소·신청 실행은 제외

- 추출 parameter: 없음
- 기본 고정 문구: KT, LGU+는 당사를 통해 신청 가능하고 SKT와 알뜰폰은 고객이 직접 통신사로 신청해야 합니다.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### RP_APPLICATION_CANCEL_GUIDANCE — 고객 RP 접수 취소 안내

**현재 처리:** 고정답변 우선

고객 자동납부 신청·접수·연결 취소 또는 삭제 요청과 해당 신청건 취소 가능 여부. 도시가스 기존 은행 자동이체 해지 필요 여부는 CITY_GAS_AUTOPAY_GUIDE. 사회보험·연금 은행납부의 당사 해지 가능 여부·방법은 SOCIAL_INSURANCE_AUTOPAY_GUIDE

- 추출 parameter: 없음
- 기본 고정 문구: 고객 RP 신청건은 취소 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### RP_CUSTOMER_PAYMENT_GUIDANCE — 고객 자동납부 내역 확인 제한

**현재 처리:** 고정답변 우선

특정 고객의 실제 연결 카드사·은행·매출·납부·접수 상태 또는 개별 연결 가능 여부 확인. '여기 관리비 연결되는지 봐줘' 등 장소·아파트의 지원 여부는 주소가 없어도 APARTMENT_RP_LIST. 도시가스 지역별 가스사·공급지역·타카드 전환 조건은 CITY_GAS_AUTOPAY_GUIDE. 건강보험·의료보험·연금의 단독 연결·은행/타카드 납부 중 신청·해지 조건은 SOCIAL_INSURANCE_AUTOPAY_GUIDE

- 추출 parameter: 없음
- 기본 고정 문구: 고객 자동납부 내역은 확인 불가합니다. 자세한 내용은 지점을 통해 확인해주세요.
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

#### RP_POST_ISSUANCE_APPLICATION_GUIDANCE — RP 사후 신청 안내

**현재 처리:** 고정답변 우선

카드 발급 이후 RP 신청·연결 가능 여부와 방법, 고객 대신 자동납부 접수·신청 실행 요청. 도시가스의 발급 후 신청 방법·가능 조건 문서 문의는 CITY_GAS_AUTOPAY_GUIDE. 사회보험·연금 신청·전환 조건의 문서 문의는 SOCIAL_INSURANCE_AUTOPAY_GUIDE

- 추출 parameter: 없음
- 기본 고정 문구: RP신청은 당사 대표번호 (1588-8700)로 고객이 직접 신청
- 추천질문 설정: 0개. 표시 여부는 API 결과 조건에 따름.

## QUALIFICATION — 활성

- manifest: [prompts/subagents/qualification/v1/manifest.yaml](../prompts/subagents/qualification/v1/manifest.yaml)
- 활성 버전 폴더: `v1`, manifest version: `1.11.0`
- detail 개수: 4

### 분류 프롬프트

- [scenarios/01_personal_member_qualification.md](../prompts/subagents/qualification/v1/scenarios/01_personal_member_qualification.md)
- [scenarios/02_family_card_qualification.md](../prompts/subagents/qualification/v1/scenarios/02_family_card_qualification.md)
- [system.md](../prompts/subagents/qualification/v1/system.md)

### 파라미터 정의

| 이름 | 설명 | 제약 |
|---|---|---|
| `member_category` | 개인회원 유형. 외국인·미성년자 의도가 명확할 때만 FOREIGNER·MINOR. 가족카드 발급 의도도 없거나 유형이 불명확한 일반 자격 문의는 NEW_MEMBER. 직업·소득으로 나이·국적을 추측하지 않음 | `{'allowed_values': ['NEW_MEMBER', 'FOREIGNER', 'MINOR']}` |
| `rag_query` | 마스터 보정 질문에서 현재 세부 시나리오에 해당하는 요청만 분리해 만든 독립적인 Databricks 검색 질문. 원래 의미를 유지하고 새로운 조건을 추가하지 않음 | `{}` |
| `keywords` | 선택한 자격기준 세부 시나리오의 Databricks 하이브리드 검색에 사용할 핵심 업무 키워드 배열. 마스터 보정 질문을 그대로 복제하지 말고 대상·조건·문서유형 중심으로 1~10개 추출 | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 10}` |

### PERSONAL_MEMBER_QUALIFICATION — 개인회원 입회 자격기준

신규회원·외국인·미성년자 개인회원 입회 자격기준 조회

#### NEW_MEMBER_QUALIFICATION — 신규회원 입회 자격기준

**현재 처리:** 문서 RAG

일반 입회·발급 자격 문의의 기본값. 외국인·미성년자·가족카드 발급 의도가 명확하지 않으면 선택. 편의점 아르바이트생·알바·무직·소득 부족·학교급 없는 학생·대학생·대학원생·배우자 소득 등 직업·소득·재산 조건과 서류 문의 포함. 신규라는 단어가 없어도 선택

- 추출 parameter: `member_category`, `rag_query`, `keywords`
- manifest 기본값: `{'member_category': 'NEW_MEMBER'}`
- 실행 handler: `qualification.qualification_document_search()`
- rag_output_handler: `qualification.qualification_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/qualification/new_member_qualification.md](../prompts/answer-generation/v1/rag/qualification/new_member_qualification.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### FOREIGNER_QUALIFICATION — 외국인 입회 자격기준

**현재 처리:** 문서 RAG

외국인 본인의 입회 의도 또는 외국인 체류자격·본인확인 조건 문의가 명확할 때만 선택. 직업·근무지·이름으로 국적을 추측하지 않음

- 추출 parameter: `member_category`, `rag_query`, `keywords`
- manifest 기본값: `{'member_category': 'FOREIGNER'}`
- 실행 handler: `qualification.qualification_document_search()`
- rag_output_handler: `qualification.qualification_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/qualification/foreigner_qualification.md](../prompts/answer-generation/v1/rag/qualification/foreigner_qualification.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### MINOR_QUALIFICATION — 미성년자 입회 자격기준

**현재 처리:** 문서 RAG

미성년자·초등학생·중학생·고등학생 등 미성년 대상의 발급 의도나 미성년 나이·법정대리인 동의 조건이 명확할 때 선택. 학교급·나이 없는 학생·알바생만으로는 선택하지 않으며 대학생·대학원생도 일반 직업 조건으로 취급

- 추출 parameter: `member_category`, `rag_query`, `keywords`
- manifest 기본값: `{'member_category': 'MINOR'}`
- 실행 handler: `qualification.qualification_document_search()`
- rag_output_handler: `qualification.qualification_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/qualification/minor_qualification.md](../prompts/answer-generation/v1/rag/qualification/minor_qualification.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.


### FAMILY_CARD_QUALIFICATION — 가족카드 발급 및 자격기준

가족카드 발급 의도가 명확한 요청에 한정한 신청 대상·가족관계·연령·발급 제한 기준 조회. 일반 직업·소득 문의에 가족카드를 대안으로 추측하지 않음

#### FAMILY_CARD_ISSUANCE_QUALIFICATION — 가족카드 발급 및 자격기준 조회

**현재 처리:** 문서 RAG

가족카드 또는 본인회원에 연결된 가족회원 카드의 발급·자격 문의가 명확할 때만 선택. 알바생·무직·소득 부족·배우자 소득·가족관계 언급만으로는 선택하지 않음. 특수 유형 의도가 없는 일반 발급 문의는 NEW_MEMBER_QUALIFICATION

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `qualification.qualification_document_search()`
- rag_output_handler: `qualification.qualification_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/qualification/family_card_issuance_qualification.md](../prompts/answer-generation/v1/rag/qualification/family_card_issuance_qualification.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

## FEE_POLICY — 활성

- manifest: [prompts/subagents/fee-policy/v1/manifest.yaml](../prompts/subagents/fee-policy/v1/manifest.yaml)
- 활성 버전 폴더: `v1`, manifest version: `1.3.0`
- detail 개수: 1
- MCP 도구: `get_recruiter_info`(유치조직 확인) → `databricks_search_vdb`(판매가능 상품·수수료기준 문서, doc 단위)

### 분류 프롬프트

- [scenarios/01_fee_conversion_criteria.md](../prompts/subagents/fee-policy/v1/scenarios/01_fee_conversion_criteria.md)
- [system.md](../prompts/subagents/fee-policy/v1/system.md)

### 파라미터 정의

| 이름 | 설명 | 제약 |
|---|---|---|
| `rag_query` | 마스터 보정 질문에서 수수료·환산점수 정책 요청만 분리해 만든 독립적인 문서 검색 질문. 원래 의미와 상품·판매유형·유치조직 표현을 유지하고 새 조건을 추가하지 않음 | `{}` |
| `keywords` | 수수료·환산점수 정책 문서 검색에 사용할 카드명·판매유형·유치조직·기준 항목 중심의 핵심 키워드 배열 | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 10}` |
| `card_names` | 질문에 등장한 카드 상품명을 사용자가 말한 표현 그대로 담은 배열(예: 더원, 탭탭오, 이마트카드). 오탈자나 한글 호칭도 다른 상품명으로 바꾸지 않음. 특정 카드를 지목하지 않으면 null | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 5}` |
| `lookup_scope` | 조회할 문서 범위. CARD_SALES=카드 판매·유치·접수 가능 여부나 판매가능 카드 목록(판매가능 상품 문서만), CARD_FEE=특정 카드의 상품군·환산점수·수수료·50% 대상 여부(판매가능 상품 문서+수수료기준 문서), FEE_CRITERIA=특정 카드와 무관한 수수료·환산·실적 인정 기준(수수료기준 문서만) | `{'allowed_values': ['CARD_SALES', 'CARD_FEE', 'FEE_CRITERIA']}` |

### FEE_POLICY_DOCUMENTS — 수수료·환산점수 기준 문서 조회

카드 판매·유치 가능 여부와 카드 상품군, 카드 상품·유치조직·복합판매·판매 부가서비스 유형별 모집인 수수료율, 환산점수, 실적 인정 조건과 반영 시점을 판매가능 상품·수수료기준 문서에서 조회

#### FEE_CONVERSION_CRITERIA — 수수료·환산점수 기준 조회

**현재 처리:** 문서 RAG

실제 지급 내역이 아닌 상품·유치조직·복합판매·가족카드·리볼빙·간편결제·하이패스·모니모·쇼핑케어 등의 수수료 및 환산 정책 조회

- 추출 parameter: `rag_query`, `keywords`, `card_names`, `lookup_scope`
- parameter 기본값: `{'lookup_scope': 'FEE_CRITERIA'}`
- 실행 handler: `fee_policy.fee_policy_document_search()`
- rag_output_handler: `fee_policy.fee_policy_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/fee_policy/fee_conversion_criteria.md](../prompts/answer-generation/v1/rag/fee_policy/fee_conversion_criteria.md)
- 추천질문 설정: 7개. 표시 여부는 API 결과 조건에 따름.

## PRODUCT_GUIDE — 활성

- manifest: [prompts/subagents/product-guide/v1/manifest.yaml](../prompts/subagents/product-guide/v1/manifest.yaml)
- 활성 버전 폴더: `v1`, manifest version: `4.0.0`
- detail 개수: 8
- MCP 도구: `search_card_product`(카드확정 시 재조회 최대 1회)

### 분류 프롬프트

- [scenarios/01_annual_fee.md](../prompts/subagents/product-guide/v1/scenarios/01_annual_fee.md)
- [scenarios/02_performance_requirement.md](../prompts/subagents/product-guide/v1/scenarios/02_performance_requirement.md)
- [scenarios/03_performance_exclusion.md](../prompts/subagents/product-guide/v1/scenarios/03_performance_exclusion.md)
- [scenarios/04_card_benefit.md](../prompts/subagents/product-guide/v1/scenarios/04_card_benefit.md)
- [scenarios/05_benefit_target_cards.md](../prompts/subagents/product-guide/v1/scenarios/05_benefit_target_cards.md)
- [scenarios/06_brand_availability.md](../prompts/subagents/product-guide/v1/scenarios/06_brand_availability.md)
- [scenarios/07_family_card_availability.md](../prompts/subagents/product-guide/v1/scenarios/07_family_card_availability.md)
- [scenarios/08_card_product_guide.md](../prompts/subagents/product-guide/v1/scenarios/08_card_product_guide.md)
- [system.md](../prompts/subagents/product-guide/v1/system.md)
- [card_name_retry.md](../prompts/subagents/product-guide/v1/card_name_retry.md) (`card_name_retry_prompt`, `app/mcp/scenarios/product_guide.py`가 직접 읽음)
- [benefit_relevance.md](../prompts/subagents/product-guide/v1/benefit_relevance.md) (`benefit_relevance_prompt`, `app/mcp/scenarios/product_guide.py`가 직접 읽음)

### 파라미터 정의

| 이름 | 설명 | 제약 |
|---|---|---|
| `rag_query` | 마스터 보정 질문에서 현재 세부 시나리오의 카드 상품 요청만 분리한 완결된 질문. 카드명·혜택·조건을 유지하고 새로운 조건을 추가하지 않음 | `{}` |
| `keywords` | 카드명·혜택 영역·연회비·상품 조건 중심의 핵심 키워드 배열 | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 10}` |
| `card_names` | 질문에 나온 카드 상품명 목록. 한글 카드명은 적힌 표기와 영문 표기를 함께 넣어 한 카드를 두 개로 넘긴다(예: 삼성카드 탭탭오 → ["삼성카드 탭탭오", "Samsung card taptap O"], 더 원 → ["더 원", "THE 1"], 플래티넘 → ["플래티넘", "PLATINUM"]). 이미 영문이면 하나만(예: taptap O). 앞에 붙은 제휴사·브랜드명(삼성생명·대한항공·신세계·이마트 등)도 상품명의 일부라 줄이지 않는다(삼성생명 삼성카드 → ["삼성생명 삼성카드", "Samsung Life Samsung card"]). 숫자로 된 이름은 아라비아 숫자로(원 → 1, 더 → THE, 퍼스트 → 1st). '카드', '이 카드' 같은 일반명사와 질문에 없는 상품명·구분어는 넣지 않으며 없으면 null | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 10}` |
| `benefit_keywords` | 질문에 적힌 혜택·서비스 말을 적힌 그대로 넣은 목록(예: 주유·관리비·공항 라운지·OTT·넷플릭스·스타벅스·쿠팡). 넷플릭스를 OTT로, 스타벅스를 커피로, 쿠팡을 온라인쇼핑몰로 바꾸는 것처럼 상위 분류·동의어로 바꾸거나 질문에 없는 말을 덧붙이지 않는다. 전월실적·한도·제외매출·할인율·얼마·몇 프로·할인·혜택·카드는 혜택어가 아니다. 없으면 null | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 5}` |
| `benefit_method` | 질문이 묻는 혜택 방식. 할인·청구할인·결제일 할인·캐시백·깎아 주는이면 DISCOUNT, 적립·포인트 쌓이는·마일리지면 ACCRUAL, 할인과 적립을 둘 다 물으면(할인이나 적립) BOTH. 혜택·되는 카드·좋은 카드처럼 방식을 말하지 않거나 혜택어가 없으면 null | `{'allowed_values': ['DISCOUNT', 'ACCRUAL', 'BOTH']}` |
| `benefit_match` | 혜택어가 둘 이상일 때 모두 있는 카드면 ALL, '또는/중 하나/하나라도'가 있으면 ANY. 혜택어가 하나 이하이면 null | `{'allowed_values': ['ALL', 'ANY']}` |
| `fee_holder` | 질문이 가리키는 연회비 구분의 대상. 가족카드 연회비를 명시하면 FAMILY, 본인을 명시하면 PRIMARY, 언급이 없으면 null | `{'allowed_values': ['PRIMARY', 'FAMILY']}` |
| `fee_market` | 질문이 가리키는 연회비 구분의 사용처. 국내전용을 명시하면 DOMESTIC, 해외겸용을 명시하면 OVERSEAS, 언급이 없으면 null | `{'allowed_values': ['OVERSEAS', 'DOMESTIC']}` |
| `fee_min` | 연회비 하한(원 단위 정수 문자열). 이상/부터는 그 금액, 초과는 금액+1. '2만원'은 20000. 모호한 금액('저렴한', '2만원대')이나 언급이 없으면 null | `{'pattern': '^[0-9]+$'}` |
| `fee_max` | 연회비 상한(원 단위 정수 문자열). 이하/까지는 그 금액, 미만은 금액-1, 무료·연회비 없는 카드는 0. 모호한 금액이나 언급이 없으면 null | `{'pattern': '^[0-9]+$'}` |
| `fee_order` | 연회비 정렬 요청. 싼 순·저렴한 순은 ASC, 비싼 순은 DESC, 요청이 없으면 null | `{'allowed_values': ['ASC', 'DESC']}` |
| `extreme_only` | '가장 싼/제일 저렴한/가장 비싼' 카드만 요청하면 YES, 아니면 null | `{'allowed_values': ['YES', 'NO']}` |

### PRODUCT_GUIDE_DOCUMENTS — 카드 상품 안내 문서 조회

카드 상품의 연회비·전월실적 조건과 제외 매출·혜택·대상 카드·발급 로고·가족카드 발급 여부·추천·비교 정보를 카드상품 문서에서 조회

#### CARD_ANNUAL_FEE — 연회비 문의

**현재 처리:** 문서 RAG

특정 카드의 본인·가족, 해외겸용·국내전용 연회비 금액

- 추출 parameter: `rag_query`, `keywords`, `card_names`, `fee_holder`, `fee_market`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/card_annual_fee.md](../prompts/answer-generation/v1/rag/product_guide/card_annual_fee.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### CARD_PERFORMANCE_REQUIREMENT — 전월실적 문의

**현재 처리:** 문서 RAG

특정 카드의 특정 혜택을 받기 위해 필요한 전월 이용실적 금액

- 추출 parameter: `rag_query`, `keywords`, `card_names`, `benefit_keywords`, `benefit_method`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/card_performance_requirement.md](../prompts/answer-generation/v1/rag/product_guide/card_performance_requirement.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### CARD_PERFORMANCE_EXCLUSION — 전월실적 제외 매출 문의

**현재 처리:** 문서 RAG

특정 카드의 전월 이용실적 산정 시 제외되는 매출

- 추출 parameter: `rag_query`, `keywords`, `card_names`, `benefit_keywords`, `benefit_method`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/card_performance_exclusion.md](../prompts/answer-generation/v1/rag/product_guide/card_performance_exclusion.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### CARD_BENEFIT_GUIDE — 카드 혜택 문의

**현재 처리:** 문서 RAG

특정 카드의 전체 혜택 또는 특정 혜택의 할인율·할인 한도·이용 횟수

- 추출 parameter: `rag_query`, `keywords`, `card_names`, `benefit_keywords`, `benefit_method`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/card_benefit_guide.md](../prompts/answer-generation/v1/rag/product_guide/card_benefit_guide.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### BENEFIT_TARGET_CARDS — 대상카드 문의

**현재 처리:** 문서 RAG

특정 혜택이 있는 카드 목록. 연회비 조건이 함께 있으면 함께 적용

- 추출 parameter: `rag_query`, `keywords`, `benefit_keywords`, `benefit_method`, `benefit_match`, `fee_holder`, `fee_market`, `fee_min`, `fee_max`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/benefit_target_cards.md](../prompts/answer-generation/v1/rag/product_guide/benefit_target_cards.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### CARD_BRAND_AVAILABILITY — 로고 문의

**현재 처리:** 문서 RAG

특정 카드를 국내용·VISA·Master·AMEX·UnionPay 등 어떤 로고로 발급할 수 있는지

- 추출 parameter: `rag_query`, `keywords`, `card_names`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/card_brand_availability.md](../prompts/answer-generation/v1/rag/product_guide/card_brand_availability.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### FAMILY_CARD_AVAILABILITY — 가족카드 발급 여부 문의

**현재 처리:** 문서 RAG

특정 카드 상품이 가족카드를 제공하는지

- 추출 parameter: `rag_query`, `keywords`, `card_names`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/family_card_availability.md](../prompts/answer-generation/v1/rag/product_guide/family_card_availability.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### CARD_PRODUCT_GUIDE_SEARCH — 카드 추천·비교·연회비 조건 조회

**현재 처리:** 문서 RAG

여러 카드 비교, 연회비 금액 조건·정렬에 맞는 카드, 혜택과 연회비를 함께 건 추천

- 추출 parameter: `rag_query`, `keywords`, `card_names`, `benefit_keywords`, `benefit_method`, `benefit_match`, `fee_holder`, `fee_market`, `fee_min`, `fee_max`, `fee_order`, `extreme_only`
- 실행 handler: `product_guide.product_guide_card_search()`
- rag_output_handler: `product_guide.product_guide_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/product_guide/card_product_guide_search.md](../prompts/answer-generation/v1/rag/product_guide/card_product_guide_search.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

## TABLET — 활성

- manifest: [prompts/subagents/tablet/v1/manifest.yaml](../prompts/subagents/tablet/v1/manifest.yaml)
- 활성 버전 폴더: `v1`, manifest version: `1.0.1`
- detail 개수: 4
- MCP 도구: `databricks_search_vdb`(TABLET_ISSUE만, FAQ 문서 doc 단위)

### 분류 프롬프트

- [scenarios/01_tablet_issue.md](../prompts/subagents/tablet/v1/scenarios/01_tablet_issue.md)
- [scenarios/02_greeting_message_confirmation.md](../prompts/subagents/tablet/v1/scenarios/02_greeting_message_confirmation.md)
- [scenarios/03_password_management.md](../prompts/subagents/tablet/v1/scenarios/03_password_management.md)
- [system.md](../prompts/subagents/tablet/v1/system.md)

### 파라미터 정의

| 이름 | 설명 | 제약 |
|---|---|---|
| `rag_query` | 마스터 보정 질문에서 태블릿 오류·조작 요청만 분리해 만든 독립적인 문서 검색 질문. 화면 문구와 변경 항목을 유지하고 새로운 원인을 추가하지 않음 | `{}` |
| `keywords` | 태블릿 문서 검색에 사용할 오류 문구·오류코드·화면명·처리 단계·조작 대상 중심의 핵심 키워드 배열 | `{'value_type': 'string_list', 'min_items': 1, 'max_items': 10}` |

### TABLET_SUPPORT_DOCUMENTS — 태블릿 오류 및 접수 조작 안내

태블릿과 카드 접수 업무 화면의 인증·전송·서명·시스템 오류 및 접수 진행 중 카드·기능 변경 방법을 문서에서 조회

#### TABLET_ISSUE — 태블릿 오류 및 접수 조작 안내

**현재 처리:** 문서 RAG

카드 접수 업무 화면의 오류·알림·처리 실패 해결 또는 접수 진행 중 카드·기능 변경 방법 안내

- 추출 parameter: `rag_query`, `keywords`
- 실행 handler: `tablet.tablet_document_search()`
- rag_output_handler: `tablet.tablet_document_rag_output()`
- 스트리밍 정책: `guard_each_chunk`
- 답변 prompt: [rag/tablet/tablet_issue.md](../prompts/answer-generation/v1/rag/tablet/tablet_issue.md)
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

### TABLET_FIXED_GUIDANCE — 태블릿 상태 및 비밀번호 고정 안내

신규 안내 멘트·접수 상태 확인과 비밀번호 변경·초기화 고정 안내

#### GREETING_MESSAGE_CONFIRMATION — 신규 안내 멘트 및 접수 상태 확인

**현재 처리:** 고정답변

접수 완료 멘트의 의미 또는 현재 접수 고객의 실제 신규·기존 상태 확인

- 추출 parameter: 없음
- 기본 고정 문구: 해당 문의는 제가 안내할 수 없습니다. 지점으로 문의 부탁드립니다
- 추천질문 설정: 2개. 표시 여부는 API 결과 조건에 따름.

#### PASSWORD_CHANGE — 태블릿 비밀번호 변경 안내

**현재 처리:** 고정답변

로그인 가능한 상태에서 비밀번호 변경 방법 또는 90일 경과 안내 처리

- 추출 parameter: 없음
- 기본 고정 문구: 비밀번호는 로그인 화면에서 변경할 수 있습니다. 마지막 변경일로부터 90일이 지난 경우에도 로그인 화면의 비밀번호 변경으로 진행해 주세요.
- 추천질문 설정: 1개. 표시 여부는 API 결과 조건에 따름.

#### PASSWORD_RESET — 태블릿 비밀번호 초기화 안내

**현재 처리:** 고정답변

로그인 불가 상태에서 비밀번호 초기화 방법 안내

- 추출 parameter: 없음
- 기본 고정 문구: 비밀번호 초기화는 지점으로 문의 부탁드립니다.
- 유치조직구분코드 10 문구: 비밀번호 초기화는 지점으로 문의 부탁드립니다.
- 유치조직구분코드 12 문구: 비밀번호 초기화는 지점으로 문의 부탁드립니다.
- 유치조직구분코드 13 문구: 로그인 화면에서 '비밀번호 초기화'버튼을 눌러서 진행해주세요
- 추천질문 설정: 1개. 표시 여부는 API 결과 조건에 따름.

## manifest 밖에 남아 있는 registry 연결

아래는 Python에 연결이 남았지만 현재 manifest에서 선택할 수 없는 항목이다. 목록에 있다는 이유로 활성 기능이라고 판단하지 않는다.

| agent/detail | 보존 handler |
|---|---|
| RP / COMPOSITE_CONVERSION_EXCLUDED | `rp.composite_conversion_excluded` |
| RP / COMPOSITE_CONVERSION_SCORE | `rp.composite_conversion_score` |

## 변경 시 동기화 지점

manifest detail·parameter, 분류 Markdown, 고정답변 표, handler registry, answer prompt mapping, action/문서번호/threshold, 추천질문 및 실제 호출부를 함께 대조한다. [유지보수 가이드](09_MAINTENANCE_GUIDE.md)를 따른다.

# 1. 연회비 문의

## CARD_ANNUAL_FEE

### 선택하는 질문

- XX카드 연회비 얼마야?
- XX카드 가족카드 연회비 얼마야?
- XX카드 국내전용 연회비는?
- XX카드 회비 확인 / XX카드 연회비 확인 ("회비"는 연회비다)

### 선택하지 않는 질문

- 연회비 2만원 이하 카드 알려줘 / 연회비 제일 싼 카드
  - 특정 카드가 아니라 연회비 조건으로 카드를 찾으므로 `CARD_PRODUCT_GUIDE_SEARCH`
- 연회비 면제 조건을 고객 개인 실적으로 판단해 줘
  - 고객 개인 실적 조회는 지원하지 않으므로 `UNSUPPORTED`

### 파라미터

- `card_names`: 질문의 카드 상품명.
- `fee_holder`: "가족카드 연회비"면 `FAMILY`, 본인을 명시하면 `PRIMARY`, 언급이 없으면 null.
- `fee_market`: "국내전용"을 명시하면 `DOMESTIC`, "해외겸용"을 명시하면 `OVERSEAS`, 없으면 null.
- `fee_min`, `fee_max`는 이 detail의 파라미터가 아니다(금액 조건 검색이 아니다).

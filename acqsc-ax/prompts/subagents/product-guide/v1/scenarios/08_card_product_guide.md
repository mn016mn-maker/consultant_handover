# 8. 카드 추천·비교·연회비 조건 조회

## CARD_PRODUCT_GUIDE_SEARCH

위 1~7 유형에 해당하지 않는 카드 상품 정보 요청이다.

### 선택하는 질문

- A카드와 B카드 비교해줘 / 두 카드 중 어떤 게 혜택이 좋아?
- 연회비 2만원 이하 카드 알려줘 / 연회비 없는 카드
- 연회비 제일 싼 카드 / 연회비 비싼 순으로 보여줘
- A카드 소개해줘

### 파라미터

- `card_names`: 비교·소개할 카드 상품명들.
- `benefit_keywords`, `benefit_match`: 혜택 조건이 있을 때만.
- 연회비 금액 조건: 이상→`fee_min`, 이하→`fee_max`, 초과→`fee_min`=금액+1,
  미만→`fee_max`=금액-1, 무료→`fee_max`="0". 모호한 금액은 null.
- 가족·국내전용을 명시한 조건이면 `fee_holder`/`fee_market`을 함께 채운다.
- `fee_order`: 싼 순 `ASC`, 비싼 순 `DESC`. "가장 싼/비싼"이면 `extreme_only=YES`도 채운다.

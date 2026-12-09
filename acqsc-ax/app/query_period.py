"""질문의 조회 기간과 출생 날짜를 해석한다."""

import re
from datetime import date
from typing import Any


def extract_birth_parts(query: str) -> tuple[int, int | None, int | None] | None:
    births = {
        (int(year) + (2000 if len(year) == 2 else 0),
         int(month) if month else None, int(day) if day else None)
        for year, month, day in re.findall(
            r"(?<!\d)(\d{4}|\d{2})\s*년\s*(?:(\d{1,2})\s*월\s*(?:(\d{1,2})\s*일\s*)?)?생",
            query,
        )
    }
    return births.pop() if len(births) == 1 else None


def full_age(birth_date: date, reference_date: date) -> int:
    birthday_pending = (reference_date.month, reference_date.day) < (birth_date.month, birth_date.day)
    return reference_date.year - birth_date.year - int(birthday_pending)


_MONTH = re.compile(
    r"(?<!\d)(?:(?P<year>\d{4})\s*년\s*)?(?P<month>1[0-2]|0?[1-9])\s*월"
    r"|(?<!\d)(?P<compact_year>(?:19|20)\d{2})(?P<compact_month>0[1-9]|1[0-2])(?!\d)"
)
_OTHER_PERIOD = re.compile(
    r"\d+\s*(?:년|월|일|개월|분기)|\d{4}[-./]\d|"
    r"오늘|어제|내일|이번\s*(?:달|월|주|분기|해)|지난\s*(?:달|월|주|분기|해)|"
    r"저번\s*(?:달|월|주)|다음\s*(?:달|월|주)|당월|전월|금월|작년|올해|내년|"
    r"최근|현재|지금|요즘|전체\s*기간|기간\s*(?:없이|무관|초기화)|"
    r"연간|상반기|하반기|전년도|금년|전년|지난해|금일|전일|월별|연도별|"
    r"말일|초일|부터|까지|이후|이전|~"
)


def has_period(text: str) -> bool:
    return bool(_MONTH.search(text) or _OTHER_PERIOD.search(text) or _RELATIVE_MONTH.search(text))


def single_month(text: str) -> str | None:
    """범위·상대기간·일자와 섞인 표현은 단일 월로 축약하지 않는다."""
    matches = list(_MONTH.finditer(text))
    if len(matches) != 1 or has_period(_MONTH.sub("", text)):
        return None
    match = matches[0]
    year = match.group("year") or match.group("compact_year")
    month = int(match.group("month") or match.group("compact_month"))
    return f"{year}년 {month}월" if year else f"{month}월"


def active_month(history: list[dict[str, Any]]) -> str | None:
    """최신 질문·답변의 실제 조회월. 같은 요청에서 사용자 명시 월이 우선한다."""
    answers: list[str] = []
    for item in reversed(history):
        role = str(item.get("role", "")).casefold()
        content = str(item.get("content", ""))
        if role == "assistant":
            answers.insert(0, content)
            continue
        if role != "user":
            continue
        if has_period(content):
            explicit = single_month(content)
            if explicit:
                return explicit
            # 비교·범위·기간 해제·기준일은 과거 단일 월로 되돌리지 않는다.
            # 단일 상대 월은 당시 답변으로만 확정하고 현재 시각으로 재계산하지 않는다.
            relative = re.search(
                r"이번\s*(?:달|월)|지난\s*(?:달|월)|저번\s*달|다음\s*(?:달|월)|당월|전월|금월|익월",
                content,
            )
            remainder = content[:relative.start()] + content[relative.end():] if relative else content
            if relative and not has_period(remainder):
                return _answer_month(answers)[1]
            return None
        found, period = _answer_month(answers)
        if found:
            return period
        answers = []
    # 이력이 잘려 assistant 답변만 남았어도 실제 조회월이면 사용할 수 있다.
    return _answer_month(answers)[1]


def _answer_month(answers: list[str]) -> tuple[bool, str | None]:
    """(실제 결과의 기간 근거 존재, 단일 월). 모호한 최신 결과는 회귀를 차단한다."""
    periods: set[str] = set()
    ambiguous = False
    for answer in answers:
        for clause in re.split(r"[\n!?;。]|(?<!\d)\.(?!\d)|(?<!\d),(?!\d)", answer):
            if re.search(r"예시|예를|가령|추천|추정|기본값|시행일|작성일|수정일|지급일|입금일|차감일", clause):
                continue
            if not re.search(r"조회\s*결과|조회된|실적|환산|수수료|미등록|미반영|회입|폐기", clause):
                continue
            if not re.search(r"조회\s*결과|조회된|없습니다|없어요|(?:점|건|원|명)\s*(?:입니다|이에요|예요|$)", clause):
                continue
            if not _MONTH.search(clause):
                continue
            period = single_month(clause)
            if period is None:
                ambiguous = True
            else:
                periods.add(period)
    if ambiguous or len(periods) > 1:
        return True, None
    return bool(periods), next(iter(periods), None)


def month_in_history(period: str, history: list[dict[str, Any]]) -> bool:
    """보정기가 선택한 단일 월이 실제 본문에 있는지만 검증한다. 의미 판정은 보정기가 한다."""
    return any(
        single_month(match.group(0)) == period
        for item in history
        if str(item.get("role", "")).casefold() in {"user", "assistant"}
        for match in _MONTH.finditer(str(item.get("content", "")))
    )


def month_parameter(query: str, today: date) -> str | None:
    period = single_month(query)
    if period is None:
        return None
    match = _MONTH.fullmatch(period)
    assert match is not None
    year = int(match.group("year") or today.year)
    return f"{year:04d}{int(match.group('month')):02d}"


def with_single_month(query: str, period: str) -> str:
    """월만 교체하여 LLM이 복원한 업무 대상·행위는 보존한다."""
    if single_month(query):
        return _MONTH.sub(lambda _: period, query, count=1)
    return f"{period} {query}"


_RELATIVE_MONTH = re.compile(
    r"이번\s*(?:달|월)|이달|당월|금월|저번\s*달|지난\s*(?:달|월)|전월|"
    r"다음\s*(?:달|월)|익월|\bthis\s+month\b|\blast\s+month\b|\bnext\s+month\b|"
    r"这个月|本月|上个月|下个月", re.IGNORECASE,
)


def current_relative_month(query: str, today: date) -> str | None:
    """현재 기준 단일 상대 월의 달력 값. 이력 지칭·범위·다른 기간 혼합은 제외한다.

    질문이 실제 조회인지 정책 용어인지 의미 판정은 LLM이 담당한다. 이 값은
    LLM에 날짜 기준을 제공하고, 이미 절대 월로 변환한 결과를 검산하는 용도다.
    """
    matches = list(_RELATIVE_MONTH.finditer(query))
    if len(matches) != 1:
        return None
    match = matches[0]
    if re.search(r"(?:그|해당|앞서\s*조회한|이전에\s*조회한)\s*$", query[:match.start()]):
        return None
    remainder = query[:match.start()] + query[match.end():]
    if has_period(remainder):
        return None
    token = re.sub(r"\s+", "", match.group()).casefold()
    previous = {"저번달", "지난달", "지난월", "전월", "lastmonth", "上个月"}
    following = {"다음달", "다음월", "익월", "nextmonth", "下个月"}
    offset = -1 if token in previous else 1 if token in following else 0
    year, month = divmod(today.year * 12 + today.month - 1 + offset, 12)
    return f"{year}년 {month + 1}월"

"""함수형 시나리오에서 공유하는 날짜와 문자열 값 변환 helper."""

from datetime import date, timedelta
import html
import re
from html.parser import HTMLParser
from collections.abc import Mapping
from typing import Any

def text(value: Any) -> str:
    return "" if value is None else str(value).strip()


def keyword_list(value: Any, *, fallback_query: str) -> list[str]:
    """서브에이전트 keywords를 정규화하고 누락 시 보정 질문으로 대체한다.

    RAG 검색은 사용자 재입력 Action을 사용하지 않는다. 구조화 출력이 빈 배열인
    경우에도 검색이 중단되지 않도록 보정 질문에서 의미 있는 어절을 추출하고,
    그래도 없으면 보정 질문 전체를 하나의 keyword로 사용한다.
    """

    raw_items: list[Any]
    if isinstance(value, list):
        raw_items = value
    elif isinstance(value, str):
        raw_items = re.split(r"[,|]", value)
    else:
        raw_items = []

    normalized: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        keyword = str(item).strip()
        if not keyword or keyword in seen:
            continue
        seen.add(keyword)
        normalized.append(keyword)
    if normalized:
        return normalized[:10]

    query = str(fallback_query).strip()
    fallback = [
        token
        for token in re.findall(r"[가-힣A-Za-z0-9]{2,}", query)
        if token not in {"알려줘", "해주세요", "궁금해", "문의"}
    ]
    if fallback:
        return list(dict.fromkeys(fallback))[:10]
    return [query] if query else []


def month_value(
    parameters: Mapping[str, Any],
    *,
    today: date,
    default_month: str,
) -> str:
    """유효한 YYYYMM만 사용하고 누락·잘못된 추출값은 기존 월 기본값으로 처리한다."""
    extracted = text(parameters.get("closing_year_month"))
    if (
        re.fullmatch(r"[0-9]{6}", extracted) is not None
        and 1 <= int(extracted[:4]) <= 9999
        and 1 <= int(extracted[4:]) <= 12
    ):
        return extracted
    if default_month == "CURRENT":
        return today.strftime("%Y%m")
    if default_month == "PREVIOUS":
        return (today.replace(day=1) - timedelta(days=1)).strftime("%Y%m")
    raise ValueError(f"지원하지 않는 월 기본값 코드입니다: {default_month}")


def month_and_reference_date(
    parameters: Mapping[str, Any],
    *,
    today: date,
    default_month: str,
) -> tuple[str, str]:
    reference_date = text(parameters.get("reference_date"))
    if reference_date:
        return "", reference_date
    return month_value(
        parameters,
        today=today,
        default_month=default_month,
    ), ""


class _HtmlToMarkdownParser(HTMLParser):
    """검색 본문 HTML을 LLM 입력용 Markdown 텍스트로 단순 변환한다."""

    _BLOCK_TAGS = {"p", "div", "section", "article", "tr", "table", "ul", "ol"}
    _HEADING_LEVELS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._skip_depth = 0

    def _write(self, value: str) -> None:
        if self._cell is not None:
            self._cell.append(value)
        else:
            self.parts.append(value)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if tag in {"script", "style"}:
            self._skip_depth += 1
        elif tag == "br":
            self._write(" " if self._cell is not None else "\n")
        elif tag in self._HEADING_LEVELS:
            self._write("\n\n" + "#" * self._HEADING_LEVELS[tag] + " ")
        elif tag == "li":
            self._write("\n- ")
        elif tag == "tr":
            self._row = []
        elif tag in {"td", "th"}:
            self._cell = []
        elif tag in {"strong", "b"}:
            self._write("**")
        elif tag in self._BLOCK_TAGS:
            self._write("\n")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in {"script", "style"}:
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in {"td", "th"} and self._cell is not None:
            cell = " ".join("".join(self._cell).split()).replace("|", "\\|")
            self._cell = None
            if self._row is not None:
                self._row.append(cell)
        elif tag == "tr" and self._row is not None:
            self.parts.append("\n| " + " | ".join(self._row) + " |")
            self._row = None
        elif tag in self._HEADING_LEVELS:
            self._write("\n")
        elif tag in {"strong", "b"}:
            self._write("**")
        elif tag in self._BLOCK_TAGS:
            self._write("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self._write(data)


def html_to_markdown(value: str) -> str:
    """HTML 검색 본문을 Markdown 텍스트로 바꾸고, HTML이 아니면 그대로 돌려준다."""

    source = str(value or "")
    if not re.search(r"<[A-Za-z/!][^>]*>", source):
        return html.unescape(source).strip()
    parser = _HtmlToMarkdownParser()
    parser.feed(source)
    parser.close()
    converted = "".join(parser.parts)
    converted = re.sub(r"[ \t]+\n", "\n", converted)
    converted = re.sub(r"\n{3,}", "\n\n", converted)
    return converted.strip()

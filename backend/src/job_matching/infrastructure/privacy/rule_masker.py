"""Rule-based PIIMasker for Korean résumés and portfolios (WBS 4.5).

Masks, in this order:
- the applicant's name (from Application; also with spaces between syllables)
- resident registration numbers, phone numbers, e-mail addresses
- the value of labelled personal fields: 이름 · 성명 · 생년월일 · 생일 · 나이 ·
  연령 · 성별 · 주소 · 거주지 · 국적 · 병역 · 혼인 · 결혼 · 가족 · 종교

Each match becomes a fixed token ([이름], [연락처] …), so the evaluator still
sees that the field was there. Career dates, company names and links are kept:
they are evidence. The masker never logs or returns what it removed.

ponytail: rules only. A name or address written without a label and not equal
to Application.name is not caught; the residual check list is in
guides/architecture-guide.md §7.
"""

import re

from job_matching.domain.state import DocKind

_RRN = re.compile(r"(?<!\d)\d{6}\s*-\s*[1-8]\d{6}(?!\d)")
_PHONE = re.compile(
    r"(?<![\d+])(?:\+82[\s.-]?(?:\(0\))?\s?1\d|0(?:1\d|2|[3-6]\d|70))"
    r"[\s.)-]{0,2}\d{3,4}[\s.-]?\d{4}(?!\d)"
)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_FIELDS = (
    "이름|성명|생년월일|생일|나이|연령|성별|주소|현주소|거주지|국적|병역|"
    "혼인|결혼|가족관계|가족|종교"
)
# Fields whose label is often followed by a space only ("생년월일 1995.01.01").
# Only at the start of a line or a table cell, so prose ("가족 중심의 문화") stays.
_SPACED_FIELDS = "생년월일|생일|나이|연령|성별|주소|현주소|거주지|국적|병역"
# The value runs to the end of the line or to the next table cell.
_LABELLED = re.compile(
    rf"(?P<label>(?:^|(?<=[\s|(\[]))(?:{_FIELDS}))"
    r"(?P<sep>\s*[:：]\s*|\s*\|\s*)"
    r"(?P<value>[^|\n]+)",
    re.MULTILINE,
)
_SPACED = re.compile(
    rf"(?P<label>(?:^|(?<=\|))[ \t]*(?:{_SPACED_FIELDS}))"
    r"(?P<sep>[ \t]+)"
    r"(?P<value>[^|\n:：]+)",
    re.MULTILINE,
)
_ADDRESS_WORD = re.compile(r"\S+(?:시|도|구|군|읍|면|동|로|길)(?=\s|\d|$)")


def _looks_like_value(label: str, value: str) -> bool:
    """Space-separated form only: is this a data value or the start of prose?"""
    value = value.strip()
    if label in ("생년월일", "생일", "나이", "연령"):
        return any(c.isdigit() for c in value) and len(value) <= 20
    if label == "성별":
        return len(value) <= 3
    if label in ("주소", "현주소", "거주지"):
        return bool(_ADDRESS_WORD.search(value))
    return len(value) <= 12  # 국적 · 병역


TOKENS = {
    "name": "[이름]",
    "rrn": "[주민번호]",
    "phone": "[연락처]",
    "email": "[이메일]",
    "field": "[가림]",
}


def _name_pattern(name: str) -> re.Pattern[str] | None:
    syllables = [c for c in name if not c.isspace()]
    if len(syllables) < 2:
        return None  # a one-character "name" would mask ordinary words
    return re.compile(r"\s*".join(map(re.escape, syllables)))


class RuleBasedMasker:
    """PIIMasker. Pure text in, masked text out; no network, no state."""

    async def mask(self, text: str, *, kind: DocKind, applicant_name: str) -> str:
        return mask_text(text, applicant_name)


def mask_text(text: str, applicant_name: str) -> str:
    if pattern := _name_pattern(applicant_name):
        text = pattern.sub(TOKENS["name"], text)
    text = _RRN.sub(TOKENS["rrn"], text)
    text = _EMAIL.sub(TOKENS["email"], text)
    text = _PHONE.sub(TOKENS["phone"], text)

    def field(m: re.Match[str]) -> str:
        value = m.group("value")
        if value.strip() in TOKENS.values():
            return m.group(0)  # already masked (e.g. 이름: [이름])
        trail = value[len(value.rstrip()) :]
        return f"{m.group('label')}{m.group('sep')}{TOKENS['field']}{trail}"

    def spaced(m: re.Match[str]) -> str:
        if not _looks_like_value(m.group("label").strip(" \t|"), m.group("value")):
            return m.group(0)
        return field(m)

    return _SPACED.sub(spaced, _LABELLED.sub(field, text))

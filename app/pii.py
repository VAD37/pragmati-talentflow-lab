"""PII redaction for everything that leaves our VPC for the LLM.

Two kinds of personal data, handled differently:

* Direct identifiers (national ID / CCCD, phone, email, street address, tax ID / MST, bank account,
  labelled names, social profile links) are replaced with a typed token such as ``[REDACTED_PHONE]``,
  so the model still sees that the field existed.
* Protected demographics (date of birth, age, marital status, children, religion, gender, ethnicity,
  place of birth, height/weight, health) are dropped entirely: the scorer must not see them at all.

Signal the scorer needs (skills, years of experience, employment year ranges such as ``2020 - 2026``)
is left alone. Full dates outside a date-of-birth field are reduced to their year.
"""
from __future__ import annotations

import re

# A field value runs to the next field separator or end of line.
_FIELD_END = r"[^|\n]*"
# Where a labelled field may start: line start or after a field separator / bullet.
_FIELD_START = r"(?:(?<=^)|(?<=[|•;\n\t])|(?<=\|\s)|(?<=^\s)|(?<=\.\s)|(?<=,\s))"
_SEP = r"\s*[:：\-–]?\s*"

_DEMOGRAPHIC_LABELS = [
    r"ngày\s*(?:tháng\s*năm\s*)?sinh", r"năm\s*sinh", r"sinh\s*ngày", r"sinh\s*năm", r"nơi\s*sinh", r"quê\s*quán",
    r"date\s*of\s*birth", r"birth\s*date", r"birthday", r"d\.?o\.?b\.?", r"born", r"place\s*of\s*birth",
    r"tuổi", r"age",
    r"tình\s*trạng\s*hôn\s*nhân", r"hôn\s*nhân", r"marital\s*status", r"số\s*con", r"children", r"dependents",
    r"tôn\s*giáo", r"religion", r"giới\s*tính", r"gender", r"sex", r"dân\s*tộc", r"ethnicity", r"race",
    r"chiều\s*cao", r"cân\s*nặng", r"height", r"weight", r"sức\s*khỏe", r"health\s*status",
]
_DEMOGRAPHIC_RE = re.compile(
    _FIELD_START + r"\s*(?:" + "|".join(_DEMOGRAPHIC_LABELS) + r")\s*[:：]" + _FIELD_END, re.I | re.M)
# DOB written without a colon: "Ngày sinh 12/04/1989", "Born 1989"
_DOB_NOCOLON_RE = re.compile(
    r"(?:ngày\s*sinh|năm\s*sinh|sinh\s*ngày|sinh\s*năm|date\s*of\s*birth|d\.?o\.?b\.?|born(?:\s*(?:on|in))?)\s*"
    r"(?:\d{1,2}\s*[/.\-]\s*)?(?:\d{1,2}\s*[/.\-]\s*)?(?:19|20)\d{2}", re.I)
# Free-text marital status / children without a label.
_MARITAL_RE = re.compile(
    r"(?:đã\s*kết\s*hôn|chưa\s*kết\s*hôn|độc\s*thân|ly\s*hôn|ly\s*dị|\bmarried\b|\bdivorced\b|\bwidowed\b)"
    r"(?:\s*,?\s*(?:có\s*)?\d+\s*(?:con|children|kids?)\b)?", re.I)
_CHILDREN_RE = re.compile(r"(?:\bcó\s*)?\b\d+\s*(?:con\b|children\b|kids\b)", re.I)

_NAME_RE = re.compile(_FIELD_START + r"\s*(?:họ\s*(?:và\s*)?tên|full\s*name|tên)\s*[:：]" + _FIELD_END, re.I | re.M)
_ADDRESS_LABEL_RE = re.compile(
    _FIELD_START + r"\s*(?:địa\s*chỉ(?:\s*(?:liên\s*hệ|thường\s*trú|tạm\s*trú|nhà))?|nơi\s*ở(?:\s*hiện\s*(?:tại|nay))?|"
    r"chỗ\s*ở|thường\s*trú|tạm\s*trú|hộ\s*khẩu|home\s*address|address|residence)\s*[:：]" + _FIELD_END,
    re.I | re.M)
_ADMIN_UNIT = r"(?:P\.|Q\.|Phường|Quận|Huyện|Xã|TP\.?|Thành\s*phố|Tỉnh|District|Ward|City|Dist\.)"
# Unlabelled street address: house number (45, 12A, 102/7) + street name + ", <ward/district/city>".
_ADDRESS_FREE_RE = re.compile(
    r"\b(?:số\s*(?:nhà\s*)?)?\d{1,4}[A-Za-z]?(?:/\d{1,4}[A-Za-z]?)*\s+"
    r"(?:(?:đường|phố|ngõ|hẻm|ngách|kiệt|street|st\.?|road|rd\.?)\s+)?"
    r"[A-ZÀ-ỸĐ][\wÀ-ỹ]*(?:\s+[A-ZÀ-ỸĐ0-9][\wÀ-ỹ]*){0,5}\s*,\s*" + _ADMIN_UNIT + r"[^|\n]*")
_ADDRESS_STREET_RE = re.compile(
    r"\b\d{1,4}[A-Za-z]?(?:/\d{1,4}[A-Za-z]?)*\s+(?:đường|phố|ngõ|hẻm|ngách|street|road)\s+[^|\n,]+", re.I)

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PROFILE_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:facebook\.com|fb\.com|linkedin\.com/in|zalo\.me)/[\w./%-]+", re.I)

_D = r"\d(?:[ .\-]?\d)"
# Labelled identifiers: label then a number (separators allowed).
_LABELLED_IDS = [
    (re.compile(r"(?:CCCD|CMND|CMT|căn\s*cước(?:\s*công\s*dân)?|chứng\s*minh(?:\s*nhân\s*dân)?|"
                r"national\s*id|citizen\s*id|id\s*(?:card|no\.?|number)|passport(?:\s*no\.?)?|hộ\s*chiếu)"
                r"(\s*(?:số|no\.?|#)?\s*[:：]?\s*)[A-Z]?\d(?:[ .\-]?\d){5,15}", re.I), "[REDACTED_NATIONAL_ID]"),
    (re.compile(r"(?:MST|mã\s*số\s*thuế|tax\s*(?:id|code|no\.?|number)|TIN)"
                r"(\s*(?:số|no\.?|#)?\s*[:：]?\s*)\d(?:[ .\-]?\d){7,15}", re.I), "[REDACTED_TAX_ID]"),
    (re.compile(r"(?:STK|số\s*tài\s*khoản|tài\s*khoản(?:\s*ngân\s*hàng)?|acct\.?|account(?:\s*(?:no\.?|number))?|"
                r"a/c|bank\s*account|IBAN)"
                r"(\s*(?:số|no\.?|#)?\s*[:：]?\s*)\d(?:[ .\-]?\d){5,22}", re.I), "[REDACTED_BANK_ACCOUNT]"),
    (re.compile(r"(?:SĐT|SDT|ĐT|điện\s*thoại|di\s*động|phone|mobile|tel\.?|hotline|zalo|whatsapp|cell)"
                r"(\s*(?:số|no\.?|#)?\s*[:：]?\s*)\+?\(?\d[\d ().\-]{6,18}\d", re.I), "[REDACTED_PHONE]"),
]
# VN phone numbers: +84 / 0084 / (84) / 0 prefix, 9-10 more digits, single space/dot/dash separators.
_PHONE_RE = re.compile(
    r"(?<![\w+])(?:(?:\+|00)\s?84|\(\+?84\))[\s.\-]?(?:\(0\))?\s?\d(?:[\s.\-]?\d){7,9}(?![\w])"
    r"|(?<![\w.+\-/])0\d(?:[\s.\-]?\d){7,9}(?![\w])")
# Any other long digit run (9+ digits, single separators allowed) is an identifier of some kind.
_DIGITS_RE = re.compile(r"(?<![\w.\-/])\d(?:[ .\-]?\d){8,}(?![\w])")
_YEAR = re.compile(r"(?:19|20)\d{2}")
_FULL_DATE_RE = re.compile(r"\b(\d{1,2})\s*([/.\-])\s*(\d{1,2})\s*\2\s*((?:19|20)\d{2})\b")


def _digits_token(m: re.Match) -> str:
    text = m.group(0)
    groups = re.split(r"[ .\-]", text)
    if len(groups) > 1 and all(_YEAR.fullmatch(g) for g in groups):
        return text  # a list of years ("2019 2020 2021") is not an identifier
    n = sum(c.isdigit() for c in text)
    if n >= 13:
        return "[REDACTED_BANK_ACCOUNT]"
    if n == 12:
        return "[REDACTED_NATIONAL_ID]"
    if n == 10 and text[0] != "0":
        return "[REDACTED_TAX_ID]"
    return "[REDACTED_ID]"


def _labelled(token: str):
    def repl(m: re.Match) -> str:
        whole = m.group(0)
        label_end = m.start(1) - m.start(0) + len(m.group(1))
        return whole[:label_end] + token
    return repl


def _tidy(text: str) -> str:
    # collapse separators left behind by dropped fields: "a |  | b" -> "a | b", leading/trailing "|"
    text = re.sub(r"(?:\|\s*){2,}", "| ", text)
    text = re.sub(r"(?m)^[ \t]*\|[ \t]*", "", text)
    text = re.sub(r"(?m)[ \t]*\|[ \t]*$", "", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"(?m)[ \t]+$", "", text)
    return text


def redact(text: str) -> str:
    """Return text with direct identifiers tokenised and protected demographics removed."""
    if not text:
        return text
    out = text
    # protected demographics: drop entirely
    out = _DEMOGRAPHIC_RE.sub("", out)
    out = _DOB_NOCOLON_RE.sub("", out)
    out = _MARITAL_RE.sub("", out)
    out = _CHILDREN_RE.sub("", out)
    # labelled fields
    out = _NAME_RE.sub(lambda m: re.sub(r"[:：].*", ": [REDACTED_NAME]", m.group(0), flags=re.S), out)
    out = _ADDRESS_LABEL_RE.sub(lambda m: re.sub(r"[:：].*", ": [REDACTED_ADDRESS]", m.group(0), flags=re.S), out)
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = _PROFILE_RE.sub("[REDACTED_PROFILE_URL]", out)
    for pattern, token in _LABELLED_IDS:
        out = pattern.sub(_labelled(token), out)
    out = _ADDRESS_FREE_RE.sub("[REDACTED_ADDRESS]", out)
    out = _ADDRESS_STREET_RE.sub("[REDACTED_ADDRESS]", out)
    # unlabelled numbers: phones, then any remaining long digit runs (longest-first by construction:
    # each match is a maximal run, so a 13-digit account is never split into 10/12-digit pieces)
    out = _PHONE_RE.sub("[REDACTED_PHONE]", out)
    out = _DIGITS_RE.sub(_digits_token, out)
    # full dates outside a DOB field keep only the year (employment spans still read "2019 - 2024")
    out = _FULL_DATE_RE.sub(lambda m: m.group(4), out)
    return _tidy(out)


def redact_messages(messages: list[dict]) -> list[dict]:
    """Redact the content of every message (system, user, assistant) before it leaves for the LLM."""
    redacted = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            msg = {**msg, "content": redact(content)}
        elif isinstance(content, list):  # OpenAI content parts
            msg = {**msg, "content": [
                {**p, "text": redact(p["text"])} if isinstance(p, dict) and isinstance(p.get("text"), str) else p
                for p in content
            ]}
        redacted.append(msg)
    return redacted

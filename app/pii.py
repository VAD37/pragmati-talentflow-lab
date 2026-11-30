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
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|"
          r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?|tháng\s*\d{1,2})\.?")
# A birth date in any common shape: 03/05/1990, 1990-05-03, 3 May 1990, May 3, 1990, 1990, '90, 90.
_BIRTH_DATE = (r"(?:(?:19|20)\d{2}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{1,2}"
               r"|(?:\d{1,2}\s*[/.\-]\s*){1,2}(?:(?:19|20)\d{2}|\d{2})\b"
               r"|(?:\d{1,2}\s+)?" + _MONTH + r"\s*(?:\d{1,2}\s*,?\s*)?(?:(?:19|20)\d{2}|\d{2})\b"
               r"|(?:19|20)\d{2}\b|'?\d{2}\b)")
# DOB written without a colon: "Ngày sinh 12/04/1989", "Born 1989", "DOB 1990-05-03", "sinh năm 90"
_DOB_NOCOLON_RE = re.compile(
    r"(?<!\w)(?:ngày\s*(?:tháng\s*năm\s*)?sinh|năm\s*sinh|sinh\s*ngày|sinh\s*năm|sinh\s*vào(?:\s*năm)?|"
    r"date\s*of\s*birth|birth\s*date|d\.?o\.?b\.?|born(?:\s*(?:on|in))?)\s*[:：\-–]?\s*" + _BIRTH_DATE, re.I)
# Free-text demographics without a label colon. Each match is dropped entirely.
_RELIGIONS = (r"phật\s*giáo|công\s*giáo|thiên\s*chúa\s*giáo|tin\s*lành|hồi\s*giáo|cao\s*đài|ho[àa]\s*hảo|"
              r"đạo\s*phật|đạo\s*thiên\s*chúa|không\s*tôn\s*giáo|buddhis[mt]|catholic(?:ism)?|christian(?:ity)?|"
              r"protestant|muslim|islam(?:ic)?|hindu(?:ism)?|jewish|judaism|atheist|agnostic")
_ETHNICITIES = r"kinh|tày|thái|mường|khmer|hoa|nùng|h.?mông|dao|gia\s*rai|ê\s*đê|chăm|ba\s*na|xơ\s*đăng|sán\s*chay"
_NUM_WORD = r"(?:\d{1,2}|one|two|three|four|five|six|một|hai|ba|bốn|năm|sáu)"
_FREE_DEMOGRAPHIC_RES = [
    # gender: "Giới tính Nữ", "Gender Male", "Female", "nữ giới"
    re.compile(r"(?<!\w)(?:giới\s*tính|gender|sex)\s*[:：\-–]?\s*(?:nam|nữ|male|female|khác|other|m|f)(?!\w)", re.I),
    re.compile(r"(?<!\w)(?:female|male|nữ\s*giới|nam\s*giới)(?!\w)", re.I),
    # age: "35 tuổi", "35 years old", "Age 35", "aged 35", "Tuổi 35"
    re.compile(r"(?<!\w)\d{1,2}\s*tuổi(?!\w)", re.I),
    re.compile(r"(?<!\w)\d{1,2}\s*-?\s*(?:years?|yrs?)\s*-?\s*old(?!\w)", re.I),
    re.compile(r"(?<!\w)(?:aged?|tuổi)\s*[:：\-–]?\s*\d{1,2}(?:\s*[-–]\s*\d{1,2})?(?!\w)", re.I),
    # religion: "Phật giáo", "Tôn giáo Công giáo", "Buddhist"
    re.compile(r"(?<!\w)(?:(?:tôn\s*giáo|religion)\s*[:：\-–]?\s*)?(?:" + _RELIGIONS + r")(?!\w)", re.I),
    # ethnicity: "dân tộc Kinh", "Ethnicity Kinh"
    re.compile(r"(?<!\w)(?:dân\s*tộc|ethnicity)\s*[:：\-–]?\s*(?:" + _ETHNICITIES + r")(?!\w)", re.I),
    # marital / family status said in words
    re.compile(r"(?<!\w)(?:marital\s*status|tình\s*trạng\s*hôn\s*nhân)\s*[:：\-–]?\s*"
               r"(?:single|married|divorced|widowed|độc\s*thân|đã\s*kết\s*hôn|ly\s*hôn|ly\s*dị)(?!\w)", re.I),
    re.compile(r"(?<!\w)(?:đã\s*lập\s*gia\s*đình|đã\s*có\s*gia\s*đình|có\s*gia\s*đình)(?!\w)", re.I),
    re.compile(r"(?<!\w)(?:mother|father|mom|dad|mẹ|bố|cha)\s+(?:of|của)\s+" + _NUM_WORD + r"(?!\w)", re.I),
    re.compile(r"(?<!\w)(?:with\s+|có\s+)?" + _NUM_WORD +
               r"\s+(?:con(?:\s*(?:nhỏ|trai|gái))?|children|child|kids?|daughters?|sons?)(?!\w)", re.I),
    re.compile(r"(?<!\w)(?:pregnant|mang\s*thai|có\s*thai)(?!\w)", re.I),
]
# Free-text marital status / children without a label.
_MARITAL_RE = re.compile(
    r"(?:đã\s*kết\s*hôn|chưa\s*kết\s*hôn|độc\s*thân|ly\s*hôn|ly\s*dị|\bmarried\b|\bdivorced\b|\bwidowed\b)"
    r"(?:\s*,?\s*(?:có\s*)?\d+\s*(?:con|children|kids?)\b)?", re.I)
_CHILDREN_RE = re.compile(r"(?:\bcó\s*)?\b\d+\s*(?:con\b|children\b|kids\b)", re.I)

_NAME_RE = re.compile(
    _FIELD_START + r"\s*(?:họ\s*(?:và\s*)?tên|tên\s*ứng\s*viên|full\s*name|candidate(?:'s)?\s*name|"
    r"(?:first|last|given|family)\s*name|surname|name|tên)\s*[:：]" + _FIELD_END, re.I | re.M)
# Address label, with a colon or without one ("Địa chỉ thường trú tại 45 ...", "Address 12 ...").
_ADDRESS_LABEL_TAIL = r"(?:\s*[:：]|\s+(?:tại|ở|là|at)(?!\w)|(?=\s+(?:số\s*)?\d))"
_ADDRESS_LABEL_RE = re.compile(
    _FIELD_START + r"(\s*(?:địa\s*chỉ(?:\s*(?:liên\s*hệ|thường\s*trú|tạm\s*trú|nhà))?|nơi\s*ở(?:\s*hiện\s*(?:tại|nay))?|"
    r"chỗ\s*ở|thường\s*trú|tạm\s*trú|hộ\s*khẩu|home\s*address|address|residence))" + _ADDRESS_LABEL_TAIL + _FIELD_END,
    re.I | re.M)
# "Sống tại 12 Lê Lợi Q1", "lives at 5 Main St": a living verb followed by a house number.
_ADDRESS_LIVING_RE = re.compile(
    r"(?<!\w)((?:hiện\s*)?(?:sống|cư\s*trú|ở|lives?|living|resides?|residing)\s+(?:tại|ở|in|at)\s+)"
    r"(?:số\s*(?:nhà\s*)?)?\d{1,5}[A-Za-z]?(?:/\d{1,4}[A-Za-z]?)*\s+[^|\n]*", re.I)
# House number that is not a year and not a quantity ("2019 Joined", "5 Years Go").
_HOUSE_NO = r"(?!(?:19|20)\d{2}\b)\d{1,5}[A-Za-z]?(?:/\d{1,4}[A-Za-z]?)*(?!\s*(?i:\+|years?\b|yrs?\b|năm\b|tháng\b|months?\b))"
_ADMIN_UNIT = (r"(?:P\.|Q\.|Phường|Quận|Huyện|Xã|TP\.?|Thành\s*phố|Tỉnh|District|Ward|City|Dist\.|"
               r"Hà\s*Nội|Hồ\s*Chí\s*Minh|Sài\s*Gòn|Đà\s*Nẵng|Hải\s*Phòng|Cần\s*Thơ|Hanoi|Ha\s*Noi|Saigon|HCMC)")
# Unlabelled street address: house number (45, 12A, 102/7) + street name + up to two more ", Name" parts
# + ", <ward/district/city>".
_ADDRESS_FREE_RE = re.compile(
    r"\b(?:số\s*(?:nhà\s*)?)?" + _HOUSE_NO + r"\s+"
    r"(?:(?:đường|phố|ngõ|hẻm|ngách|kiệt|street|st\.?|road|rd\.?)\s+)?"
    r"[A-ZÀ-ỸĐ][\wÀ-ỹ]*(?:\s+[A-ZÀ-ỸĐ0-9][\wÀ-ỹ]*){0,5}"
    r"(?:\s*,\s*[A-ZÀ-ỸĐ][\wÀ-ỹ]*(?:\s+[A-ZÀ-ỸĐ][\wÀ-ỹ]*){0,3}){0,2}\s*,\s*" + _ADMIN_UNIT + r"[^|\n]*")
_ADDRESS_STREET_RE = re.compile(
    r"\b\d{1,4}[A-Za-z]?(?:/\d{1,4}[A-Za-z]?)*\s+(?:đường|phố|ngõ|hẻm|ngách|street|road)\s+[^|\n,]+", re.I)
# English-order street: "221B Baker Street London", "5 Main St, Springfield"
_ADDRESS_EN_RE = re.compile(
    r"\b" + _HOUSE_NO + r"\s+(?:[A-Z][\w'’-]*\s+){1,4}"
    r"(?:Street|St\.?|Road|Rd\.?|Avenue|Ave\.?|Lane|Ln\.?|Boulevard|Blvd\.?|Drive|Dr\.?|Way|Place|Pl\.?|"
    r"Court|Ct\.?|Square|Sq\.?|Terrace|Close|Crescent|Highway|Hwy\.?)(?!\w)"
    r"(?:[ \t]*,?[ \t]*[A-Z0-9][\w'’-]*(?:[ \t]+[A-Z0-9][\w'’-]*)*)*")

_EMAIL_RE = re.compile(r"[\w.+-]+\s*[@＠]\s*[\w-]+(?:\s*\.\s*[\w-]+)+")
# Obfuscated: "john(at)gmail(dot)com", "john [at] gmail [dot] com", "john at gmail dot com"
_OB_AT = r"\s*[(\[{<]\s*(?:at|a|@)\s*[)\]}>]\s*"
_OB_DOT = r"(?:\s*[(\[{<]\s*(?:dot|chấm|\.)\s*[)\]}>]\s*|\s+(?:dot|chấm)\s+)"
_EMAIL_OBFUSCATED_RES = [
    re.compile(r"[\w.+-]+" + _OB_AT + r"[\w-]+(?:(?:" + _OB_DOT + r"|\.)[\w-]+)+", re.I),
    re.compile(r"[\w.+-]+\s+(?:at|a\s*còng)\s+[\w-]+(?:" + _OB_DOT + r"[\w-]+)+", re.I),
]
_PROFILE_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:facebook\.com|fb\.com|linkedin\.com/in|zalo\.me)/[\w./%-]+", re.I)

_D = r"\d(?:[ .\-]?\d)"
_BANKS = (r"Vietcombank|VCB|Techcombank|TCB|BIDV|Agribank|VPBank|MB\s*Bank|ACB|Sacombank|VietinBank|TPBank|"
          r"HDBank|VIB|SHB|SeABank|OCB|MSB|Eximbank|LienVietPostBank|LPBank|Nam\s*A\s*Bank|Bac\s*A\s*Bank|"
          r"ABBANK|Kienlongbank|PVcomBank|SCB|Vietbank|BaoViet\s*Bank|Timo")
# Labels end at a non-letter: "tel" must not fire inside "Intel" or "Hotel".
_LABEL_END = r"(?![^\W\d_])"
# Labelled identifiers: label then a number (separators allowed). Group 1 is everything between label and value.
_LABELLED_IDS = [
    (re.compile(r"(?<!\w)(?:CCCD|CMND|CMT|căn\s*cước(?:\s*công\s*dân)?|chứng\s*minh(?:\s*nhân\s*dân)?|"
                r"national\s*id|citizen\s*id|id\s*(?:card|no\.?|number)|passport(?:\s*no\.?)?|hộ\s*chiếu)" + _LABEL_END +
                r"(\s*(?:số|no\.?|#)?\s*[:：]?\s*)[A-Z]?\d(?:[ .\-]?\d){5,15}", re.I), "[REDACTED_NATIONAL_ID]"),
    (re.compile(r"(?<!\w)(?:MST|mã\s*số\s*thuế|tax\s*(?:id|code|no\.?|number)|TIN)" + _LABEL_END +
                r"(\s*(?:số|no\.?|#)?\s*[:：]?\s*)\d(?:[ .\-]?\d){7,15}", re.I), "[REDACTED_TAX_ID]"),
    # "STK: 1903 4567 8901 23", "TK Vietcombank: 0071 0001 23456": the whole labelled digit-group run is one account
    (re.compile(r"(?<!\w)(?:STK|TK|số\s*tài\s*khoản|tài\s*khoản(?:\s*ngân\s*hàng)?|acct\.?|account(?:\s*(?:no\.?|number))?|"
                r"a/c|bank\s*account|IBAN|" + _BANKS + r")" + _LABEL_END +
                r"((?:\s+(?:ngân\s*hàng\s+)?(?:" + _BANKS + r"|[A-Z]\w*bank))?\s*(?:số|no\.?|#)?\s*[:：\-–]?\s*)"
                r"\d(?:[ .\-]?\d){5,22}(?!\w)", re.I), "[REDACTED_BANK_ACCOUNT]"),
    (re.compile(r"(?<!\w)(?:SĐT|SDT|ĐT|điện\s*thoại|di\s*động|telephone|phone|mobile|tel\.?|hotline|zalo|whatsapp|"
                r"viber|cell)" + _LABEL_END +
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
_ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})\s*([/.\-])\s*\d{1,2}\s*\2\s*\d{1,2}\b")
# A value that is only years ("2019 - 2024", "2015-2018") is an employment span, never an identifier.
_YEAR_SPAN_RE = re.compile(r"(?:19|20)\d{2}(?:\s*[-–/.,]?\s*(?:19|20)\d{2})*")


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
        if _YEAR_SPAN_RE.fullmatch(whole[label_end:].strip(" ()")):
            return whole  # "Zalo 2019 - 2024": an employer and a year range, not a phone number
        return whole[:label_end] + token
    return repl


def _address_label(m: re.Match) -> str:
    return m.group(0)[:m.end(1) - m.start(0)] + ": [REDACTED_ADDRESS]"


def _tidy(text: str) -> str:
    # collapse separators left behind by dropped fields: "a |  | b" -> "a | b", leading/trailing "|"
    text = re.sub(r"(?:\|\s*){2,}", "| ", text)
    text = re.sub(r"(?m)^[ \t]*\|[ \t]*", "", text)
    text = re.sub(r"(?m)[ \t]*\|[ \t]*$", "", text)
    # dangling commas left by dropped free-text demographics: "Nữ, 35 tuổi, Go" -> ", , Go" -> "Go"
    text = re.sub(r"[ \t]*,(?:[ \t]*,)+", ",", text)
    text = re.sub(r"(?m)^[ \t]*,[ \t]*", "", text)
    text = re.sub(r"(?m)[ \t]*,[ \t]*$", "", text)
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
    for pattern in _FREE_DEMOGRAPHIC_RES:
        out = pattern.sub("", out)
    # labelled fields
    out = _NAME_RE.sub(lambda m: re.sub(r"[:：].*", ": [REDACTED_NAME]", m.group(0), flags=re.S), out)
    out = _ADDRESS_LABEL_RE.sub(_address_label, out)
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    for pattern in _EMAIL_OBFUSCATED_RES:
        out = pattern.sub("[REDACTED_EMAIL]", out)
    out = _PROFILE_RE.sub("[REDACTED_PROFILE_URL]", out)
    for pattern, token in _LABELLED_IDS:
        out = pattern.sub(_labelled(token), out)
    out = _ADDRESS_LIVING_RE.sub(lambda m: m.group(1) + "[REDACTED_ADDRESS]", out)
    out = _ADDRESS_FREE_RE.sub("[REDACTED_ADDRESS]", out)
    out = _ADDRESS_STREET_RE.sub("[REDACTED_ADDRESS]", out)
    out = _ADDRESS_EN_RE.sub("[REDACTED_ADDRESS]", out)
    # unlabelled numbers: phones, then any remaining long digit runs (longest-first by construction:
    # each match is a maximal run, so a 13-digit account is never split into 10/12-digit pieces)
    out = _PHONE_RE.sub("[REDACTED_PHONE]", out)
    out = _DIGITS_RE.sub(_digits_token, out)
    # full dates outside a DOB field keep only the year (employment spans still read "2019 - 2024")
    out = _FULL_DATE_RE.sub(lambda m: m.group(4), out)
    out = _ISO_DATE_RE.sub(lambda m: m.group(1), out)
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

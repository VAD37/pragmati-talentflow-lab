"""Unit tests for PII redaction (pure, no database or LLM)."""
from app import pii


def test_direct_identifiers_are_tokenised():
    text = ("Họ tên: Trần Văn A | CCCD: 012345678901 | SĐT: 0912 345 678 | Email: a.tran@example.com | "
            "Địa chỉ: 12 Lê Lợi, Q1, TP.HCM")
    out = pii.redact(text)
    for value in ["012345678901", "0912 345 678", "a.tran@example.com", "12 Lê Lợi", "Trần Văn A"]:
        assert value not in out
    for token in ["[REDACTED_NATIONAL_ID]", "[REDACTED_PHONE]", "[REDACTED_EMAIL]", "[REDACTED_ADDRESS]"]:
        assert token in out


def test_vn_phone_formats():
    for phone in ["0987654321", "+84 987 654 321", "+84987654321", "098.765.4321", "(+84) 987-654-321", "0084 987654321",
                  "028 3822 1234"]:
        out = pii.redact(f"Liên hệ {phone} giờ hành chính")
        assert "[REDACTED_PHONE]" in out, (phone, out)
        assert not any(ch.isdigit() for ch in out), (phone, out)


def test_bank_account_not_split_into_smaller_ids():
    out = pii.redact("Acct 1234567890123 and STK: 1903 4567 8901 23")
    assert out.count("[REDACTED_BANK_ACCOUNT]") == 2
    assert not any(ch.isdigit() for ch in out)


def test_tax_id_labelled_and_unlabelled():
    assert "[REDACTED_TAX_ID]" in pii.redact("Mã số thuế: 0101234567-001")
    out = pii.redact("MST 3012345678")
    assert "3012345678" not in out


def test_unlabelled_street_address():
    out = pii.redact("Sống tại 102/7 Nguyễn Trãi, Phường 3, Quận 5")
    assert "Nguyễn Trãi" not in out and "[REDACTED_ADDRESS]" in out


def test_protected_demographics_dropped_entirely():
    text = "Ngày sinh: 03/05/1990 | Tình trạng hôn nhân: Đã kết hôn, 2 con | Tôn giáo: Công giáo | Giới tính: Nữ\n8 năm kinh nghiệm"
    out = pii.redact(text)
    for word in ["1990", "hôn nhân", "kết hôn", "2 con", "Công giáo", "Nữ", "Ngày sinh"]:
        assert word not in out
    assert "8 năm kinh nghiệm" in out


def test_dob_without_colon():
    assert "1991" not in pii.redact("Born 1991 in Hue. Date of birth 01/02/1991")


def test_scoring_signal_is_kept():
    text = ("6 năm Quản trị Rủi ro Tín dụng. 2020 - 2026 Credit risk, Ngân hàng TMCP. 5+ yrs Go, Kafka 3.6.1. "
            "Led 12 engineers. 2017-2019 QA. Awards 2019 2020 2021.")
    assert pii.redact(text) == text


def test_full_dates_reduced_to_year():
    assert pii.redact("Worked 01/03/2019 - 30/06/2024 at X") == "Worked 2019 - 2024 at X"


def test_redact_messages_copies_and_keeps_headers():
    msgs = [{"role": "system", "content": "rules"},
            {"role": "user", "content": "JOB DESCRIPTION:\nGo dev\n\nCANDIDATE RESUME:\nemail me@x.vn\n\nRETRIEVED CONTEXT:\n"}]
    out = pii.redact_messages(msgs)
    assert "me@x.vn" in msgs[1]["content"]  # input untouched
    assert "me@x.vn" not in out[1]["content"]
    for header in ["JOB DESCRIPTION", "CANDIDATE RESUME", "RETRIEVED CONTEXT"]:
        assert header in out[1]["content"]


def test_demographics_without_colon_dropped():
    cases = {
        "Giới tính Nữ, 35 tuổi, Phật giáo": ["Nữ", "35", "Phật giáo", "Giới tính"],
        "Female, 35 years old, Buddhist, married with two kids": ["Female", "35", "Buddhist", "married", "two kids"],
        "Age 35": ["35"],
        "sinh năm 90": ["90", "sinh"],
        "DOB 1990-05-03": ["1990", "05", "03"],
    }
    for text, leaks in cases.items():
        out = pii.redact(text + " | 6 years Go")
        assert all(leak not in out for leak in leaks), (text, out)
        assert "6 years Go" in out, (text, out)


def test_english_name_label():
    out = pii.redact("Name: John Smith\nSenior Go engineer")
    assert "John Smith" not in out and "[REDACTED_NAME]" in out and "Senior Go engineer" in out
    assert pii.redact("Project name: Payments") == "Project name: Payments"


def test_addresses_without_colon_or_admin_unit():
    for text, leak in [("Địa chỉ thường trú tại 45 Lý Thường Kiệt, Hoàn Kiếm, Hà Nội", "Lý Thường Kiệt"),
                       ("Sống tại 12 Lê Lợi Q1", "Lê Lợi"),
                       ("221B Baker Street London", "Baker Street")]:
        out = pii.redact(text)
        assert leak not in out and "[REDACTED_ADDRESS]" in out, (text, out)


def test_labelled_bank_account_with_spaced_groups_is_one_account():
    out = pii.redact("TK Vietcombank: 0071 0001 23456")
    assert out == "TK Vietcombank: [REDACTED_BANK_ACCOUNT]"


def test_obfuscated_email():
    for text in ["john(at)gmail(dot)com", "john [at] gmail [dot] com", "john at gmail dot com", "john＠gmail.com"]:
        out = pii.redact(f"Contact {text} please")
        assert "john" not in out and "[REDACTED_EMAIL]" in out, (text, out)
    assert pii.redact("Worked at Acme.com, 7 years Python") == "Worked at Acme.com, 7 years Python"


def test_employer_names_and_year_ranges_not_redacted():
    for text in ["Intel 2019 - 2023 Senior Engineer", "Hotel 2015-2018", "Zalo 2019 - 2024 backend",
                 "Techcombank 2019-2023 Data Engineer", "Mobile apps (Kotlin) 2018 - 2022",
                 "5 Years Experience, Go, Kafka, Hà Nội", "2019 Joined FPT Software, Hanoi", "Led 12 Engineers in Q1 2024"]:
        assert pii.redact(text) == text, (text, pii.redact(text))
    assert "[REDACTED_PHONE]" in pii.redact("Zalo 0912 345 678")


def test_system_prompt_survives_redaction():
    from app import scoring
    assert pii.redact(scoring.SYSTEM_PROMPT) == scoring.SYSTEM_PROMPT

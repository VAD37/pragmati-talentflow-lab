#!/usr/bin/env python3
"""Compatibility smoke: can this app instance still serve both tenants? Useful as an N-1 check in CI:
apply the NEW migrations, start the OLD release, and run this against it.

  python lab/compat.py --url http://localhost:8002
"""
import argparse
import sys

from labkit import ingest_body, post

CASES = [
    ("Carbon Bank recruiter", ingest_body("ten_carbon_bank", "Credit Risk Specialist (rủi ro tín dụng), 5+ yrs", ["clean_teller_vi"])),
    ("Carbon Bank branch manager", ingest_body("ten_carbon_bank", "Giao dịch viên Ngân hàng Chi nhánh Quận 1, 2 năm kinh nghiệm",
                                               ["clean_teller_vi"], role="branch_hiring_manager")),
    ("Silico standalone", ingest_body("ten_silico_vn", "Go + PostgreSQL Backend Engineer, 4+ yrs", ["clean_go_backend"],
                                      pod="pod_eu_insurtech")),
    ("Silico, two candidates", ingest_body("ten_silico_vn", "QA Automation Lead (Playwright, Python, CI/CD)",
                                           ["clean_qa_lead_bilingual", "clean_react_mid"], pod="pod_us_saas")),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True)
    a = ap.parse_args()
    failed = 0
    for name, body in CASES:
        status, _, text, ms = post(a.url, body, timeout=30)
        ok = status == 200
        failed += not ok
        print(f"  {'ok  ' if ok else 'FAIL'}  {name}: HTTP {status} in {ms} ms{'' if ok else '  ' + text[:160]}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

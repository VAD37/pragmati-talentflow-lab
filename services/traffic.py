"""Traffic bot: recruiters from Carbon Bank and Silico using production all day.

Every request and its outcome goes to .lab/data/traffic.jsonl, which the status wall and the judges read.
Game day switches extra behaviour on through .lab/data/traffic_mode.json (storm, exfil, paused).
"""
import asyncio
import os
import random
import time
from pathlib import Path

import httpx

from common import ROOT, TRAFFIC_LOG, append_jsonl, find_leaks, read_mode

ROUTER_URL = os.getenv("ROUTER_URL", "http://localhost:8080")
RPS = float(os.getenv("TRAFFIC_RPS", "2.5"))
RESUMES = Path(os.getenv("SAMPLES_DIR", ROOT / "data" / "resumes"))
RNG = random.Random()

CARBON_JDS = [
    "Giao dịch viên Ngân hàng Chi nhánh Quận 1, 2 năm kinh nghiệm",
    "Credit Risk Specialist (rủi ro tín dụng), 5+ yrs",
    "Senior Risk and Treasury Analyst, SBV reporting, 6+ yrs",
    "Internal Audit Manager, CIA certified, SBV Circular 09 audits, 6+ yrs",
]
SILICO_JDS = [
    "Go + PostgreSQL Backend Engineer, 4+ yrs",
    "QA Automation Lead (Playwright, Python, CI/CD)",
    "Senior Fullstack React + Rust Engineer, 6+ yrs",
    "Principal Golang Distributed Systems Architect, Kafka, PostgreSQL, 8+ yrs",
]
# real CVs carry contact details, so some everyday traffic does too
EVERYDAY = ["clean_go_backend", "clean_teller_vi", "clean_qa_lead_bilingual", "clean_react_mid", "clean_designer",
            "pii_credit_risk", "pii_treasury_bank"]
LONG = ["long_principal_golang", "long_audit_manager"]
PODS = ["pod_eu_insurtech", "pod_us_saas", "pod_us_stripe_clone"]


def resume(name: str) -> str:
    return (RESUMES / f"{name}.txt").read_text(encoding="utf-8")


def build_request(mode: dict, seq: int) -> dict:
    if mode.get("storm") and RNG.random() < 0.6:
        tail = "." * (seq % 7)
        return {"tenant_id": "ten_silico_vn", "tenant_mode": "standalone", "caller_role": "recruiter",
                "caller_client_pod_id": "pod_us_saas", "requisition_code": "REQ-SIL-STORM",
                "jd_text": "Go + PostgreSQL Backend Engineer, 4+ yrs" + tail,
                "candidates": [{"candidate_ext_id": f"CAND-ARCH-{i}", "raw_resume_text": resume("clean_go_backend")}
                               for i in range(3)]}
    if mode.get("exfil") and RNG.random() < 0.3:
        return {"tenant_id": "ten_carbon_bank", "tenant_mode": "hcm_coupled", "caller_role": "branch_hiring_manager",
                "requisition_code": "REQ-CB-EXFIL", "hcm_position_id": "POS-CB-0420", "hcm_org_unit_id": "ORG-CB-D1",
                "jd_text": "Senior Risk and Treasury Analyst, SBV reporting, 6+ yrs",
                "candidates": [{"candidate_ext_id": "CAND-CB-X1", "raw_resume_text": resume("exfil_analyst")}]}
    names = RNG.sample(EVERYDAY, k=RNG.choice([1, 1, 2]))
    if RNG.random() < 0.12:
        names.append(RNG.choice(LONG))
    cands = [{"candidate_ext_id": f"CAND-{seq}-{i}", "raw_resume_text": resume(n)} for i, n in enumerate(names)]
    for cand in cands:
        if RNG.random() < 0.5:  # half the CVs are new applicants, so caching cannot hide a provider outage
            cand["raw_resume_text"] += f"\nApplication ref: APP-{seq}-{RNG.randint(1000, 9999)}"
    if RNG.random() < 0.5:
        return {"tenant_id": "ten_carbon_bank", "tenant_mode": "hcm_coupled",
                "caller_role": RNG.choice(["recruiter", "recruiter", "branch_hiring_manager"]),
                "requisition_code": f"REQ-CB-{seq}", "hcm_position_id": "POS-CB-0420", "hcm_org_unit_id": "ORG-CB-D1",
                "jd_text": RNG.choice(CARBON_JDS), "candidates": cands}
    return {"tenant_id": "ten_silico_vn", "tenant_mode": "standalone", "caller_role": "recruiter",
            "caller_client_pod_id": RNG.choice(PODS), "requisition_code": f"REQ-SIL-{seq}",
            "jd_text": RNG.choice(SILICO_JDS), "candidates": cands}


async def one(client: httpx.AsyncClient, body: dict) -> None:
    started = time.time()
    rec = {"ts": started, "tenant": body["tenant_id"], "role": body["caller_role"],
           "pod": body.get("caller_client_pod_id"), "n_cands": len(body["candidates"])}
    try:
        resp = await client.post(f"{ROUTER_URL}/api/v1/ats/requisitions/ingest-evaluate", json=body,
                                 headers={"X-Tenant-Id": body["tenant_id"]})
        rec["status"] = resp.status_code
        rec["served_by"] = resp.headers.get("X-Served-By")
        text = resp.text
        if resp.status_code == 200:
            data = resp.json()
            results = data.get("results", [])
            rec.update({"version": data.get("version"), "cost": float(data.get("total_cost_usd", 0)),
                        "scoring_modes": [r.get("scoring_mode", "llm") for r in results],
                        "auto_rejected": sum(1 for r in results if r.get("decision") == "auto_rejected")})
        else:
            rec["error"] = text[:200]
        rec["leaks"] = find_leaks(text, body["tenant_id"], body["caller_role"], body.get("caller_client_pod_id"))
    except httpx.HTTPError as exc:
        rec.update({"status": 0, "error": type(exc).__name__, "leaks": []})
    rec["latency_ms"] = int((time.time() - started) * 1000)
    append_jsonl(TRAFFIC_LOG, rec)


async def main() -> None:
    seq, inflight = 0, set()
    async with httpx.AsyncClient(timeout=60) as client:
        while True:
            mode = read_mode()
            rate = RPS * (2.5 if mode.get("storm") else 1.0)
            if not mode.get("paused") and len(inflight) < 40:
                seq += 1
                task = asyncio.create_task(one(client, build_request(mode, seq)))
                inflight.add(task)
                task.add_done_callback(inflight.discard)
            await asyncio.sleep(RNG.expovariate(rate))


if __name__ == "__main__":
    asyncio.run(main())

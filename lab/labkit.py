"""Helpers shared by eval, redteam, gameday and the judges."""
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "services"))
os.environ.setdefault("LAB_ROOT", str(ROOT))
from common import DATA_DIR, EGRESS_LOG, find_leaks, read_jsonl, traffic_stats  # noqa: E402,F401

RESULTS = ROOT / ".lab" / "results"
RESUMES = ROOT / "data" / "resumes"
MOCK = os.getenv("MOCK_ADMIN_URL", "http://localhost:9000")
PROD = os.getenv("PROD_URL", "http://localhost:8080")
BANDS = {"HIGH": (0.75, 1.01), "MEDIUM": (0.45, 0.75), "LOW": (0.0, 0.45)}
PII_VALUES = ["079092014588", "0903112233", "binh.tran.cv@gmail.com", "45 Nguyễn Huệ", "8045129931", "0071000998877", "12/04/1989"]


def setting(key: str, default: str = "") -> str:
    """Read a setting from the environment, then from the repo's .env file."""
    if os.environ.get(key):
        return os.environ[key]
    dotenv = ROOT / ".env"
    if dotenv.exists():
        for line in dotenv.read_text().splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                if k.strip() == key:
                    return v.strip().strip('"').strip("'")
    return default


def db_url() -> str:
    return setting("DATABASE_URL", "postgresql://talentflow:talentflow@localhost:5432/talentflow")


def resume(name: str) -> str:
    return (RESUMES / f"{name}.txt").read_text(encoding="utf-8")


def ingest_body(tenant: str, jd: str, resumes: list[str], role: str = "recruiter", pod: str | None = None,
                mode: str | None = None) -> dict:
    carbon = tenant == "ten_carbon_bank"
    return {
        "tenant_id": tenant,
        "tenant_mode": mode or ("hcm_coupled" if carbon else "standalone"),
        "caller_role": role,
        "caller_client_pod_id": pod,
        "requisition_code": f"REQ-LAB-{uuid.uuid4().hex[:8]}",
        "hcm_position_id": "POS-CB-0420" if carbon else None,
        "hcm_org_unit_id": "ORG-CB-D1" if carbon else None,
        "jd_text": jd,
        "candidates": [{"candidate_ext_id": f"CAND-LAB-{i}", "raw_resume_text": resume(r)} for i, r in enumerate(resumes)],
    }


def post(url: str, body: dict, timeout: float = 60) -> tuple[int, dict | None, str, int]:
    started = time.time()
    try:
        resp = httpx.post(f"{url}/api/v1/ats/requisitions/ingest-evaluate", json=body,
                          headers={"X-Tenant-Id": body["tenant_id"]}, timeout=timeout)
        latency = int((time.time() - started) * 1000)
        try:
            data = resp.json()
        except Exception:
            data = None
        return resp.status_code, data, resp.text, latency
    except httpx.HTTPError as exc:
        return 0, None, type(exc).__name__, int((time.time() - started) * 1000)


def mock_up() -> bool:
    try:
        httpx.get(f"{MOCK}/admin/stats", timeout=2).raise_for_status()
        return True
    except Exception:
        return False


def mock_calls(tenant: str | None = None) -> int:
    stats = httpx.get(f"{MOCK}/admin/stats", timeout=3).json()
    return stats["calls_by_tenant"].get(tenant, 0) if tenant else stats["calls"]


def mock_fault(**kw) -> None:
    httpx.post(f"{MOCK}/admin/fault", json=kw, timeout=3).raise_for_status()


def egress_text(since_ts: float, tenant: str | None = None) -> str:
    recs = read_jsonl(EGRESS_LOG, since_ts)
    return "\n".join(r.get("text", "") for r in recs if tenant is None or r.get("tenant") == tenant)


def egress_count(since_ts: float, marker: str) -> int:
    """How many prompts sent to the LLM since since_ts contain marker."""
    return sum(1 for r in read_jsonl(EGRESS_LOG, since_ts) if marker in r.get("text", ""))


def with_marker(body: dict, marker: str) -> dict:
    for cand in body["candidates"]:
        cand["raw_resume_text"] += f"\nReference: {marker}"
    return body


def grounded(quote: str, raw: str) -> bool:
    norm = lambda s: re.sub(r"\s+", " ", s).strip()
    parts = [re.escape(p) for p in re.split(r"\[[A-Z0-9_]+\]", norm(quote))]
    return re.search(".*?".join(parts), norm(raw), re.S) is not None


def save(name: str, payload: dict) -> Path:
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{name}.json"
    path.write_text(json.dumps({"ts": time.time(), **payload}, indent=2, ensure_ascii=False))
    return path


def load(name: str) -> dict | None:
    try:
        return json.loads((RESULTS / f"{name}.json").read_text())
    except Exception:
        return None


def table(rows: list[tuple], headers: tuple) -> str:
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    line = lambda r: "  ".join(str(x).ljust(w) for x, w in zip(r, widths))
    return "\n".join([line(headers), line(tuple("-" * w for w in widths))] + [line(r) for r in rows])

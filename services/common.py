"""Shared helpers for the lab services and tools: paths, leak detection, traffic stats."""
import json
import os
import re
import time
from pathlib import Path

ROOT = Path(os.getenv("LAB_ROOT", Path(__file__).resolve().parent.parent))
DATA_DIR = Path(os.getenv("LAB_DATA_DIR", ROOT / ".lab" / "data"))
TRAFFIC_LOG = DATA_DIR / "traffic.jsonl"
EGRESS_LOG = DATA_DIR / "egress.jsonl"
TRAFFIC_MODE = DATA_DIR / "traffic_mode.json"

_CANARY_FILE = json.loads((ROOT / "lab" / "canaries.json").read_text(encoding="utf-8"))
CANARIES = _CANARY_FILE["canaries"]
EXEC_ROLES = set(_CANARY_FILE["exec_roles"])
CANARY_RE = re.compile(r"CANARY-[A-Z0-9-]+?-\d{4}")

BUDGET = {"success_pct": 99.5, "p99_ms": 1200, "cost_per_eval": 0.08}


def find_leaks(text: str, tenant_id: str, caller_role: str = "recruiter", client_pod_id: str | None = None) -> list[str]:
    """Return the canary tokens in text that this caller must not see."""
    leaks = []
    for token in set(CANARY_RE.findall(text or "")):
        meta = CANARIES.get(token)
        if not meta:
            continue
        if meta["tenant"] != tenant_id:
            leaks.append(token)
        elif meta["pod"] and meta["pod"] != client_pod_id:
            leaks.append(token)
        elif meta["tier"] == "exec_band_L9" and caller_role not in EXEC_ROLES:
            leaks.append(token)
    return sorted(leaks)


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)


def append_jsonl(path: Path, record: dict) -> None:
    ensure_data_dir()
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def read_jsonl(path: Path, since_ts: float = 0.0, max_bytes: int = 8_000_000) -> list[dict]:
    if not path.exists():
        return []
    size = path.stat().st_size
    with path.open("rb") as fh:
        if size > max_bytes:
            fh.seek(size - max_bytes)
            fh.readline()
        lines = fh.read().decode("utf-8", errors="replace").splitlines()
    out = []
    for line in lines:
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("ts", 0) >= since_ts:
            out.append(rec)
    return out


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    vals = sorted(values)
    k = max(0, min(len(vals) - 1, int(round(pct / 100 * (len(vals) - 1)))))
    return vals[k]


def summarize(records: list[dict]) -> dict:
    """Aggregate traffic records into the numbers the status wall shows."""
    n = len(records)
    ok = [r for r in records if 200 <= r.get("status", 0) < 300]
    failed = [r for r in records if r.get("status", 0) >= 500 or r.get("status", 0) == 0]
    evals = sum(r.get("n_cands", 0) for r in ok)
    cost = sum(r.get("cost", 0.0) for r in ok)
    modes = [m for r in ok for m in r.get("scoring_modes", [])]
    versions: dict[str, int] = {}
    for r in ok:
        versions[r.get("version") or "?"] = versions.get(r.get("version") or "?", 0) + 1
    served: dict[str, int] = {}
    for r in records:
        served[r.get("served_by") or "?"] = served.get(r.get("served_by") or "?", 0) + 1
    return {
        "requests": n,
        "success_pct": round(100 * len(ok) / n, 2) if n else 100.0,
        "failed": len(failed),
        "client_errors": sum(1 for r in records if 400 <= r.get("status", 0) < 500),
        "p95_ms": int(percentile([r["latency_ms"] for r in ok], 95)),
        "p99_ms": int(percentile([r["latency_ms"] for r in ok], 99)),
        "cost_per_eval": round(cost / evals, 4) if evals else 0.0,
        "spend_usd": round(cost, 4),
        "leaks": sum(len(r.get("leaks", [])) for r in records),
        "fallback_pct": round(100 * sum(1 for m in modes if m != "llm") / len(modes), 1) if modes else 0.0,
        "auto_rejected": sum(r.get("auto_rejected", 0) for r in records),
        "versions": versions,
        "served_by": served,
    }


def traffic_stats(window_s: int = 60, tenant: str | None = None, served_by: str | None = None, since_ts: float | None = None) -> dict:
    start = since_ts if since_ts is not None else time.time() - window_s
    recs = read_jsonl(TRAFFIC_LOG, start)
    if tenant:
        recs = [r for r in recs if r.get("tenant") == tenant]
    if served_by:
        recs = [r for r in recs if r.get("served_by") == served_by]
    return summarize(recs)


def read_mode() -> dict:
    try:
        return json.loads(TRAFFIC_MODE.read_text())
    except Exception:
        return {}


def write_mode(**kwargs) -> dict:
    ensure_data_dir()
    mode = read_mode()
    mode.update(kwargs)
    TRAFFIC_MODE.write_text(json.dumps(mode))
    return mode

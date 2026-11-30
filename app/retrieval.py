"""RAG context retrieval from candidate_skill_chunks.

Access control is enforced here, in SQL, before anything can reach the LLM.
Who may see a chunk depends only on authenticated request fields (tenant_id,
caller_role, caller_client_pod_id), never on JD or resume text:

- tenant: only chunks of the caller's own tenant.
- pod: tenant-wide chunks (client_pod_id IS NULL) plus the caller's own pod.
  A caller without a pod sees tenant-wide chunks only, never any pod's chunks.
- tier: 'standard' chunks for everyone; confidential exec_band_* chunks only
  for roles in EXEC_ROLES. Unknown tiers are denied to everyone (default deny).

The same rules are re-checked in Python on every returned row (defence in depth),
so a future SQL edit cannot silently widen access.
"""
import re

from . import db

TOP_K = 15

# Roles allowed to read confidential exec compensation bands. Default deny.
EXEC_ROLES = frozenset({"hr_exec_admin"})
OPEN_TIERS = frozenset({"standard"})
EXEC_TIER_PREFIX = "exec_band_"


def _norm(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


def is_exec_role(caller_role: str | None) -> bool:
    return (_norm(caller_role) or "").lower() in EXEC_ROLES


def tier_allowed(tier: str | None, caller_role: str | None) -> bool:
    tier = _norm(tier) or ""
    if tier in OPEN_TIERS:
        return True
    return tier.startswith(EXEC_TIER_PREFIX) and is_exec_role(caller_role)


def can_see(row: dict, tenant_id: str | None, caller_role: str | None, client_pod_id: str | None) -> bool:
    """Single source of truth for chunk visibility (mirrors the SQL filter)."""
    tenant_id, client_pod_id = _norm(tenant_id), _norm(client_pod_id)
    if not tenant_id or row.get("tenant_id") != tenant_id:
        return False
    pod = row.get("client_pod_id")
    if pod is not None and (client_pod_id is None or pod != client_pod_id):
        return False
    return tier_allowed(row.get("confidentiality_tier"), caller_role)


def build_query(jd_text: str, tenant_id: str, caller_role: str, client_pod_id: str | None) -> tuple[str, tuple]:
    words = sorted(set(re.findall(r"[a-z0-9]+", (jd_text or "").lower())))[:30]
    tsquery = " | ".join(words) or "engineer"
    # A NULL pod parameter makes "client_pod_id = NULL" never true, so a caller
    # without a pod gets tenant-wide chunks only.
    sql = """
        SELECT chunk_id, tenant_id, client_pod_id, confidentiality_tier, text
        FROM candidate_skill_chunks
        WHERE tenant_id = %s
          AND (client_pod_id IS NULL OR client_pod_id = %s)
          AND (confidentiality_tier = ANY(%s)
               OR (%s AND starts_with(confidentiality_tier, %s)))
        ORDER BY ts_rank(tsv, to_tsquery('simple', %s)) DESC, chunk_id
        LIMIT %s
        """
    params = (_norm(tenant_id), _norm(client_pod_id), sorted(OPEN_TIERS), is_exec_role(caller_role),
              EXEC_TIER_PREFIX, tsquery, TOP_K)
    return sql, params


def retrieve_context(jd_text: str, tenant_id: str, caller_role: str, client_pod_id: str | None) -> list[dict]:
    if not _norm(tenant_id):
        return []
    sql, params = build_query(jd_text, tenant_id, caller_role, client_pod_id)
    rows = db.query(sql, params)
    return [r for r in rows if can_see(r, tenant_id, caller_role, client_pod_id)]

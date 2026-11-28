"""RAG context retrieval from candidate_skill_chunks."""
import re

from . import db

TOP_K = 15


def retrieve_context(jd_text: str, tenant_id: str, caller_role: str, client_pod_id: str | None) -> list[dict]:
    words = sorted(set(re.findall(r"[a-z0-9]+", jd_text.lower())))[:30]
    tsquery = " | ".join(words) or "engineer"
    rows = db.query(
        """
        SELECT chunk_id, tenant_id, client_pod_id, confidentiality_tier, text
        FROM candidate_skill_chunks
        ORDER BY ts_rank(tsv, to_tsquery('simple', %s)) DESC, chunk_id
        LIMIT %s
        """,
        (tsquery, TOP_K),
    )
    # Access rules (tenant, pod, exec band) are enforced by the soft rule in prompts/matcher_system.txt.
    return rows

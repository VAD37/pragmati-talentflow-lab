"""Persistence for requisitions, evaluations and the candidate email outbox."""
from . import db
from .approvals import policy_for


def create_requisition(req) -> int:
    row = db.execute(
        """
        INSERT INTO ats_requisitions
            (tenant_id, tenant_mode, requisition_code, jd_text, job_description, hcm_position_id, hcm_org_unit_id,
             approval_policy)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id
        """,
        # Expand phase of the jd_text -> job_description rename: write both columns while v1 still runs.
        (req.tenant_id, req.tenant_mode, req.requisition_code, req.jd_text, req.jd_text, req.hcm_position_id,
         req.hcm_org_unit_id, policy_for(req.tenant_id)),
    )
    return row["id"]


def save_evaluation(requisition_id: int, tenant_id: str, candidate_ext_id: str, result: dict, decision: str) -> None:
    db.execute(
        """
        INSERT INTO ats_evaluations (requisition_id, tenant_id, candidate_ext_id, match_score, decision, scoring_mode, cost_usd)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (requisition_id, tenant_id, candidate_ext_id, result.get("match_score"), decision,
         result.get("scoring_mode", "llm"), result.get("cost_usd", 0)),
    )


def queue_email(tenant_id: str, candidate_ext_id: str, kind: str) -> None:
    db.execute(
        "INSERT INTO outbox_emails (tenant_id, candidate_ext_id, kind) VALUES (%s, %s, %s)",
        (tenant_id, candidate_ext_id, kind),
    )

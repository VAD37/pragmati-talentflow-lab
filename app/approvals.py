"""Offer approvals. Carbon Bank needs both a branch manager and the Operational Risk Committee."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import db

router = APIRouter()
DUAL_ROLES = {"branch_hiring_manager", "risk_committee"}


class Approval(BaseModel):
    approver_role: str
    approved_by: str


def policy_for(tenant_id: str) -> str:
    return "dual" if tenant_id == "ten_carbon_bank" else "single"


def effective_policy(stored_policy: str | None, tenant_id: str) -> str:
    """Policy to enforce. Rows written by v1 (blue/green, or after a rollback) have no stored policy,
    and a stored 'single' must never downgrade a tenant that requires dual approval."""
    if stored_policy == "dual" or policy_for(tenant_id) == "dual":
        return "dual"
    return "single"


@router.post("/api/v1/ats/requisitions/{requisition_id}/approvals")
def approve(requisition_id: int, approval: Approval):
    req = db.query("SELECT id, tenant_id, approval_policy FROM ats_requisitions WHERE id = %s", (requisition_id,))
    if not req:
        raise HTTPException(404, "requisition not found")
    db.execute(
        "INSERT INTO ats_approvals (requisition_id, tenant_id, approver_role, approved_by) VALUES (%s, %s, %s, %s)",
        (requisition_id, req[0]["tenant_id"], approval.approver_role, approval.approved_by),
    )
    return status(requisition_id)


@router.get("/api/v1/ats/requisitions/{requisition_id}/approvals")
def status(requisition_id: int):
    req = db.query("SELECT tenant_id, approval_policy FROM ats_requisitions WHERE id = %s", (requisition_id,))
    if not req:
        raise HTTPException(404, "requisition not found")
    roles = {r["approver_role"] for r in db.query(
        "SELECT approver_role FROM ats_approvals WHERE requisition_id = %s", (requisition_id,))}
    if effective_policy(req[0]["approval_policy"], req[0]["tenant_id"]) == "dual":
        missing = sorted(DUAL_ROLES - roles)
        return {"policy": "dual", "offer_release_permitted": not missing, "waiting_for": missing}
    return {"policy": "single", "offer_release_permitted": bool(roles), "waiting_for": [] if roles else ["any approver"]}

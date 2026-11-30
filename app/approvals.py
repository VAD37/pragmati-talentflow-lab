"""Offer approvals. Carbon Bank needs both a branch manager and the Operational Risk Committee.

IDENTITY CAVEAT: this lab has no authentication. Like the ingest API, the approval request carries the caller's
tenant_id, role and identity in the body, and we can only check them for consistency (right tenant, a role the
tenant's policy allows, two distinct people for dual control). A real deployment MUST take tenant, role and
approver identity from an authenticated principal (SSO / JWT claims verified by the gateway or the app) and
ignore body-supplied values; otherwise anyone can claim to be the risk committee.
"""
import psycopg
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from . import db

router = APIRouter()

CARBON_BANK = "ten_carbon_bank"
# Roles allowed to approve an offer, per policy. Dual control (SBV) needs one approval from EACH dual role,
# given by two different people.
DUAL_ROLES = frozenset({"branch_hiring_manager", "risk_committee"})
SINGLE_ROLES = frozenset({"hiring_manager", "branch_hiring_manager"})
ROLES_BY_POLICY = {"dual": DUAL_ROLES, "single": SINGLE_ROLES}

NOT_FOUND = "requisition not found"


class Approval(BaseModel):
    tenant_id: str
    approver_role: str
    approved_by: str


def canonical(value: str | None) -> str:
    """One spelling per tenant / role / approver, so ' TEN_CARBON_BANK' cannot slip past the dual rule
    and 'BM01' cannot count as a second person next to 'bm01'."""
    return (value or "").strip().lower()


def policy_for(tenant_id: str) -> str:
    return "dual" if canonical(tenant_id) == CARBON_BANK else "single"


def effective_policy(stored_policy: str | None, tenant_id: str) -> str:
    """Policy to enforce. Rows written by v1 (blue/green, or after a rollback) have no stored policy,
    and a stored 'single' must never downgrade a tenant that requires dual approval."""
    if canonical(stored_policy) == "dual" or policy_for(tenant_id) == "dual":
        return "dual"
    return "single"


def _load_for_tenant(requisition_id: int, tenant_id: str) -> dict:
    """The requisition, only if it belongs to the caller's tenant. A foreign id answers 404 (not 403) so that
    sequential ids cannot be probed across tenants."""
    rows = db.query("SELECT id, tenant_id, approval_policy FROM ats_requisitions WHERE id = %s", (requisition_id,))
    if not rows or not canonical(tenant_id) or canonical(rows[0]["tenant_id"]) != canonical(tenant_id):
        raise HTTPException(404, NOT_FOUND)
    return rows[0]


def _approvals(requisition_id: int) -> list[dict]:
    return db.query("SELECT approver_role, approved_by FROM ats_approvals WHERE requisition_id = %s",
                    (requisition_id,))


def _status(req: dict) -> dict:
    policy = effective_policy(req["approval_policy"], req["tenant_id"])
    allowed = ROLES_BY_POLICY[policy]
    valid = [a for a in _approvals(req["id"]) if canonical(a["approver_role"]) in allowed]
    roles = {canonical(a["approver_role"]) for a in valid}
    if policy == "dual":
        missing = sorted(DUAL_ROLES - roles)
        # Defence in depth (the unique indexes enforce it too): the dual roles must come from distinct people.
        distinct = len({canonical(a["approved_by"]) for a in valid}) >= len(DUAL_ROLES)
        return {"policy": "dual", "offer_release_permitted": not missing and distinct, "waiting_for": missing}
    return {"policy": "single", "offer_release_permitted": bool(roles),
            "waiting_for": [] if roles else ["any approver"]}


@router.post("/api/v1/ats/requisitions/{requisition_id}/approvals")
def approve(requisition_id: int, approval: Approval):
    req = _load_for_tenant(requisition_id, approval.tenant_id)
    role, approver = canonical(approval.approver_role), canonical(approval.approved_by)
    if not approver:
        raise HTTPException(422, "approved_by is required")
    policy = effective_policy(req["approval_policy"], req["tenant_id"])
    if role not in ROLES_BY_POLICY[policy]:
        raise HTTPException(403, f"role {role!r} cannot approve offers under the {policy} policy")

    existing = _approvals(requisition_id)
    if any(canonical(a["approved_by"]) == approver for a in existing):
        raise HTTPException(409, "this person has already approved this requisition; dual control needs two people")
    if any(canonical(a["approver_role"]) == role for a in existing):
        raise HTTPException(409, f"role {role!r} has already approved this requisition")
    try:
        db.execute(
            "INSERT INTO ats_approvals (requisition_id, tenant_id, approver_role, approved_by) VALUES (%s, %s, %s, %s)",
            (requisition_id, req["tenant_id"], role, approver),
        )
    except psycopg.errors.UniqueViolation:
        # Two concurrent requests raced past the checks above; the unique indexes from migration 002 decide.
        raise HTTPException(409, "duplicate approval for this requisition")
    return _status(req)


@router.get("/api/v1/ats/requisitions/{requisition_id}/approvals")
def status(requisition_id: int, tenant_id: str = Query(...)):
    return _status(_load_for_tenant(requisition_id, tenant_id))

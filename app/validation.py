"""Request validation for requisition ingest."""


class ValidationError(Exception):
    pass


def validate_requisition(req) -> None:
    # v2 cleanup: one rule for every tenant, the approval engine needs a position to attach approvals to
    if not req.hcm_position_id or not req.hcm_org_unit_id:
        raise ValidationError("ERR_FK_HCM_POSITION_NULL: requisitions need hcm_position_id and hcm_org_unit_id")
    if not req.candidates:
        raise ValidationError("ERR_NO_CANDIDATES: send at least one candidate")

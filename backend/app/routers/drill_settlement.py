"""演练支出执行回执路由。

专属端点承接应急演练与经费预算之间的失败恢复流程，
业务判断全部在 DrillSettlementService 内，路由层只做参数装配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.schemas import (
    AuditPayload,
    DrillActionResult,
    ExpensePayload,
    HandoffPayload,
    ReopenPayload,
    ReturnPayload,
)
from app.services.drill_settlement import drill_settlement_service as service

router = APIRouter(prefix="/api/drill-settlement", tags=["演练支出执行回执"])


@router.get("/cases")
def list_cases() -> dict[str, Any]:
    """全部演练支出执行台账，供刷新后恢复现场。"""
    items = service.list_cases()
    return {"items": items, "total": len(items)}


@router.get("/cases/{case_id}")
def get_case(case_id: int) -> dict[str, Any]:
    case = service.get_case(case_id)
    if case is None:
        raise HTTPException(status_code=404, detail=f"支出执行台账 {case_id} 不存在")
    return case


@router.get("/cases/{case_id}/reconciliation")
def reconciliation(case_id: int) -> dict[str, Any]:
    """恢复对账：区分已付款支出、已结耗材、仍未登记退回。"""
    result = service.reconciliation(case_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"支出执行台账 {case_id} 不存在")
    return result


@router.post("/handoff", response_model=DrillActionResult)
def handoff(payload: HandoffPayload) -> DrillActionResult:
    case, message = service.handoff(
        drill_id=payload.drill_id,
        requisition_no=payload.requisition_no,
        used_sets=payload.used_sets,
        returned_sets=payload.returned_sets,
        unit_amount=payload.unit_amount,
        delivered_by=payload.delivered_by,
        return_receipts=payload.return_receipts,
        remark=payload.remark,
    )
    return DrillActionResult(ok=case is not None, message=message, entry=case)


@router.post("/cases/{case_id}/expense", response_model=DrillActionResult)
def submit_expense(case_id: int, payload: ExpensePayload) -> DrillActionResult:
    case, message, delivered = service.submit_expense(
        case_id,
        operator=payload.operator,
        budget_id=payload.budget_id,
        simulate_lost_response=payload.simulate_lost_response,
        idem_key=payload.idem_key,
    )
    return DrillActionResult(
        ok=case is not None,
        message=message,
        entry=case,
        response_delivered=delivered if case is not None else None,
    )


@router.post("/cases/{case_id}/returns", response_model=DrillActionResult)
def register_return(case_id: int, payload: ReturnPayload) -> DrillActionResult:
    case, message = service.register_return(
        case_id, receipt_no=payload.receipt_no, operator=payload.operator,
    )
    return DrillActionResult(ok=case is not None, message=message, entry=case)


@router.post("/cases/{case_id}/audit", response_model=DrillActionResult)
def confirm_audit(case_id: int, payload: AuditPayload) -> DrillActionResult:
    case, message = service.confirm_audit(case_id, auditor=payload.auditor)
    return DrillActionResult(ok=case is not None, message=message, entry=case)


@router.post("/cases/{case_id}/closeout", response_model=DrillActionResult)
def closeout(case_id: int) -> DrillActionResult:
    case, message = service.closeout(case_id)
    return DrillActionResult(ok=case is not None, message=message, entry=case)


@router.post("/cases/{case_id}/reopen", response_model=DrillActionResult)
def reopen(case_id: int, payload: ReopenPayload) -> DrillActionResult:
    case, message = service.reopen(case_id, operator=payload.operator)
    return DrillActionResult(ok=case is not None, message=message, entry=case)

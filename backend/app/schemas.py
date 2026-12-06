"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None


# ===== 演练支出执行回执 =====


class HandoffPayload(BaseModel):
    drill_id: int
    requisition_no: str
    used_sets: int
    returned_sets: int = 0
    unit_amount: float
    delivered_by: str
    return_receipts: list[dict[str, str]] | None = None
    remark: str = ""


class ExpensePayload(BaseModel):
    operator: str
    budget_id: int | None = None
    # 演练「响应丢失」：服务端照常落账，但不向客户端交付响应
    simulate_lost_response: bool = False
    idem_key: str | None = None


class ReturnPayload(BaseModel):
    receipt_no: str
    operator: str


class AuditPayload(BaseModel):
    auditor: str


class ReopenPayload(BaseModel):
    operator: str


class DrillActionResult(ActionResult):
    # 支出提交专用：False 表示响应被撤销（客户端按丢失处理，可安全重放）
    response_delivered: bool | None = None

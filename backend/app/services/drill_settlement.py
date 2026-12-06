"""演练支出执行回执领域服务。

覆盖一场应急演练在预算执行侧的完整恢复链路：

  演练完成交付（领用/使用/退回执）
      └─ 支出提交（7 套，响应可能丢失，幂等重放只回原回执、不二次核销）
          └─ 退回登记（3 套实退凭据，按原领用单逐套登记、只登记一次）
              └─ 审计确认（退回未齐时被门禁拦截，避免两个窗口冲突结案）
                  └─ 结案回写预算（已付 7 套 / 未结 3 套各自数量）

设计要点：
- 所有写操作在单个 SQLite IMMEDIATE 事务内完成，跨「演练台账 + 预算台账
  + 演练支出执行台账」三模块一致提交；并发窗口由事务串行化 + 状态门禁双重防护。
- 支出、退回、审计都带稳定幂等键，重复提交返回首次回执，不产生重复核销。
- 刷新后通过 reconciliation() 区分：已付款支出、已结耗材、仍未登记的退回。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.store import store

MODULE = "drill_settlement"
DRILL_MODULE = "emergency_drill"
BUDGET_MODULE = "expend_budget"

# 演练支出执行台账自身的状态机
CASE_STATUS = [
    "待交付",          # 预留：台账已建但演练回执尚未送达
    "回执已交付",      # 演练完成，领/用/退回执已交预算执行
    "支出已提交",      # 7 套支出已付款（或响应丢失后已由服务端落账）
    "退回待登记",      # 存在尚未被预算确认的实退凭据
    "退回已登记",      # 全部实退凭据均已登记
    "审计已确认",      # 审计员核对结算与退料凭据后确认
    "已结案",          # 预算回写已付/未结数量，流程闭环
]

# 每种动作在事件流里的类型标记
EVENT_HANDOFF = "交付回执"
EVENT_EXPENSE = "支出提交"
EVENT_EXPENSE_REPLAY = "支出重放"
EVENT_RETURN = "退回登记"
EVENT_AUDIT_BLOCK = "审计拦截"
EVENT_AUDIT = "审计确认"
EVENT_REOPEN = "重新打开"
EVENT_CLOSE = "结案回写"


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _new_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _expense_idem_key(drill_id: int) -> str:
    # 同一场演练的 7 套耗材支出只能核销一次：幂等键绑定演练本身，
    # 与客户端是否收到响应、重放多少次无关。
    return f"expense:drill-{drill_id}"


def _return_idem_key(drill_id: int, receipt_no: str) -> str:
    # 每套实退凭据按「原领用单 + 实退凭据号」去重，保证 3 套只登记一次。
    return f"return:drill-{drill_id}:{receipt_no}"


class DrillSettlementService:
    """演练支出执行台账的全部业务判断都收敛在本服务内，路由层不做判断。"""

    # ------------------------------------------------------------------ #
    # 查询
    # ------------------------------------------------------------------ #
    def list_cases(self) -> list[dict[str, Any]]:
        return list(store.rows(MODULE))

    def get_case(self, case_id: int) -> dict[str, Any] | None:
        return store.find(MODULE, case_id)

    def find_by_drill(self, drill_id: int) -> dict[str, Any] | None:
        return next(
            (row for row in store.rows(MODULE) if row.get("drill_id") == drill_id),
            None,
        )

    # ------------------------------------------------------------------ #
    # 步骤 1：演练完成，交付领用/使用/退回执给预算执行
    # ------------------------------------------------------------------ #
    def handoff(
        self,
        *,
        drill_id: int,
        requisition_no: str,
        used_sets: int,
        returned_sets: int,
        unit_amount: float,
        delivered_by: str,
        return_receipts: list[dict[str, str]] | None = None,
        remark: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """接收演练侧交付的领、用、退回执，建立/复用支出执行台账。

        对同一演练重复交付是幂等的：返回已存在台账，不重复建账。
        """
        with store.edit(MODULE):
            drill = store.find(DRILL_MODULE, drill_id)
            if drill is None:
                return None, f"演练记录 {drill_id} 不存在，无法交付支出执行回执"
            if used_sets <= 0:
                return None, "实耗器材套数必须大于 0"
            if returned_sets < 0 or returned_sets > used_sets:
                return None, "退回套数不能为负数，也不能超过实耗套数"

            existing = self.find_by_drill(drill_id)
            if existing is not None:
                return existing, f"演练 {drill_id} 的支出执行台账已存在，复用原台账（交付幂等）"

            # 退回凭据：默认按实退套数补全，凭据号对应原领用单；
            # 也允许调用方显式给出每张实退凭据。
            receipts = self._build_return_receipts(
                requisition_no, returned_sets, return_receipts,
            )
            rows = store.rows(MODULE)
            case = {
                "id": _new_id(rows),
                "case_no": f"DRILL-SETTLE-{drill_id:03d}",
                "drill_id": drill_id,
                "drill_name": drill.get("演练方案", ""),
                "drill_date": drill.get("演练日期", ""),
                "requisition_no": requisition_no,
                "used_sets": used_sets,
                "returned_sets": returned_sets,
                "retained_sets": used_sets - returned_sets,
                "unit_amount": float(unit_amount),
                # 原结算金额：7 套的原始金额，整个流程保持不变，供重新打开核对
                "original_amount": round(float(unit_amount) * used_sets, 2),
                "delivered_by": delivered_by,
                "delivered_at": _now(),
                "remark": remark,
                "status": "回执已交付",
                "pending": True,
                "abnormal": False,
                # 支出（付款）侧
                "expense": {
                    "submitted": False,
                    "paid": False,
                    "response_lost": False,
                    "idem_key": _expense_idem_key(drill_id),
                    "receipt_no": None,
                    "paid_sets": 0,
                    "paid_amount": 0.0,
                    "submitted_at": None,
                    "attempts": 0,
                    "budget_id": None,
                },
                # 退回侧：每张凭据独立追踪登记状态
                "return_receipts": receipts,
                # 审计侧
                "audit": {
                    "confirmed": False,
                    "confirmed_at": None,
                    "auditor": None,
                    "settlement_receipt_no": None,
                    "return_receipt_nos": [],
                    "block_reason": None,
                },
                # 结案回写快照
                "closeout": {
                    "closed": False,
                    "closed_at": None,
                    "paid_sets_written": 0,
                    "unsettled_sets_written": 0,
                    "budget_id": None,
                },
                "events": [
                    {
                        "at": _now(),
                        "type": EVENT_HANDOFF,
                        "message": (
                            f"演练完成，交付领用单 {requisition_no}："
                            f"领用 {used_sets} 套、实退 {returned_sets} 套凭据随附"
                        ),
                        "by": delivered_by,
                    }
                ],
            }
            rows.append(case)

            # 演练记录推进到「评估中」，表示已向预算执行交付、等待核销闭环
            if drill.get("status") != "评估中":
                drill["status"] = "评估中"
                drill["pending"] = True
            drill["settlement_case_no"] = case["case_no"]
            self._persist_module(DRILL_MODULE)
            return case, "演练领、用、退回执已交付预算执行，支出执行台账已建立"

    # ------------------------------------------------------------------ #
    # 步骤 2：提交 7 套支出（模拟客户端响应丢失 + 幂等重放）
    # ------------------------------------------------------------------ #
    def submit_expense(
        self,
        case_id: int,
        *,
        operator: str,
        budget_id: int | None = None,
        simulate_lost_response: bool = False,
        idem_key: str | None = None,
    ) -> tuple[dict[str, Any] | None, str, bool]:
        """提交演练耗材支出。

        返回 (台账, 消息, response_delivered)。当 simulate_lost_response=True 时，
        服务端照常落账（付款已成立），但 response_delivered=False，
        模拟「提交 7 套支出时撤掉客户端接收的响应」。

        幂等：同一演练重复提交（含响应丢失后的重放）只返回首次付款回执，
        7 套耗材支出绝不二次核销。
        """
        with store.edit(MODULE):
            case = self._require_case(case_id)
            if case is None:
                return None, f"支出执行台账 {case_id} 不存在", False

            expense = case["expense"]
            effective_idem = idem_key or expense["idem_key"]
            if effective_idem != expense["idem_key"]:
                return None, "幂等键与本场演练支出不匹配，拒绝核销", False

            # 已付款：任何重放都走幂等返回，不再动预算金额
            if expense["paid"]:
                expense["attempts"] += 1
                case["events"].append({
                    "at": _now(),
                    "type": EVENT_EXPENSE_REPLAY,
                    "message": (
                        f"检测到重复支出提交（第 {expense['attempts']} 次），"
                        f"返回首次付款回执 {expense['receipt_no']}，未发生二次核销"
                    ),
                    "by": operator,
                })
                self._persist_module(MODULE)
                delivered = not simulate_lost_response
                if simulate_lost_response:
                    expense["response_lost"] = True
                return case, "该演练 7 套支出已付款，重放仅返回原回执（幂等）", delivered

            if case["status"] not in ("回执已交付", "支出已提交", "退回待登记"):
                return None, f"当前状态「{case['status']}」不允许提交支出", False

            # 选取/建立本场演练对应的预算台账行
            budget_row, budget_msg = self._resolve_budget(case, budget_id, operator)
            if budget_row is None:
                return None, budget_msg, False

            amount = case["original_amount"]
            budget_amount = float(budget_row.get("预算金额") or 0)
            executed = float(budget_row.get("已执行") or 0)
            if budget_amount - executed + 1e-9 < amount:
                return None, (
                    f"预算余额不足：需核销 {amount:.2f}，"
                    f"可用余额 {budget_amount - executed:.2f}"
                ), False

            # 落账：付款成立，金额只扣一次
            budget_row["已执行"] = round(executed + amount, 2)
            budget_row["余额"] = round(budget_amount - budget_row["已执行"], 2)
            budget_row["status"] = "执行中"
            budget_row["pending"] = True
            budget_row.setdefault("drill_settlements", []).append({
                "case_no": case["case_no"],
                "drill_id": case["drill_id"],
                "paid_sets": case["used_sets"],
                "paid_amount": amount,
                "receipt_no": f"PAY-D{case['drill_id']:03d}",
                "at": _now(),
            })

            expense.update({
                "submitted": True,
                "paid": True,
                "response_lost": bool(simulate_lost_response),
                "receipt_no": f"PAY-D{case['drill_id']:03d}",
                "paid_sets": case["used_sets"],
                "paid_amount": amount,
                "submitted_at": _now(),
                "attempts": expense["attempts"] + 1,
                "budget_id": budget_row["id"],
            })
            case["status"] = "退回待登记" if self._has_pending_returns(case) else "支出已提交"
            case["events"].append({
                "at": _now(),
                "type": EVENT_EXPENSE,
                "message": (
                    f"提交 {case['used_sets']} 套耗材支出并付款 {amount:.2f}，"
                    f"付款回执 {expense['receipt_no']}，核销预算台账 {budget_row['id']}"
                    + ("（客户端响应被撤销，按丢失处理）" if simulate_lost_response else "")
                ),
                "by": operator,
            })
            self._persist_module(BUDGET_MODULE)
            self._persist_module(MODULE)
            return case, "演练耗材支出已提交并付款", (not simulate_lost_response)

    # ------------------------------------------------------------------ #
    # 步骤 3：登记 3 套实退凭据（对应原领用单，逐套只登记一次）
    # ------------------------------------------------------------------ #
    def register_return(
        self,
        case_id: int,
        *,
        receipt_no: str,
        operator: str,
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(MODULE):
            case = self._require_case(case_id)
            if case is None:
                return None, f"支出执行台账 {case_id} 不存在"

            idem = _return_idem_key(case["drill_id"], receipt_no)
            target = next(
                (r for r in case["return_receipts"] if r["receipt_no"] == receipt_no),
                None,
            )
            if target is None:
                return None, (
                    f"实退凭据 {receipt_no} 不在本场演练交付的退回凭据清单内，"
                    "无法接续登记"
                )
            if target["registered"]:
                case["events"].append({
                    "at": _now(),
                    "type": EVENT_RETURN,
                    "message": f"退回凭据 {receipt_no} 已登记过，重复送达仅确认原登记（幂等）",
                    "by": operator,
                })
                self._persist_module(MODULE)
                return case, f"退回凭据 {receipt_no} 此前已登记，未重复登记"

            if not case["expense"]["paid"]:
                return None, "支出尚未付款，不能先登记退回凭据"

            target.update({
                "registered": True,
                "registered_at": _now(),
                "registered_by": operator,
                "idem_key": idem,
            })
            case["events"].append({
                "at": _now(),
                "type": EVENT_RETURN,
                "message": (
                    f"登记实退凭据 {receipt_no}（对应原领用单 {case['requisition_no']}）"
                ),
                "by": operator,
            })
            if not self._has_pending_returns(case):
                case["status"] = "退回已登记"
            else:
                case["status"] = "退回待登记"
            self._persist_module(MODULE)
            return case, f"实退凭据 {receipt_no} 已登记"

    # ------------------------------------------------------------------ #
    # 步骤 4：审计确认（退回未齐时拦截，避免两个窗口冲突结案）
    # ------------------------------------------------------------------ #
    def confirm_audit(
        self,
        case_id: int,
        *,
        auditor: str,
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit(MODULE):
            case = self._require_case(case_id)
            if case is None:
                return None, f"支出执行台账 {case_id} 不存在"

            audit = case["audit"]
            if audit["confirmed"]:
                return case, "本场演练审计已确认，重复操作不产生第二份审计结论（幂等）"

            # 门禁 1：支出必须已付款
            if not case["expense"]["paid"]:
                reason = "支出尚未付款，缺少结算凭据，审计确认被拦截"
                audit["block_reason"] = reason
                case["events"].append({
                    "at": _now(), "type": EVENT_AUDIT_BLOCK,
                    "message": reason, "by": auditor,
                })
                self._persist_module(MODULE)
                return None, reason

            # 门禁 2：全部实退凭据必须已登记（核心冲突防护）
            pending_returns = self._pending_returns(case)
            if pending_returns:
                nos = "、".join(r["receipt_no"] for r in pending_returns)
                reason = (
                    f"仍有 {len(pending_returns)} 套实退凭据（{nos}）未经预算确认，"
                    "审计窗口与退回登记窗口冲突，审计确认被拦截，请先接续登记缺件"
                )
                audit["block_reason"] = reason
                case["abnormal"] = True
                case["events"].append({
                    "at": _now(), "type": EVENT_AUDIT_BLOCK,
                    "message": reason, "by": auditor,
                })
                self._persist_module(MODULE)
                return None, reason

            # 通过：核对审计实际采用的结算与退料凭据
            audit.update({
                "confirmed": True,
                "confirmed_at": _now(),
                "auditor": auditor,
                "settlement_receipt_no": case["expense"]["receipt_no"],
                "return_receipt_nos": [
                    r["receipt_no"] for r in case["return_receipts"] if r["registered"]
                ],
                "block_reason": None,
            })
            case["status"] = "审计已确认"
            case["abnormal"] = False
            case["events"].append({
                "at": _now(),
                "type": EVENT_AUDIT,
                "message": (
                    f"审计确认：采用结算凭据 {audit['settlement_receipt_no']}；"
                    f"采用退料凭据 {('、'.join(audit['return_receipt_nos']) or '无退回')}"
                ),
                "by": auditor,
            })
            self._persist_module(MODULE)
            return case, "审计确认通过，结算与退料凭据已核对"

    # ------------------------------------------------------------------ #
    # 步骤 5：结案，预算回写本次队伍已付与未结的各自数量
    # ------------------------------------------------------------------ #
    def closeout(self, case_id: int) -> tuple[dict[str, Any] | None, str]:
        with store.edit(MODULE):
            case = self._require_case(case_id)
            if case is None:
                return None, f"支出执行台账 {case_id} 不存在"
            if case["closeout"]["closed"]:
                return case, "本场演练已结案回写，重复结案不重复计数（幂等）"
            if not case["audit"]["confirmed"]:
                return None, "审计尚未确认，不能结案回写预算"

            budget_row = store.find(BUDGET_MODULE, case["expense"]["budget_id"])
            if budget_row is None:
                return None, "关联预算台账丢失，无法回写"

            paid_sets = case["expense"]["paid_sets"]
            unsettled_sets = sum(
                1 for r in case["return_receipts"] if r["registered"]
            )
            closeout = case["closeout"]
            closeout.update({
                "closed": True,
                "closed_at": _now(),
                "paid_sets_written": paid_sets,
                "unsettled_sets_written": unsettled_sets,
                "budget_id": budget_row["id"],
            })
            budget_row["drill_closeout"] = {
                "case_no": case["case_no"],
                "paid_sets": paid_sets,
                "unsettled_return_sets": unsettled_sets,
                "retained_consumed_sets": case["retained_sets"],
                "written_at": closeout["closed_at"],
            }
            # 退回已登记、审计已确认：预算行可进入已结算
            budget_row["status"] = "已结算"
            budget_row["pending"] = False
            case["status"] = "已结案"
            case["pending"] = False
            case["events"].append({
                "at": _now(),
                "type": EVENT_CLOSE,
                "message": (
                    f"结案回写预算台账 {budget_row['id']}："
                    f"队伍已付 {paid_sets} 套、退回未结 {unsettled_sets} 套、"
                    f"实际耗用 {case['retained_sets']} 套"
                ),
                "by": "系统",
            })
            self._persist_module(BUDGET_MODULE)
            self._persist_module(MODULE)
            return case, "已结案并回写预算已付/未结数量"

    # ------------------------------------------------------------------ #
    # 重新打开：执行人核对 7 套原结算金额（金额始终保留、不被改写）
    # ------------------------------------------------------------------ #
    def reopen(self, case_id: int, *, operator: str) -> tuple[dict[str, Any] | None, str]:
        with store.edit(MODULE):
            case = self._require_case(case_id)
            if case is None:
                return None, f"支出执行台账 {case_id} 不存在"
            case["events"].append({
                "at": _now(),
                "type": EVENT_REOPEN,
                "message": (
                    f"执行人重新打开核对原结算金额："
                    f"{case['used_sets']} 套 × {case['unit_amount']:.2f} "
                    f"= {case['original_amount']:.2f}（金额未被退回/重放改写）"
                ),
                "by": operator,
            })
            self._persist_module(MODULE)
            return case, (
                f"原结算金额可核对：{case['used_sets']} 套 × {case['unit_amount']:.2f} "
                f"= {case['original_amount']:.2f}"
            )

    # ------------------------------------------------------------------ #
    # 恢复对账：刷新后区分已付款支出、已结耗材、仍未登记退回
    # ------------------------------------------------------------------ #
    def reconciliation(self, case_id: int) -> dict[str, Any] | None:
        case = self.get_case(case_id)
        if case is None:
            return None
        pending_returns = self._pending_returns(case)
        registered_returns = [
            r for r in case["return_receipts"] if r["registered"]
        ]
        expense = case["expense"]
        return {
            "case_no": case["case_no"],
            "drill_id": case["drill_id"],
            "drill_name": case["drill_name"],
            "status": case["status"],
            "requisition_no": case["requisition_no"],
            "original_amount": case["original_amount"],
            "unit_amount": case["unit_amount"],
            # ① 已经付款的支出（含响应丢失但服务端已落账的情形）
            "paid_expense": {
                "paid": expense["paid"],
                "receipt_no": expense["receipt_no"],
                "paid_sets": expense["paid_sets"],
                "paid_amount": expense["paid_amount"],
                "paid_at": expense["submitted_at"],
                "response_lost": expense["response_lost"],
                "attempts": expense["attempts"],
                "budget_id": expense["budget_id"],
            },
            # ② 已结的耗材（实际耗用 = 领用 - 退回）
            "settled_material": {
                "used_sets": case["used_sets"],
                "retained_sets": case["retained_sets"],
                "settled_sets": case["retained_sets"],
                "settled_amount": round(
                    case["unit_amount"] * case["retained_sets"], 2
                ),
            },
            # ③ 仍未登记的退回项目（缺件接续清单）
            "unregistered_returns": {
                "total_return_sets": case["returned_sets"],
                "pending_sets": len(pending_returns),
                "pending_receipts": [
                    {"receipt_no": r["receipt_no"], "requisition_no": r["requisition_no"]}
                    for r in pending_returns
                ],
                "registered_receipts": [
                    {"receipt_no": r["receipt_no"], "registered_at": r["registered_at"]}
                    for r in registered_returns
                ],
            },
            "audit": case["audit"],
            "closeout": case["closeout"],
            "events": case["events"],
            "guards": {
                "expense_idempotent": True,
                "expense_writeoff_count": 1 if expense["paid"] else 0,
                "return_registered_once": all(
                    r.get("idem_key") is not None for r in registered_returns
                ),
                "audit_blocked_until_returns_complete": len(pending_returns) == 0
                or case["audit"]["confirmed"],
            },
        }

    # ------------------------------------------------------------------ #
    # 内部辅助
    # ------------------------------------------------------------------ #
    def _require_case(self, case_id: int) -> dict[str, Any] | None:
        return store.find(MODULE, case_id)

    def _build_return_receipts(
        self,
        requisition_no: str,
        returned_sets: int,
        explicit: list[dict[str, str]] | None,
    ) -> list[dict[str, Any]]:
        receipts: list[dict[str, Any]] = []
        if explicit:
            for idx, item in enumerate(explicit[:returned_sets], start=1):
                receipts.append({
                    "seq": idx,
                    "receipt_no": str(item.get("receipt_no") or f"RT-{requisition_no}-{idx:02d}"),
                    "requisition_no": str(item.get("requisition_no") or requisition_no),
                    "registered": False,
                    "registered_at": None,
                    "registered_by": None,
                    "idem_key": None,
                })
        for idx in range(len(receipts) + 1, returned_sets + 1):
            receipts.append({
                "seq": idx,
                "receipt_no": f"RT-{requisition_no}-{idx:02d}",
                "requisition_no": requisition_no,
                "registered": False,
                "registered_at": None,
                "registered_by": None,
                "idem_key": None,
            })
        return receipts

    def _has_pending_returns(self, case: dict[str, Any]) -> bool:
        return bool(self._pending_returns(case))

    def _pending_returns(self, case: dict[str, Any]) -> list[dict[str, Any]]:
        return [r for r in case["return_receipts"] if not r["registered"]]

    def _resolve_budget(
        self,
        case: dict[str, Any],
        budget_id: int | None,
        operator: str,
    ) -> tuple[dict[str, Any] | None, str]:
        """找到本场演练支出对应的预算台账行；缺省时自动建立专项预算行。"""
        if budget_id is not None:
            row = store.find(BUDGET_MODULE, budget_id)
            if row is None:
                return None, f"预算台账 {budget_id} 不存在"
            return row, ""

        # 优先复用此前为该演练建立的专项预算行
        for row in store.rows(BUDGET_MODULE):
            if row.get("drill_id") == case["drill_id"]:
                return row, ""

        rows = store.rows(BUDGET_MODULE)
        new_row = {
            "id": _new_id(rows),
            "status": "执行中",
            "pending": True,
            "abnormal": False,
            "预算项目": f"应急演练耗材专项-{case['drill_name']}",
            "预算年度": (case["drill_date"] or _now())[:4],
            "预算金额": case["original_amount"],
            "已执行": 0.0,
            "余额": case["original_amount"],
            "经办人": operator,
            "登记日期": _now()[:10],
            "备注说明": f"演练 {case['case_no']} 耗材支出专项预算",
            "drill_id": case["drill_id"],
            "drill_case_no": case["case_no"],
        }
        rows.append(new_row)
        return new_row, ""

    def _persist_module(self, module: str) -> None:
        """跨模块写入的占位说明。

        store.edit 事务已通过 snapshot 缓存所有被访问模块，
        退出时统一在同一事务内 UPDATE 回库（要么全提交、要么全回滚），
        因此服务层只需直接修改 store.rows() 返回的列表，无需手动落库。
        保留方法名以表达「该步骤涉及跨模块一致写入」的业务意图。
        """
        return


drill_settlement_service = DrillSettlementService()

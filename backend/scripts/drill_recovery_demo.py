"""演练支出执行回执：失败恢复端到端演练脚本（供演练班复核）。

直接驱动领域服务层，无需启动 HTTP 服务、不依赖额外第三方库。
完整复现业务场景：
  1. 一场演练实耗 7 套器材，演练完成交付领/用/退回执（其中 3 套实退凭据随附）
  2. 提交 7 套支出时撤销客户端响应（服务端照常落账），随后重放 → 只能核销一次
  3. 3 套实退凭据送达前，另一经办人启动审计确认 → 被门禁拦截（窗口冲突）
  4. 逐套登记 3 张实退凭据（重复登记只确认一次）
  5. 刷新后用 reconciliation 区分：已付款支出 / 已结耗材 / 仍未登记退回
  6. 重新打开核对 7 套原结算金额
  7. 审计确认 → 记录实际采用的结算与退料凭据
  8. 结案回写预算：已付 7 套、未结（退回）3 套各自数量

运行：.venv/bin/python scripts/drill_recovery_demo.py
脚本使用独立临时库，不污染默认 runtime 数据。
"""
from __future__ import annotations

import os
import sys
import tempfile

# 允许从任意目录运行：把 backend 根目录加入模块搜索路径
_BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

# 必须在导入 app/store 之前指定独立数据库
_tmpdir = tempfile.mkdtemp(prefix="drill_recovery_")
os.environ["WORKBENCH_DB"] = os.path.join(_tmpdir, "drill_demo.sqlite3")

from app.services.drill_settlement import drill_settlement_service as service  # noqa: E402
from app.store import store  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    results.append((name, bool(condition), detail))
    mark = "✅" if condition else "❌"
    print(f"{mark} {name}" + (f" —— {detail}" if detail else ""))


def find_drill_id() -> int:
    rows = store.rows("emergency_drill")
    return int(rows[0]["id"])


def main() -> int:
    print("=" * 72)
    print("演练支出执行回执 · 失败恢复端到端演练")
    print("=" * 72)

    drill_id = find_drill_id()
    print(f"\n选用演练记录 id={drill_id}")

    # ---- 步骤 1：交付领/用/退回执（7 套实耗，3 套实退）----
    print("\n— 步骤1：演练完成，交付领用/使用/退回执 —")
    case, msg = service.handoff(
        drill_id=drill_id, requisition_no="LY-2026-D01",
        used_sets=7, returned_sets=3, unit_amount=120.0,
        delivered_by="值守员-周防汛",
    )
    check("交付回执成功", case is not None, msg)
    case_id = case["id"]
    check("台账记录实耗7套/实退3套/留存4套",
          case["used_sets"] == 7 and case["returned_sets"] == 3
          and case["retained_sets"] == 4)
    check("原结算金额=7×120=840", case["original_amount"] == 840.0)
    check("随附3张实退凭据且均未登记",
          len(case["return_receipts"]) == 3
          and all(not r["registered"] for r in case["return_receipts"]))

    # 重复交付幂等
    case2, msg2 = service.handoff(
        drill_id=drill_id, requisition_no="LY-2026-D01",
        used_sets=7, returned_sets=3, unit_amount=120.0,
        delivered_by="值守员-周防汛",
    )
    check("重复交付不重复建账（幂等）",
          case2 is not None and case2["id"] == case_id and len(service.list_cases()) == 1,
          msg2)

    # ---- 步骤 2：提交7套支出，撤销客户端响应 ----
    print("\n— 步骤2：提交7套支出，客户端响应被撤销 —")
    case, msg, delivered = service.submit_expense(
        case_id, operator="执行人-张财务", simulate_lost_response=True,
    )
    check("服务端落账成功", case is not None, msg)
    check("响应标记为未交付（delivered=False）", delivered is False)
    paid_receipt = case["expense"]["receipt_no"]
    budget_id = case["expense"]["budget_id"]
    check("生成付款回执", paid_receipt is not None, paid_receipt or "")

    budget_before = store.find("expend_budget", budget_id)
    check("预算已执行金额=840（首次核销）",
          budget_before["已执行"] == 840.0, f"已执行={budget_before['已执行']}")

    # 客户端因响应丢失而重放（再提交两次）
    print("\n— 步骤2b：响应丢失后客户端重放支出（两次）—")
    r1, m1, _ = service.submit_expense(case_id, operator="执行人-张财务")
    r2, m2, _ = service.submit_expense(case_id, operator="执行人-张财务")
    check("重放返回原回执且不二次核销",
          r1 is not None and r2 is not None and "幂等" in m1, m1)
    budget_after = store.find("expend_budget", budget_id)
    check("预算已执行金额仍为840（7套只核销一次）",
          budget_after["已执行"] == 840.0, f"重放后已执行={budget_after['已执行']}")
    case_view = service.get_case(case_id)
    check("支出尝试3次但付款仍为7套/840",
          case_view["expense"]["attempts"] == 3
          and case_view["expense"]["paid_sets"] == 7
          and case_view["expense"]["paid_amount"] == 840.0)

    # ---- 步骤 3：退回凭据送达前，另一窗口启动审计确认 → 拦截 ----
    print("\n— 步骤3：3套退回未确认时，另一经办人启动审计确认 —")
    blocked, bmsg = service.confirm_audit(case_id, auditor="审计员-李审计")
    check("审计确认被门禁拦截", blocked is None and "冲突" in bmsg, bmsg)
    case_view = service.get_case(case_id)
    check("台账保留拦截原因并标记异常待处理",
          case_view["audit"]["block_reason"] is not None
          and case_view["abnormal"] is True)
    check("审计状态未被错误推进", case_view["audit"]["confirmed"] is False)

    # ---- 步骤 4：逐套登记3张实退凭据 ----
    print("\n— 步骤4：送达并登记3套实退凭据 —")
    receipts = [r["receipt_no"] for r in case_view["return_receipts"]]
    for idx, receipt_no in enumerate(receipts, start=1):
        reg, rmsg = service.register_return(
            case_id, receipt_no=receipt_no, operator="预算值守-王财务")
        check(f"登记第{idx}张实退凭据 {receipt_no}", reg is not None, rmsg)

    # 重复登记同一张凭据
    dup, dmsg = service.register_return(
        case_id, receipt_no=receipts[0], operator="预算值守-王财务")
    check("重复送达的凭据只登记一次（幂等）",
          dup is not None and "已登记" in dmsg, dmsg)

    case_view = service.get_case(case_id)
    registered = [r for r in case_view["return_receipts"] if r["registered"]]
    check("3套实退全部登记且各带幂等键",
          len(registered) == 3 and all(r["idem_key"] for r in registered))
    check("台账推进到「退回已登记」",
          case_view["status"] == "退回已登记", case_view["status"])

    # 不属于本场演练的凭据应被拒绝（缺件接续防护）
    bad, badmsg = service.register_return(
        case_id, receipt_no="RT-UNKNOWN-99", operator="预算值守-王财务")
    check("清单外凭据被拒绝接续", bad is None, badmsg)

    # ---- 步骤 5：刷新后恢复对账 ----
    print("\n— 步骤5：刷新后恢复对账（三类项目可区分）—")
    recon = service.reconciliation(case_id)
    check("①已付款支出：7套/840/回执号齐全/记录响应丢失",
          recon["paid_expense"]["paid"]
          and recon["paid_expense"]["paid_sets"] == 7
          and recon["paid_expense"]["paid_amount"] == 840.0
          and recon["paid_expense"]["receipt_no"] == paid_receipt
          and recon["paid_expense"]["response_lost"] is True)
    check("②已结耗材：留存实耗4套，结算金额480",
          recon["settled_material"]["settled_sets"] == 4
          and recon["settled_material"]["settled_amount"] == 480.0)
    check("③仍未登记退回：缺件数为0（此前为3，已接续）",
          recon["unregistered_returns"]["pending_sets"] == 0
          and len(recon["unregistered_returns"]["registered_receipts"]) == 3)
    check("守卫：支出核销计数=1、退回均只登记一次",
          recon["guards"]["expense_writeoff_count"] == 1
          and recon["guards"]["return_registered_once"] is True)

    # ---- 步骤 6：重新打开核对7套原结算金额 ----
    print("\n— 步骤6：执行人重新打开核对原结算金额 —")
    reopened, reopen_msg = service.reopen(case_id, operator="执行人-张财务")
    check("原结算金额840可重新打开核对",
          reopened is not None and "840.00" in reopen_msg, reopen_msg)
    recon = service.reconciliation(case_id)
    check("原金额未被退回/重放改写", recon["original_amount"] == 840.0)

    # ---- 步骤 7：审计确认，记录采用的凭据 ----
    print("\n— 步骤7：退回齐套后审计确认 —")
    audit, amsg = service.confirm_audit(case_id, auditor="审计员-李审计")
    check("审计确认通过", audit is not None, amsg)
    audit_data = audit["audit"]
    check("记录实际采用的结算凭据",
          audit_data["settlement_receipt_no"] == paid_receipt)
    check("记录实际采用的3张退料凭据",
          audit_data["return_receipt_nos"] == receipts)
    check("审计拦截原因已清除", audit_data["block_reason"] is None)

    # 重复审计幂等
    audit_dup, admsg = service.confirm_audit(case_id, auditor="审计员-李审计")
    check("重复审计不产生第二份结论（幂等）",
          audit_dup is not None and "幂等" in admsg, admsg)

    # ---- 步骤 8：结案回写预算 ----
    print("\n— 步骤8：结案并回写预算已付/未结数量 —")
    close, cmsg = service.closeout(case_id)
    check("结案成功", close is not None, cmsg)
    closeout = close["closeout"]
    check("回写：已付7套、退回未结3套",
          closeout["paid_sets_written"] == 7
          and closeout["unsettled_sets_written"] == 3)
    budget_final = store.find("expend_budget", budget_id)
    check("预算台账记录结案快照且状态已结算",
          budget_final.get("drill_closeout", {}).get("paid_sets") == 7
          and budget_final.get("drill_closeout", {}).get("unsettled_return_sets") == 3
          and budget_final["status"] == "已结算")

    # 重复结案幂等
    close_dup, cdmsg = service.closeout(case_id)
    check("重复结案不重复计数（幂等）",
          close_dup is not None and "幂等" in cdmsg, cdmsg)

    # ---- 总结 ----
    print("\n" + "=" * 72)
    total = len(results)
    passed = sum(1 for _, ok, _ in results if ok)
    print(f"演练复核结论：{passed}/{total} 项通过")
    if passed != total:
        print("未通过项：")
        for name, ok, detail in results:
            if not ok:
                print(f"  - {name}：{detail}")
    print("=" * 72)
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())

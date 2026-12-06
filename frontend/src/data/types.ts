/** 工作台的记录、分页结果与操作回执。 */

export type EntryRow = {
  id: number
  status: string
  pending: boolean
  abnormal: boolean
  [field: string]: string | number | boolean
}

export type ModuleMeta = {
  key: string
  name: string
  entity: string
  desc: string
  fields: string[]
  statuses: string[]
  actions: string[]
  actionTargets: Record<string, string>
  hold?: { action: string; source: string; match_field: string; source_status: string; message: string } | null
  metrics: string[]
}

export type PageResult = {
  items: EntryRow[]
  total: number
  page: number
  size: number
}

export type ActionResult = {
  ok: boolean
  message: string
  entry?: Record<string, unknown>
  response_delivered?: boolean | null
}

export type OverviewResult = {
  cards: { label: string; value: number }[]
  modules: { name: string; created: number; pending: number; abnormal: number }[]
}

// ===== 演练支出执行回执 =====

export type ReturnReceipt = {
  seq: number
  receipt_no: string
  requisition_no: string
  registered: boolean
  registered_at: string | null
  registered_by: string | null
  idem_key: string | null
}

export type DrillSettlementCase = {
  id: number
  case_no: string
  drill_id: number
  drill_name: string
  drill_date: string
  requisition_no: string
  used_sets: number
  returned_sets: number
  retained_sets: number
  unit_amount: number
  original_amount: number
  delivered_by: string
  delivered_at: string
  status: string
  pending: boolean
  abnormal: boolean
  expense: {
    submitted: boolean
    paid: boolean
    response_lost: boolean
    idem_key: string
    receipt_no: string | null
    paid_sets: number
    paid_amount: number
    submitted_at: string | null
    attempts: number
    budget_id: number | null
  }
  return_receipts: ReturnReceipt[]
  audit: {
    confirmed: boolean
    confirmed_at: string | null
    auditor: string | null
    settlement_receipt_no: string | null
    return_receipt_nos: string[]
    block_reason: string | null
  }
  closeout: {
    closed: boolean
    closed_at: string | null
    paid_sets_written: number
    unsettled_sets_written: number
    budget_id: number | null
  }
  events: { at: string; type: string; message: string; by: string }[]
}

export type Reconciliation = {
  case_no: string
  drill_id: number
  drill_name: string
  status: string
  requisition_no: string
  original_amount: number
  unit_amount: number
  paid_expense: {
    paid: boolean
    receipt_no: string | null
    paid_sets: number
    paid_amount: number
    paid_at: string | null
    response_lost: boolean
    attempts: number
    budget_id: number | null
  }
  settled_material: {
    used_sets: number
    retained_sets: number
    settled_sets: number
    settled_amount: number
  }
  unregistered_returns: {
    total_return_sets: number
    pending_sets: number
    pending_receipts: { receipt_no: string; requisition_no: string }[]
    registered_receipts: { receipt_no: string; registered_at: string | null }[]
  }
  audit: DrillSettlementCase['audit']
  closeout: DrillSettlementCase['closeout']
  events: DrillSettlementCase['events']
  guards: {
    expense_idempotent: boolean
    expense_writeoff_count: number
    return_registered_once: boolean
    audit_blocked_until_returns_complete: boolean
  }
}

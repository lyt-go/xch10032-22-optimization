/** 演练支出执行回执接口：失败恢复全流程的前端请求封装。 */
import { request } from './client'
import type {
  ActionResult,
  DrillSettlementCase,
  Reconciliation,
} from '@/data/types'

const BASE = '/api/drill-settlement'

async function asJson<T>(response: Response): Promise<T> {
  return (await response.json()) as T
}

export async function listSettlementCases(): Promise<{
  items: DrillSettlementCase[]
  total: number
}> {
  const response = await request(`${BASE}/cases`)
  if (!response.ok) throw new Error('演练支出执行台账读取失败')
  return asJson(response)
}

export async function getSettlementCase(
  caseId: number,
): Promise<DrillSettlementCase> {
  const response = await request(`${BASE}/cases/${caseId}`)
  if (!response.ok) throw new Error('支出执行台账读取失败')
  return asJson(response)
}

export async function getReconciliation(
  caseId: number,
): Promise<Reconciliation> {
  const response = await request(`${BASE}/cases/${caseId}/reconciliation`)
  if (!response.ok) throw new Error('恢复对账数据读取失败')
  return asJson(response)
}

export async function handoff(payload: {
  drill_id: number
  requisition_no: string
  used_sets: number
  returned_sets: number
  unit_amount: number
  delivered_by: string
}): Promise<ActionResult> {
  const response = await request(`${BASE}/handoff`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return asJson(response)
}

export async function submitExpense(
  caseId: number,
  payload: { operator: string; simulate_lost_response: boolean },
): Promise<ActionResult> {
  const response = await request(`${BASE}/cases/${caseId}/expense`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return asJson(response)
}

export async function registerReturn(
  caseId: number,
  payload: { receipt_no: string; operator: string },
): Promise<ActionResult> {
  const response = await request(`${BASE}/cases/${caseId}/returns`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return asJson(response)
}

export async function confirmAudit(
  caseId: number,
  payload: { auditor: string },
): Promise<ActionResult> {
  const response = await request(`${BASE}/cases/${caseId}/audit`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return asJson(response)
}

export async function closeout(caseId: number): Promise<ActionResult> {
  const response = await request(`${BASE}/cases/${caseId}/closeout`, {
    method: 'POST',
  })
  return asJson(response)
}

export async function reopenCase(
  caseId: number,
  payload: { operator: string },
): Promise<ActionResult> {
  const response = await request(`${BASE}/cases/${caseId}/reopen`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return asJson(response)
}
